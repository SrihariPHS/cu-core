//! Window managers give the keyboard to new windows, and to an app's older window when its dialog closes. When an
//! agent's step causes that, the keyboard would be taken from under the user's fingers. While armed, this puts it back
//! within a couple of milliseconds, unless the user did it: a click, or a key with Alt, Ctrl or Super.
use crate::x11::{Pair, X};
use std::collections::HashSet;
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

#[derive(Default)]
struct State { until: Option<Instant>, since: f64, pid: u32, user: u32, known: HashSet<u32>, quit: bool, others: Option<Instant>, away: bool, free: Option<Pair>, owner: u32, look: Option<Instant>, old: Vec<Pair>, lent: Vec<u32>, turns: u64 }
impl State {
    /// The keyboard goes back to the user's window if it went to one of the agent's app, or to nobody.
    fn keep(&mut self, x: &X, by_user: bool, busy: bool) {
        let now = x.keyboard_at();
        if now == self.user { return; }
        let had = self.user > 1 && x.shown(self.user);
        if nobodys(x, now) {
            if by_user { self.user = now; } else if had && !lent() { x.give_back(self.user, now, false); }
        } else {
            let (agents, new) = agents(x, self, now, busy);
            if !had || !agents || by_user { self.user = now; } else if !lent() { x.give_back(self.user, now, new); }
        }
    }
    fn armed(&self) -> bool { self.until.is_some_and(|t| t > Instant::now()) }

    fn part(&mut self, x: &mut X) -> bool {
        x.old().append(&mut self.old);
        // An open menu or suggestion list would close without the pointer it was opened with.
        if self.free.is_some() && !self.quit && self.owner != 0 {
            if self.look.is_some_and(|t| Instant::now() < t) { return false; }
            if x.windows().iter().any(|w| w.popup && w.pid == self.owner) {
                self.look = Some(Instant::now() + Duration::from_millis(100));
                // It stays like this for as long as the user pleases, and what they do there is theirs.
                for w in self.lent.drain(..) { x.lend(w, None); }
                return false;
            }
        }
        let done = x.part(&mut self.free);
        // With the pointer gone the server has given them back by itself.
        if done { self.lent.clear(); }
        done
    }
}

pub struct Guard { shared: Arc<(Mutex<State>, Condvar)>, x: Option<X>, thread: Option<std::thread::JoinHandle<()>> }

impl Guard {
    pub fn new() -> Guard {
        let shared = Arc::new((Mutex::new(State::default()), Condvar::new()));
        let theirs = shared.clone();
        let thread = std::thread::spawn(move || { if let Ok(mut x) = X::connect() { x.watch_user(); watch(&mut x, &theirs); } });
        Guard { shared, x: X::connect().ok(), thread: Some(thread) }
    }

