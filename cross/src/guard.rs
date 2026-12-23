//! Window managers give the keyboard to new windows, and to an app's older window when its dialog closes. When an
//! agent's step causes that, the keyboard would be taken from under the user's fingers. While armed, this puts it back
//! within a couple of milliseconds, unless the user did it: a click, or a key with Alt, Ctrl or Super.
use crate::x11::X;
use std::collections::HashSet;
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

#[derive(Default)]
struct State { until: Option<Instant>, since: f64, pid: u32, user: u32, known: HashSet<u32>, quit: bool, others: Option<Instant> }
impl State { fn armed(&self) -> bool { self.until.is_some_and(|t| t > Instant::now()) } }

pub struct Guard { shared: Arc<(Mutex<State>, Condvar)>, x: Option<X> }

impl Guard {
    pub fn new() -> Guard {
        let shared = Arc::new((Mutex::new(State::default()), Condvar::new()));
        let theirs = shared.clone();
        std::thread::spawn(move || { if let Ok(x) = X::connect() { x.watch_user(); watch(&x, &theirs); } });
        Guard { shared, x: X::connect().ok() }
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
    /// The act is over. A dialog may just be closing, and a busy app can open the window that was asked for well after this:
    /// that app is watched a while longer, but no window of another one, which may be the user's.
    pub fn ease(&mut self) {
        self.arm(0, Duration::from_secs(6));
        self.shared.0.lock().unwrap().others = Some(Instant::now() + Duration::from_millis(400));
    }
    /// The agent was asked to change the front window itself.
    pub fn stand_down(&self) { self.shared.0.lock().unwrap().until = None; }
}
impl Drop for Guard { fn drop(&mut self) { self.shared.0.lock().unwrap().quit = true; self.shared.1.notify_one(); } }

/// What `launch` marks the apps it starts with; everything they start inherits it.
pub fn mark() -> String { format!("cu-{}_TIME0", std::process::id()) }

fn uptime() -> f64 { std::fs::read_to_string("/proc/uptime").ok().and_then(|s| s.split(' ').next()?.parse().ok()).unwrap_or(0.0) }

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

fn watch(x: &X, shared: &(Mutex<State>, Condvar)) {
    let mut acted = Instant::now();
    loop {
        {
            let mut s = shared.0.lock().unwrap();
            while !s.armed() && !s.quit { s = shared.1.wait(s).unwrap(); }
            if s.quit { return; }
            if x.user_acted() { acted = Instant::now(); }
            let now = x.keyboard_at();
            let by_user = acted.elapsed() <= Duration::from_millis(400);
            let had = s.user > 1 && x.shown(s.user);
            if now != s.user && nobodys(x, now) {
                if by_user { s.user = now; } else if had && !lent() { x.give_back(s.user, now, false); }
            } else if now != s.user {
                let pid = x.pid(now);
                let new = !s.known.contains(&x.top(now));
                let agents = (s.pid != 0 && pid == s.pid) || (new && s.others.is_some_and(|t| t > Instant::now()) && !users_own(pid, s.pid, s.since));
                if !had || !agents || by_user { s.user = now; } else if !lent() { x.give_back(s.user, now, new); }
            }
        }
        std::thread::sleep(Duration::from_millis(2));
    }
}