    /// Watch for `time`. The windows of `pid`, and any that appear from now on, may not take the keyboard. Pid 0 keeps the app it
    /// was already watching: a dialog may close just after the act that closed it.
    pub fn arm(&mut self, pid: u32, time: Duration) {
        let Some(x) = &self.x else { return };
        let (user, known) = (x.keyboard_at(), x.all().into_iter().collect());
        let mut s = self.shared.0.lock().unwrap();
        let armed = s.armed();
        if !armed {
            // Nobody has it just after the last watch: the dialog that act closed took it along. It is still the user's window's.
            let lost = nobodys(x, user) && s.until.is_some_and(|t| t.elapsed() < Duration::from_secs(3)) && x.shown(s.user);
            if !lost { s.user = user; }
            s.known = known;
            s.since = uptime();
        }
        if pid != 0 || !armed { s.pid = pid; }
        s.until = Some(Instant::now() + time);
        s.others = s.until;
        self.shared.1.notify_one();
    }
    /// Before the agent gets a keyboard: a new one makes a window manager look for a window to focus, and by then that must not be with the
    /// user's. Not every time can it be sent away, for example not while the user holds Alt.
    pub fn ready(&self) {
        if self.x.is_none() { return; }
        let (from, end) = (self.shared.0.lock().unwrap().turns, Instant::now() + Duration::from_millis(300));
        while Instant::now() < end {
            { let s = self.shared.0.lock().unwrap(); if s.away || s.turns > from + 12 { return; } }
            std::thread::sleep(Duration::from_micros(500));
        }
    }
    /// The act is over. A dialog may just be closing, and a busy app can open the window that was asked for well after this:
    /// that app is watched a while longer, but no window of another one, which may be the user's.
    pub fn ease(&mut self) {
        self.arm(0, Duration::from_secs(6));
        self.shared.0.lock().unwrap().others = Some(Instant::now() + Duration::from_millis(400));
    }
    /// The act is over and this pointer of ours not needed: it can go, unless the next act comes first and takes it back. The windows `lent`
    /// stay with it until then: an app that hangs may have been told to take the focus, and does so with the keyboard it has when it reads that.
    pub fn give(&self, pair: Option<Pair>, old: &mut Vec<Pair>, lent: Vec<u32>) { let mut s = self.shared.0.lock().unwrap(); s.free = pair; s.owner = s.pid; s.look = None; s.old.append(old); s.lent.extend(lent); self.shared.1.notify_one(); }
    /// The windows that are still with it, if it is still there.
    pub fn take_back(&self) -> Option<Vec<u32>> { let mut s = self.shared.0.lock().unwrap(); s.free.take().map(|_| std::mem::take(&mut s.lent)) }
    /// The agent was asked to change the front window itself.
    pub fn stand_down(&self) {
        let mut s = self.shared.0.lock().unwrap();
        (s.until, s.others, s.away) = (None, None, false);
        if let Some(x) = &self.x { x.call_manager_back(); }
    }
}
impl Drop for Guard { fn drop(&mut self) { self.shared.0.lock().unwrap().quit = true; self.shared.1.notify_one(); if let Some(t) = self.thread.take() { let _ = t.join(); } } }

/// What `launch` marks the apps it starts with; everything they start inherits it.
pub fn mark() -> String { format!("cu-{}_TIME0", std::process::id()) }

fn uptime() -> f64 { std::fs::read_to_string("/proc/uptime").ok().and_then(|s| s.split(' ').next()?.parse().ok()).unwrap_or(0.0) }

/// How long a process has been there, in seconds.
pub fn age(pid: u32) -> Option<f64> {
    let s = std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
    Some(uptime() - s.rsplit(')').next()?.split_whitespace().nth(19)?.parse::<f64>().ok()? / 100.0)
}

/// Did the user start this app just now, while an agent was working? Then its window is theirs to have in front.
fn users_own(pid: u32, app: u32, since: f64) -> bool {
    let stat = |pid: u32| -> Option<(u32, f64)> {
        let s = std::fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
        let f: Vec<&str> = s.rsplit(')').next()?.split_whitespace().collect();
        Some((f.get(1)?.parse().ok()?, f.get(19)?.parse::<f64>().ok()? / 100.0))
    };
    if stat(pid).is_none_or(|s| s.1 < since) { return false; }
    let marked = std::fs::read(format!("/proc/{pid}/environ")).is_ok_and(|e| { let m = mark().into_bytes(); e.windows(m.len()).any(|w| w == m) });
    let mut parent = pid;
    while parent > 1 && parent != app { parent = stat(parent).map_or(0, |s| s.0); }
    !marked && (app == 0 || parent != app)
}

/// When a dialog closes, the keyboard may end up on nothing, on a window that is gone, or on a hidden one of the window manager.
/// Asked about one reading of who has it: it may be somewhere else a moment later.
fn nobodys(x: &X, keyboard: u32) -> bool { keyboard <= 1 || !x.shown(keyboard) || (x.window_of(keyboard) == 0 && x.pid(keyboard) == 0) }

/// Another agent was asked to work in front just now, and gives the front back itself.
fn lent() -> bool { crate::linux::lock(&crate::linux::on_this_screen("front"), 0).is_none() }

/// Is this window one of the agent's doing, and is it new?
fn agents(x: &X, s: &State, w: u32, busy: bool) -> (bool, bool) {
    let (pid, new) = (x.pid(w), !s.known.contains(&x.top(w)));
    ((s.pid != 0 && pid == s.pid) || (new && busy && !users_own(pid, s.pid, s.since)), new)
}

fn watch(x: &mut X, shared: &(Mutex<State>, Condvar)) {
    let mut acted = None::<Instant>;
    let mut there = 0;
    loop {
        {
            let mut s = shared.0.lock().unwrap();
            while !s.armed() && !s.quit {
                if std::mem::take(&mut s.away) { x.call_manager_back(); }
                s = if s.part(x) { shared.1.wait(s).unwrap() } else { x.user_acted(); shared.1.wait_timeout(s, x.nap()).unwrap().0 };
            }
            if s.quit {
                if s.away { x.call_manager_back(); }
                if let Some(b) = Rest::of(&s) { crate::x11::hand_on(&b); }
                // Most apps answer at once. Whoever does not is waited for by `tidy_after`.
                let end = Instant::now() + Duration::from_millis(100);
                while !s.part(x) && Instant::now() < end { std::thread::sleep(Duration::from_micros(500)); x.user_acted(); }
                return;
            }
            if x.user_acted() { acted = Some(Instant::now()); }
            let by_user = acted.is_some_and(|t| t.elapsed() <= Duration::from_millis(400));
            let busy = s.others.is_some_and(|t| t > Instant::now());
            // Where the window manager would have put the user's keyboard.
            if s.away {
                let at = x.manager_at();
                if at != there && at != s.user && x.window_of(at) != 0 {
                    let (theirs, new) = agents(x, &s, at, busy);
                    if theirs && !by_user { x.keep_back(s.user, at, new); } else { x.give_user(at); s.user = at; }
                }
                there = at;
            }
            if s.away && (by_user || !busy) { x.call_manager_back(); s.away = false; }
            else if !s.away && busy && !by_user && s.user > 1 && !x.user_holds() && !lent() { s.away = x.send_manager_away(); there = x.manager_at(); }
            s.turns += 1;
            if !busy && !s.away && !by_user { s.part(x); }
            s.keep(x, by_user, busy);
        }
        std::thread::sleep(Duration::from_millis(2));
    }
}

/// What an act set off can come after its process has ended: a command in a shell ends at once, and then a dialog closes and the
/// keyboard goes to the window behind it. The process that tidies up afterwards goes on watching with this.
pub struct Rest { s: State, acted: Option<Instant>, begun: Instant }
impl Rest {
    pub const SIZE: usize = 16;
    fn of(s: &State) -> Option<[u8; Rest::SIZE]> {
        let left = s.until?.saturating_duration_since(Instant::now()).as_millis() as u32;
        let mut b = [0; Rest::SIZE];
        for (i, n) in [s.user, s.pid, left, s.since as u32].into_iter().enumerate() { b[i * 4..][..4].copy_from_slice(&n.to_ne_bytes()); }
        (left > 0 && s.pid != 0 && s.user > 1).then_some(b)
    }
    pub fn new(b: &[u8; Rest::SIZE], x: &X) -> Rest {
        let n = |i: usize| u32::from_ne_bytes(b[i * 4..][..4].try_into().unwrap());
        x.watch_user();
        Rest { s: State { user: n(0), pid: n(1), until: Some(Instant::now() + Duration::from_millis(n(2).min(6000) as u64)), since: n(3) as f64, known: x.all().into_iter().collect(), ..State::default() }, acted: None, begun: Instant::now() }
    }
    /// False when there is nothing left to watch.
    pub fn look(&mut self, x: &mut X, acted: bool) -> bool {
        if !self.s.armed() { return false; }
        if acted { self.acted = Some(Instant::now()); }
        // Another agent brought a window up because it was asked to: that is where the user is now.
        if x.brought().is_some_and(|w| w == x.window_of(x.keyboard_at())) { return false; }
        self.s.keep(x, self.acted.is_some_and(|t| t.elapsed() <= Duration::from_millis(400)), false);
        true
    }
    pub fn nap(&self) -> Duration { Duration::from_millis(if self.begun.elapsed() < Duration::from_secs(1) { 2 } else { 8 }) }
}
