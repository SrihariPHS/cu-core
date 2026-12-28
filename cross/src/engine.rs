//! The tools and the running of steps, the same on every system. Labels are looked up when their step runs, so one
//! batch can open a dialog and fill it in. A step that turns out to have done nothing is reported.
use crate::dates;
use crate::platform::*;
use crate::screen::*;
use crate::steps::*;
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

const BUDGET: f64 = 26.0; // seconds one act may take
const MAX_LINES: usize = 300;

/// Set by the reader thread when the client cancels a call or goes away; every wait looks at it.
pub static STOP: AtomicBool = AtomicBool::new(false);
fn stopped() -> bool { STOP.load(Ordering::Relaxed) }
fn sleep(ms: u64) { std::thread::sleep(Duration::from_millis(ms)) }

pub struct Reply { pub text: String, pub jpeg: Option<Vec<u8>> }
impl From<String> for Reply { fn from(text: String) -> Self { Reply { text, jpeg: None } } }

struct Memory<E> { screen: Option<Screen<E>>, ids: Ids<E>, window: Option<u64>, shot: Option<Shot>,
    /// The drop-down that was clicked last and what it offers (nothing: it says so only while it is open), until something else is done.
    list: Option<(E, Vec<String>)> }
/// What a step that failed leaves behind. Final: it was refused, or did something; it is never repeated. Unfound: there was nothing
/// there to press yet. Undone: nothing came of it, and trying again does no harm.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Miss { Final, Unfound, Undone }

/// The app put another thing where the one to be pressed was, and it is certain that nothing was pressed. This is no failed attempt: an app
/// can do so any number of times in a row, so what limits it is time and not a number of tries.
fn replaced(why: &str) -> bool { why.contains("has just put") }
/// It may have been pressed: never again without a look.
fn doubtful(why: &str) -> bool { why.contains("cannot be told if the press counted") }
fn out_of_time(act: &Act, begun: Instant) -> bool { begun.elapsed() > Duration::from_secs(5) || Instant::now() >= act.end || stopped() }
/// How the pixels of the last picture map to the screen: its window, its size and the screen's pixels in one of its own.
#[derive(Clone, Copy)]
struct Shot { window: u64, w: f64, h: f64, scale: f64 }
impl<E> Default for Memory<E> { fn default() -> Self { Memory { screen: None, ids: Ids::default(), window: None, shot: None, list: None } } }

struct Opener<E> { el: E, role: &'static str, label: String, window: u64, place: Option<Rect>, expanded: Option<bool>, menu: bool }

impl<E> Opener<E> {
    fn find<'a>(&self, screen: &'a Screen<E>) -> Option<&'a Entry<E>> {
        if screen.partial || screen.busy || screen.windows.first() != Some(&self.window) { return None; }
        let mut same = screen.entries.iter().filter(|x| x.role == self.role && x.label == self.label);
        let hit = same.next()?;
        (hit.enabled && same.next().is_none()).then_some(hit)
    }
}

pub struct Engine<P: Platform> { p: P, apps: HashMap<u32, Memory<P::El>>,
    /// The box this act wrote into last and has not left since, and if it is to be left when the act ends.
    filled: Option<(P::El, bool)>,
    /// What the last click opened, and what the current click can open again just once.
    opened: Option<Opener<P::El>>, hung: Option<Opener<P::El>>,
    /// The box that has the caret since a step put it there: the keys that follow are meant for it, also if it is drawn anew.
    writing: Option<P::El>,
    /// All of its text was chosen by the step before, so that the next one writes over it.
    all: bool,
    /// The box that was set last, to what, and what it showed before.
    wrote: Option<(P::El, Value, String)> }

/// The state of one running act.
struct Act { app: AppInfo, end: Instant, stale: bool, inside: bool, notes: Vec<String>, look: Option<Vec<u8>>, focused: Option<u64>, seen: Vec<u64>,
    /// The dialogs that were open before the last step, and the windows, if that step gave a command that asks something first.
    modals: Vec<u64>, question: Option<Vec<u64>>,
    /// What was on the screen when the act began, and that until something was written into a box since.
    begun: HashSet<String>, start: HashSet<String>,
    miss: Miss,
    /// The screen was read since the act began.
    looked: bool,
    /// This step is being done once more.
    again: bool,
    /// Something was written that cannot be seen to be there any more: why. The act has then not done it.
    lost: Option<String>,
}

fn arg<'a>(a: &'a Value, k: &str) -> Option<&'a str> { a.get(k).and_then(|v| v.as_str()).filter(|s| !s.is_empty()) }
fn flag(a: &Value, k: &str) -> bool { a.get(k).and_then(|v| v.as_bool()).unwrap_or(false) }

impl<P: Platform> Engine<P> {
    pub fn new(p: P) -> Self { Engine { p, apps: HashMap::new(), filled: None, opened: None, hung: None, writing: None, all: false, wrote: None } }

    pub fn call(&mut self, tool: &str, a: &Value) -> Res<Reply> {
        match tool {
            "ping" => Ok("pong".to_string().into()),
            "apps" => Ok(self.p.apps()?.iter().map(|a| format!("{} [{}]{}", a.name, a.id, if a.front { " front" } else { "" })).collect::<Vec<_>>().join("\n").into()),
            "doctor" => self.doctor(),
            "state" => self.state(a),
            "act" => self.act(a),
            "open" => self.open(a),
            "screenshot" => self.screenshot(a),
            "quit" => self.act(&serde_json::json!({"app": a["app"], "steps": [{"quit": true}]})),
            "test" => self.test(arg(a, "file").unwrap_or("")),
            t => Err(format!("unknown tool {t}")),
        }
    }

    /// A quick, read-only environment check for agents and operators. Keep this
    /// independent of any particular app so it is safe to call before a task.
    fn doctor(&mut self) -> Res<Reply> {
        let apps = self.p.apps()?;
        let front = self.p.front();
        let platform = if cfg!(target_os = "windows") { "Windows" } else if cfg!(target_os = "linux") { "Linux" } else { "unknown" };
        let mut lines = vec![
            format!("cu-core {} ({platform})", env!("CARGO_PKG_VERSION")),
            "ok    desktop connection".to_string(),
            format!("ok    app enumeration ({} running)", apps.len()),
        ];
        if let Some(pid) = front {
            lines.push(format!("ok    foreground window ({pid})"));
        } else {
            lines.push("NO    foreground window: the desktop may be locked or unavailable".into());
        }
        if cfg!(target_os = "linux") {
            if std::env::var_os("WAYLAND_DISPLAY").is_some() {
                lines.push("note  Wayland detected: native Wayland windows expose ids, but keys, mouse, and pictures need X11 or XWayland".into());
            }
            if std::env::var_os("DISPLAY").is_none() {
                lines.push("NO    DISPLAY is unset: screenshots and pointer input need X11 or XWayland (use --space on a build server)".into());
            }
        }
        Ok(lines.join("\n").into())
    }

    // ---- apps and windows

    fn find_app(&mut self, q: &str) -> Res<Option<AppInfo>> {
        let apps = self.p.apps()?;
        if let Ok(pid) = q.parse::<u32>() { return Ok(apps.into_iter().find(|a| a.pid == pid)); }
        let q = q.to_lowercase();
        let hit = |f: &dyn Fn(&AppInfo) -> bool| apps.iter().find(|a| f(a)).cloned();
        Ok(hit(&|a| a.name.to_lowercase() == q || a.id.to_lowercase() == q)
            .or_else(|| hit(&|a| a.id.to_lowercase().trim_end_matches(".exe") == q))
            .or_else(|| hit(&|a| a.name.to_lowercase().contains(&q) || a.id.to_lowercase().contains(&q)))
            .or_else(|| self.titled(&apps, &q)))
    }

    /// An app whose program has another name than its window ("WPF shop", run by PowerShell): by that window's whole title.
    fn titled(&mut self, apps: &[AppInfo], title: &str) -> Option<AppInfo> {
        apps.iter().find_map(|a| {
            let key = self.p.windows(a).ok()?.iter().find(|w| !w.popup && w.title.to_lowercase() == title)?.key;
            self.apps.entry(a.pid).or_default().window = Some(key);
            Some(a.clone())
        })
    }

    fn running(&mut self, a: &Value) -> Res<AppInfo> {
        let q = arg(a, "app").ok_or("which app? pass app (name or pid)")?;
        self.find_app(q)?.ok_or_else(|| format!("no running app matching \"{q}\": call open to start it behind the user's windows (apps lists the running ones)"))
    }

    fn launch(&mut self, q: &str, document: Option<&str>) -> Res<AppInfo> {
        if q.is_empty() { return Err("which app? pass app (name or pid)".into()); }
        if document.is_none() {
            if let Some(app) = self.find_app(q)? { if !self.p.windows(&app)?.is_empty() { return Ok(app); } }
        }
        // One after another: the window that is new then is this agent's, and not that of another who opens something as well.
        let _turn = self.p.turn("open", 20_000);
        let running = self.find_app(q)?;
        // A page in a browser that is running gets a window of its own. It is this agent's turn in there until that is up: another one
        // at work would take a window that is new for the one its own steps have opened.
        if let (true, Some(app), Some(page)) = (cfg!(windows), &running, document.filter(|d| d.contains("://"))) {
            if !self.p.enter(app, 20_000) { return Err(if stopped() { "stopped".into() } else { "another agent kept this app busy; try again".into() }); }
            let opened = self.open_page(app, page);
            self.p.leave();
            if let Some(r) = opened { return r.map(|()| app.clone()); }
        }
        let before: Vec<u64> = match &running { Some(a) => self.p.windows(a)?.iter().map(|w| w.key).collect(), None => vec![] };
        self.p.launch(q, document)?;
        let end = Instant::now() + Duration::from_secs(12);
        let mut fallback = None;
        while Instant::now() < end && !stopped() {
            if let Some(app) = self.find_app(q)? {
                let windows = self.p.windows(&app).unwrap_or_default();
                if let Some(w) = windows.iter().find(|w| !before.contains(&w.key)) {
                    self.apps.entry(app.pid).or_default().window = Some(w.key);
                    self.p.quiet(&app, 600);
                    // Store apps can replace their startup frame after it first
                    // appears. Re-read the app identity once the launch has
                    // quieted so the following state/act uses the replacement
                    // process when Windows has already exposed it.
                    let mut stable = self.find_app(q).ok().flatten().and_then(|candidate| self.p.windows(&candidate).ok().filter(|all| !all.is_empty()).map(|_| candidate));
                    if stable.is_none() {
                        stable = self.find_app(&app.name).ok().flatten().and_then(|candidate| self.p.windows(&candidate).ok().filter(|all| !all.is_empty()).map(|_| candidate));
                    }
                    // ApplicationFrameHost is only a bootstrap process. If it
                    // is still the identity we found, wait for Windows to
                    // publish the app process that replaces it. This branch is
                    // limited to that transition and is skipped for ordinary
                    // desktop apps.
                    if app.id.eq_ignore_ascii_case("ApplicationFrameHost") && stable.as_ref().is_some_and(|candidate| candidate.pid == app.pid) {
                        let end = Instant::now() + Duration::from_millis(2000);
                        while Instant::now() < end && !stopped() {
                            sleep(20);
                            let candidate = self.find_app(q).ok().flatten().or_else(|| self.find_app(&app.name).ok().flatten());
                            if let Some(candidate) = candidate.filter(|candidate| candidate.pid != app.pid && self.p.windows(candidate).is_ok_and(|all| !all.is_empty())) {
                                stable = Some(candidate);
                                break;
                            }
                        }
                    }
                    return Ok(stable.unwrap_or(app));
                }
                // A running app may open a document in a window it already has: give it a moment, then take that.
                if !windows.is_empty() && fallback.get_or_insert_with(Instant::now).elapsed() > Duration::from_millis(1500) { return Ok(app); }
            }
            sleep(40);
        }
        Err(format!("\"{q}\" did not open a window"))
    }

    /// A page in a new window of a browser that is running. None if that is not for this app: nothing was done then.
    fn open_page(&mut self, app: &AppInfo, page: &str) -> Option<Res<()>> {
        let before: Vec<u64> = match self.p.windows(app) { Ok(all) => all.iter().map(|w| w.key).collect(), Err(e) => return Some(Err(e)) };
        if !self.p.launch_in(app, page) { return None; }
        let end = Instant::now() + Duration::from_secs(12);
        while Instant::now() < end && !stopped() {
            if let Some(w) = self.p.windows(app).unwrap_or_default().iter().find(|w| !w.popup && !before.contains(&w.key)) {
                self.apps.entry(app.pid).or_default().window = Some(w.key);
                self.p.quiet(app, 600);
                return Some(Ok(()));
            }
            sleep(40);
        }
        Some(Err(format!("{} did not open a window for that page", app.name)))
    }

    /// This agent's window in the app: the one it used last if it still exists, else the one the app is working in.
    fn window(&mut self, app: &AppInfo) -> Res<(Window<P::El>, Vec<Window<P::El>>)> {
        let mut all = self.p.windows(app)?;
        // A UWP startup frame can disappear for a short transition while its
        // replacement is being installed. Retry only for that genuinely empty
        // case, so the ordinary path remains unchanged and has no added wait.
        if all.is_empty() {
            let end = Instant::now() + Duration::from_millis(1500);
            while Instant::now() < end && !stopped() {
                sleep(20);
                all = self.p.windows(app)?;
                if !all.is_empty() { break; }
            }
        }
        let own = self.apps.get(&app.pid).and_then(|m| m.window);
        let modal = all.iter().find(|w| w.modal);
        let w = modal.or_else(|| all.iter().find(|w| Some(w.key) == own && !w.popup)).or_else(|| all.iter().find(|w| w.focused && !w.popup))
            .or_else(|| all.iter().find(|w| !w.popup)).or_else(|| all.first()).cloned().ok_or_else(|| format!("{} has no window", app.name))?;
        if !w.modal && !w.popup { self.apps.entry(app.pid).or_default().window = Some(w.key); }
        Ok((w, all))
    }

    fn read(&mut self, app: &AppInfo, search: Option<&str>, everything: bool) -> Res<Screen<P::El>> {
        let options = ReadOptions { search: search.map(|s| s.to_lowercase()) };
        let (window, all) = self.window(app)?;
        let mut printer = Printer::new();
        let others: Vec<String> = all.iter().filter(|w| w.key != window.key && !w.popup && !w.title.is_empty()).map(|w| format!("\"{}\"", clip(&w.title, 40))).collect();
        if !others.is_empty() && !everything { printer.note(format!("# other windows ({{window:\"title\"}} step switches): {}", tally(&others))); }
        // The working window, then any open menu on top of it.
        for w in std::iter::once(&window).chain(all.iter().filter(|w| w.key != window.key && (w.popup || everything))) {
            printer.title = w.title.clone();
            printer.screen.menu |= w.popup;
            printer.note(if w.popup { "# open menu".into() } else { format!("# window \"{}\"{}", clip(&w.title, 80), if w.modal { " (dialog: answer it first)" } else { "" }) });
            let tree = match self.p.tree(w, &options) { Ok(t) => t, Err(_) if w.key != window.key => continue, Err(e) => return Err(e) };
            printer.screen.busy |= tree.busy;
            printer.screen.partial |= tree.partial;
            printer.screen.windows.push(w.key);
            printer.show(&tree.root);
        }
        let mut screen = printer.screen;
        let m = self.apps.entry(app.pid).or_default();
        m.ids.assign(&mut screen, m.screen.as_ref());
        m.screen = Some(screen.clone());
        Ok(screen)
    }

    fn spots(&mut self, app: &AppInfo) -> Res<Vec<Entry<P::El>>> {
        let (w, _) = self.window(app)?;
        let picture = self.p.capture(Some(&w))?;
        let found = self.p.read_picture(&picture)?;
        let mut out = vec![];
        for (i, (s, r)) in found.into_iter().enumerate() {
            let c = r.center();
            out.push(Entry { id: format!("t{}", i + 1), text: format!("Text \"{}\"", clip(&s, 160)), role: "Text", label: s, value: String::new(),
                target: Some(Target::Spot(Point { x: picture.origin.x + c.x, y: picture.origin.y + c.y })), cells: vec![], places: vec![], enabled: true, focused: false, expanded: None });
        }
        let known = &mut self.apps.entry(app.pid).or_default().ids.known;
        known.retain(|k, _| !k.starts_with('t'));
        for e in &out { known.insert(e.id.clone(), e.clone()); }
        Ok(out)
    }

    // ---- state, open, screenshot

    fn state(&mut self, a: &Value) -> Res<Reply> {
        let app = self.running(a)?;
        if let Some(t) = arg(a, "window") { self.switch(&app, t)?; }
        if let Some(id) = arg(a, "read") {
            if self.apps.get(&app.pid).is_none_or(|m| m.screen.is_none()) { self.read(&app, None, false)?; }
            let mut act = self.begin(app);
            let Target::El(e) = self.resolve(&mut act, &Ref::Name(id.into()), Need::Any)? else { return Err(format!("{id} is a spot on screen")) };
            let t = self.p.text(&e);
            return Ok(if t.is_empty() { format!("(no text in {id})") } else { let n = t.chars().count(); if n > 40000 { t.chars().take(40000).collect::<String>() + &format!("\n(cut at 40000 of {n} characters)") } else { t } }.into());
        }
        let everything = flag(a, "all");
        let count = |s: &Screen<P::El>| s.entries.iter().filter(|e| !e.is_note()).count();
        let first = self.apps.get(&app.pid).is_none_or(|m| m.screen.is_none());
        let mut screen = self.read(&app, None, everything)?;
        let loading = Instant::now();
        // Some apps (GTK 4) start describing themselves only once they have been asked, and are empty until then.
        while (screen.busy && loading.elapsed() < Duration::from_secs(4) || first && count(&screen) == 0 && loading.elapsed() < Duration::from_millis(2500)) && !stopped() { sleep(120); screen = self.read(&app, None, everything)?; }
        let mut lines: Vec<String>;
        if let Some(find) = arg(a, "find").map(|f| f.trim().to_lowercase()).filter(|f| !f.is_empty()) {
            let hits = |s: &Screen<P::El>| s.entries.iter().filter(|e| if e.is_note() { e.text.starts_with("# window") } else { e.says(&find) }).map(|e| e.line()).collect::<Vec<_>>();
            lines = hits(&screen);
            // Text typed into a search field is not what was asked for.
            if screen.entries.iter().filter(|e| e.says(&find)).all(|e| e.role == "TextField") { screen = self.read(&app, Some(&find), everything)?; lines = hits(&screen); }
            if lines.iter().all(|l| l.starts_with('#')) {
                match self.spots(&app) {
                    Ok(s) => lines.extend(s.iter().filter(|e| e.label.to_lowercase().contains(&find)).map(|e| e.line())),
                    Err(why) => lines.push(format!("# the picture was not read: {why}")),
                }
            }
        } else {
            lines = screen.entries.iter().map(|e| e.line()).collect();
            if count(&screen) < 3 { lines.extend(self.p.hint(&app).map(|h| format!("# {h}"))); }
            if flag(a, "ocr") || count(&screen) < 3 {
                if let Ok(s) = self.spots(&app) { if !s.is_empty() { lines.push("# text read from the picture (click an id to press at that spot)".into()); lines.extend(s.iter().map(|e| e.line())); } }
            }
        }
        let mut more = if screen.partial { "\n(app answered slowly: list may be partial)".to_string() } else { String::new() };
        if lines.len() > MAX_LINES { more = format!("\n(+{} more lines: pass find to narrow)", lines.len() - MAX_LINES); lines.truncate(MAX_LINES); }
        Ok(format!("{} pid={}{}\n{}{more}", app.name, app.pid, if app.front { " front" } else { "" }, lines.join("\n")).into())
    }

    fn open(&mut self, a: &Value) -> Res<Reply> {
        let app = self.launch(arg(a, "app").unwrap_or(""), arg(a, "file").or(arg(a, "url")))?;
        // The file manager shows a file in its folder.
        let folder = |f: &str| if app.id.eq_ignore_ascii_case("explorer") && std::path::Path::new(f).is_file() { std::path::Path::new(f).parent().map(|p| p.to_string_lossy().into_owned()) } else { None };
        let shown = arg(a, "file").filter(|f| !f.contains("://")).and_then(|f| { let f = folder(f).unwrap_or_else(|| f.into()); self.show_document(&app, &f) });
        let shown = shown.or_else(|| {
            let (file, window) = (arg(a, "file").filter(|f| folder(f).is_some())?, self.apps.get(&app.pid)?.window?);
            if self.p.choose_file(window, file) { None } else { Some("this is the folder of the file, which could not be chosen in it".into()) }
        });
        // A window can be there before anything in it is.
        let end = Instant::now() + Duration::from_millis(2500);
        while Instant::now() < end && !stopped() && self.read(&app, None, false)?.entries.iter().filter(|e| !e.is_note()).count() < 3 { sleep(60); }
        let mut r = match self.state(&serde_json::json!({"app": app.pid.to_string()})) {
            Ok(r) => r,
            Err(first) => {
                // The bootstrap PID of a Store app can disappear between the
                // launch reply and this first state read. Resolve the app by
                // its requested name once more before surfacing the failure.
                let Some(current) = self.find_app(arg(a, "app").unwrap_or(""))? else { return Err(first) };
                self.state(&serde_json::json!({"app": current.pid.to_string()}))?
            }
        };
        if let Some(note) = shown { r.text = format!("note: {note}\n{}", r.text); }
        Ok(r)
    }

    /// Work in the window that shows this file. Windows give only a title, so a window that was there before may show
    /// another file of the same name: then it says so.
    fn show_document(&mut self, app: &AppInfo, file: &str) -> Option<String> {
        let name = file.rsplit(['/', '\\']).next()?.to_lowercase();
        let stem = name.rsplit_once('.').map_or(name.as_str(), |s| s.0).to_string();
        let folder = file.rsplit(['/', '\\']).nth(1).unwrap_or("").to_lowercase();
        let end = Instant::now() + Duration::from_millis(1500);
        loop {
            let all = self.p.windows(app).ok()?;
            let own = self.apps.get(&app.pid).and_then(|m| m.window);
            let fit: Vec<_> = all.iter().filter(|w| !w.popup && !stem.is_empty() && w.title.to_lowercase().contains(&stem)).collect();
            let best = fit.iter().find(|w| Some(w.key) == own).or_else(|| fit.iter().find(|w| !folder.is_empty() && w.title.to_lowercase().contains(&folder))).or(if fit.len() == 1 { fit.first() } else { None });
            if let Some(w) = best {
                let (key, opened) = (w.key, Some(w.key) == own);
                self.apps.entry(app.pid).or_default().window = Some(key);
                return if opened { None } else { Some(format!("\"{}\" was open already and is taken for this file by its title: check that it is", w.title)) };
            }
            if Instant::now() >= end || stopped() { return Some(format!("no window is called {name}: check that what follows is that file")); }
            sleep(60);
        }
    }

    /// At most `longest` pixels on its long side. Remembers how its pixels map to the screen, so {click:[x,y]} can
    /// take coordinates read straight off the picture.
    fn picture(&mut self, app: Option<&AppInfo>, longest: f64) -> Res<(Vec<u8>, usize, usize)> {
        let mut window = 0;
        let p = match app { Some(app) => { let (w, _) = self.window(app)?; window = w.key; self.p.capture(Some(&w))? } None => self.p.capture(None)? };
        if p.w == 0 || p.h == 0 { return Err("nothing to take a picture of".into()); }
        let scale = (longest / p.w.max(p.h) as f64).min(1.0);
        let (w, h, rgb) = shrink(&p, scale);
        if let Some(app) = app { self.apps.entry(app.pid).or_default().shot = Some(Shot { window, w: w as f64, h: h as f64, scale: 1.0 / scale }); }
        let mut out = vec![];
        jpeg_encoder::Encoder::new(&mut out, 78).encode(&rgb, w as u16, h as u16, jpeg_encoder::ColorType::Rgb).map_err(|e| e.to_string())?;
        Ok((out, w, h))
    }

    fn screenshot(&mut self, a: &Value) -> Res<Reply> {
        let app = if arg(a, "app").is_some() { Some(self.running(a)?) } else { None };
        let (jpeg, w, h) = self.picture(app.as_ref(), 1280.0)?;
        Ok(Reply { text: format!("{w}x{h}{}", if app.is_some() { "; act on this app with [x,y] = pixels of this picture" } else { " whole screen" }), jpeg: Some(jpeg) })
    }

    fn switch(&mut self, app: &AppInfo, title: &str) -> Res<()> {
        let q = title.to_lowercase();
        let all = self.p.windows(app)?;
        // Part of a title that fits several windows does not say which one is meant.
        let mut fit: Vec<&str> = all.iter().map(|w| w.title.as_str()).filter(|t| t.to_lowercase().contains(&q)).collect();
        fit.sort(); fit.dedup();
        if fit.len() > 1 && !fit.iter().any(|t| t.to_lowercase() == q) { return Err(format!("\"{title}\" fits several windows, give the whole title: {}", fit.join(", "))); }
        let w = all.iter().find(|w| w.title.to_lowercase() == q).or_else(|| all.iter().find(|w| w.title.to_lowercase().contains(&q)))
            .ok_or_else(|| format!("no window \"{title}\"; have: {}", all.iter().map(|w| w.title.as_str()).filter(|t| !t.is_empty()).collect::<Vec<_>>().join(", ")))?;
        self.apps.entry(app.pid).or_default().window = Some(w.key);
        Ok(())
    }

    // ---- finding things

    fn begin(&mut self, app: AppInfo) -> Act { self.all = false; (self.filled, self.opened, self.hung, self.writing, self.wrote) = (None, None, None, None, None); let start: HashSet<String> = self.apps.get(&app.pid).and_then(|m| m.screen.as_ref()).map(|s| s.entries.iter().map(|e| e.id.clone()).collect()).unwrap_or_default(); Act { begun: start.clone(), start, app, end: Instant::now() + Duration::from_secs_f64(BUDGET), stale: false, inside: false, notes: vec![], look: None, focused: None, seen: vec![], modals: vec![], question: None, miss: Miss::Final, looked: false, again: false, lost: None } }

    /// Read again. If our own steps made the app open or switch to another window, that is where we work now;
    /// windows others focus are ignored.
    fn reread(&mut self, act: &mut Act, search: Option<&str>) -> Res<Screen<P::El>> {
        (act.stale, act.looked) = (false, true);
        self.follow(act)?;
        self.read(&act.app.clone(), search, false)
    }

    fn follow(&mut self, act: &mut Act) -> Res<()> {
        if !act.inside { return Ok(()); }
        let all = self.p.windows(&act.app)?;
        let focused = all.iter().find(|w| w.focused && !w.popup).map(|w| w.key);
        // A new window need not have the focus: we work in the background, and window managers may refuse it.
        let new = all.iter().find(|w| !w.popup && !act.seen.contains(&w.key)).map(|w| w.key);
        let own = self.apps.get(&act.app.pid).and_then(|m| m.window);
        let moved = focused.filter(|key| focused != act.focused && !own.is_some_and(|own| own != *key && self.p.users(*key, own)));
        if let Some(key) = new.or(moved) { self.apps.entry(act.app.pid).or_default().window = Some(key); }
        act.focused = focused;
        act.seen = all.iter().filter(|w| !w.popup).map(|w| w.key).collect();
        Ok(())
    }

    /// Note which windows there are, so that later ones can be recognised as new.
    fn look_around(&mut self, act: &mut Act) -> Res<()> {
        let all = self.p.windows(&act.app)?;
        act.focused = all.iter().find(|w| w.focused && !w.popup).map(|w| w.key);
        act.seen = all.iter().filter(|w| !w.popup).map(|w| w.key).collect();
        Ok(())
    }

    /// The thing a step is about. If a box was just written into, it is left first: the page may answer that by drawing itself anew,
    /// and a press on its way to a button would get lost. Not for what turned up since, such as a town offered for what was
    /// written: that would go away.
    fn aim(&mut self, act: &mut Act, r: &Ref, need: Need) -> Res<Target<P::El>> {
        let t = self.resolve(act, r, need)?;
        let (Target::El(e), Some((filled, _))) = (&t, &self.filled) else { return Ok(t) };
        let id = |s: &Self, e: &P::El| s.apps.get(&act.app.pid).and_then(|m| m.ids.id(e)).cloned();
        let (to, from) = (id(self, e), id(self, filled));
        // A cell is known by its row: "e12c3" is in e12.
        if to == from || !to.is_some_and(|id| self.was_there(act, id.split('c').next().unwrap_or(&id))) { return Ok(t); }
        let left = self.leave_written(act, false);
        // Then nothing more is pressed.
        if let Some(why) = act.lost.clone() { act.miss = Miss::Final; return Err(why); }
        if left { self.resolve(act, r, need) } else { Ok(t) }
    }

    /// The app may have drawn a box anew after it was set and before it was left, from what it knew until then. Then it is set again.
    /// True if it was. The box stays watched until what took its place has been seen to hold what was written; if that cannot be seen,
    /// `lost` says so.
    fn written_still(&mut self, act: &mut Act) -> bool {
        let Some((e, v, old)) = self.wrote.clone() else { return false };
        if self.p.alive(&e) { return false; }
        let said = v.as_str().map(String::from).unwrap_or_else(|| v.to_string());
        if same(&old, &said) { return false; }
        let (app, mut turn) = (act.app.clone(), 0);
        let why = loop {
            // While the app draws, what takes its place may not be there yet, not have its name, or not yet say what it holds.
            let (mut there, mut now) = (None, String::new());
            self.until(&app, 1500, |s| {
                there = s.now(act, &e).filter(|n| s.p.alive(n));
                if let Some(n) = &there { now = s.p.text(n); }
                there.is_some() && (same(&now, &said) || same(&now, &old))
            });
            match there {
                Some(n) if same(&now, &old) => {
                    self.wrote = None;
                    if std::env::var_os("CU_TRACE").is_some() { eprintln!("written again, for the app had drawn the box anew"); }
                    let Err(why) = self.set(act, &n, &v) else { return true };
                    turn += 1;
                    // The app may draw it anew once more while it is being written again: then once it has come to rest.
                    if act.miss != Miss::Undone || turn == 3 || stopped() || Instant::now() >= act.end { break format!("it could not be set again: {why}"); }
                    self.p.quiet(&app, 600);
                }
                // It has it, perhaps written its own way.
                Some(n) if same(&now, &said) || hidden(&now) || took(&now, &said, &old) => { self.wrote = Some((n, v, old)); return false; }
                Some(_) => break format!("the new one reads \"{}\"", clip(&now, 60)),
                None => break "what took its place cannot be found".into(),
            }
        };
        self.wrote = None;
        act.lost = Some(format!("what was written cannot be confirmed: the app drew the box anew before it was left, and {why}"));
        false
    }

    /// Leave the box that was written into with that in it. The app can draw it anew at any moment until it has been left, also between
    /// a look at it and the leaving, and then what was left was an empty one. So it is looked at again after that.
    fn leave_written(&mut self, act: &mut Act, back: bool) -> bool {
        let mut left = false;
        let begun = Instant::now();
        loop {
            left |= self.written_still(act);
            if act.lost.is_some() { break; }
            if self.leave_box(act, back) { left = true; }
            // Somebody else has the keyboard. That may be the app taking the box away this moment, which shows once it has drawn.
            else if self.wrote.is_some() { self.p.quiet(&act.app, 100); }
            // Also if it was not left: the app can have drawn it anew, without the caret, just before that.
            if !self.written_still(act) { break; }
            left = true;
            if out_of_time(act, begun) { act.lost = Some("what was written cannot be confirmed: the app keeps drawing the box anew".into()); break; }
        }
        self.wrote = None;
        left
    }

    /// What is there before a box is written into: whatever comes up later may be an answer to that. The last look of the act before can
    /// be of a screen that was only half drawn, and then the rest of it would be taken for new.
    fn before_writing(&mut self, act: &mut Act) { if !act.looked { self.p.quiet(&act.app, 60); let _ = self.reread(act, None); } if let Some(s) = self.apps.get(&act.app.pid).and_then(|m| m.screen.as_ref()) { act.start = s.entries.iter().map(|e| e.id.clone()).collect(); } }

    /// Many pages take note of a box only when it is left, which a person does by pressing somewhere else. Until then it shows the
    /// new text and nothing has been saved. `back`: the caret goes back into it afterwards, because a Return may be next.
    fn leave_box(&mut self, act: &mut Act, back: bool) -> bool {
        let Some(e) = self.filled.take().and_then(|(e, _)| self.now(act, &e)) else { return false };
        let Ok(w) = self.enter(act) else { return false };
        if !self.p.leave_box(&w, &e) { return false; }
        self.p.quiet(&act.app, 300);
        act.stale = true;
        if back { if let Some(e) = self.now(act, &e) { self.p.focus(&w, &e); } }
        true
    }

    /// The box that was clicked to write in, which has the caret. If the app has drawn it anew since, it is given the caret again.
    fn caret_back(&mut self, act: &mut Act) -> Option<P::El> {
        let old = self.writing.clone()?;
        if self.p.alive(&old) { return Some(old); }
        // What was typed can have gone with the old one.
        if self.wrote.as_ref().is_some_and(|x| x.0 == old) { self.written_still(act); }
        let e = self.now(act, &old)?;
        let w = self.enter(act).ok()?;
        if self.p.focus(&w, &e) && self.all { let ctrl = Mods { ctrl: true, ..Mods::default() }; let _ = self.with_input(act, |x, w| x.p.key(w, "a", ctrl)); }
        if self.filled.as_ref().is_some_and(|f| f.0 == old) { self.filled = Some((e.clone(), self.filled.take()?.1)); }
        self.writing = Some(e.clone());
        Some(e)
    }

    /// What was read while the app drew its page anew had no name yet and got an id of its own. So it is known by its kind and name, if there
    /// is one such thing, and if this is still the page the step began on: the next page of a form can ask for a name as well.
    fn called_the_same(&self, act: &Act, id: &str, screen: &Screen<P::El>) -> Option<P::El> {
        let known = &self.apps.get(&act.app.pid)?.ids.known;
        let e = known.get(id).filter(|e| !e.label.is_empty())?;
        let alike = |a: &Entry<P::El>, b: &Entry<P::El>| a.role == b.role && a.label == b.label;
        let was: Vec<_> = act.start.iter().filter_map(|id| known.get(id)).filter(|x| !x.label.is_empty()).collect();
        if was.iter().filter(|x| screen.entries.iter().any(|y| alike(x, y))).count() * 5 < was.len() * 4 { return None; }
        let mut same = screen.entries.iter().filter(|x| alike(x, e));
        match (same.next().and_then(|x| x.target.clone()), same.next()) { (Some(Target::El(t)), None) => Some(t), _ => None }
    }

    /// The element itself, or what took its place if the app has made that part of its screen anew. None if it is gone.
    fn now(&mut self, act: &mut Act, e: &P::El) -> Option<P::El> {
        if self.p.alive(e) { return Some(e.clone()); }
        let id = self.apps.get(&act.app.pid)?.ids.id(e)?.clone();
        let stale = act.stale;
        let screen = self.reread(act, None).ok()?;
        act.stale = stale;
        Ids::on(&id, &screen).or_else(|| self.called_the_same(act, &id, &screen))
    }

    /// Wait until this is true of an element, or of what takes its place meanwhile.
    fn becomes(&mut self, act: &mut Act, e: &mut P::El, ms: u64, mut ok: impl FnMut(&mut Self, &P::El) -> bool) -> bool {
        let app = act.app.clone();
        self.until(&app, ms, |s| match s.now(act, e) { Some(n) => { *e = n; ok(s, e) } None => false })
    }

    fn resolve(&mut self, act: &mut Act, r: &Ref, need: Need) -> Res<Target<P::El>> {
        let name = match r {
            Ref::At(p) => {
                // Without a screenshot yet, the pixels are those of the one that would be taken now.
                if self.apps.get(&act.app.pid).is_none_or(|m| m.shot.is_none()) { self.picture(Some(&act.app.clone()), 1280.0)?; }
                let s = self.apps.get(&act.app.pid).and_then(|m| m.shot).ok_or("take a screenshot first")?;
                if p.x < 0.0 || p.y < 0.0 || p.x > s.w || p.y > s.h { return Err(format!("[{}, {}] is outside the picture, which is {}x{}", p.x, p.y, s.w, s.h)); }
                // The window may have moved since the picture, or be gone.
                let o = self.p.origin(s.window).ok_or("the window in the last picture is gone: take a new screenshot")?;
                return Ok(Target::Spot(Point { x: o.x + p.x * s.scale, y: o.y + p.y * s.scale }));
            }
            Ref::Name(n) => n.as_str(),
        };
        let digits = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
        if let Some(rest) = name.strip_prefix(['e', 't']) {
            let (n, c) = rest.split_once('c').map_or((rest, None), |(n, c)| (n, Some(c)));
            if digits(n) && c.is_none_or(digits) { return self.resolve_id(act, &name[..1 + n.len()], c.and_then(|c| c.parse().ok())); }
        }
        self.resolve_label(act, name, need)
    }

    fn resolve_id(&mut self, act: &mut Act, id: &str, cell: Option<usize>) -> Res<Target<P::El>> {
        let e = self.apps.get(&act.app.pid).and_then(|m| m.ids.known.get(id)).cloned().ok_or_else(|| format!("unknown id {id}: call state again"))?;
        if let Some(c) = cell { return e.cells.get(c.wrapping_sub(1)).cloned().map(Target::El).ok_or_else(|| format!("{id} has {} columns", e.cells.len())); }
        if let Some(Target::El(el)) = &e.target {
            if !self.p.alive(el) {
                // The app rebuilt this part of its UI: find the element that took its place. One of several with that name may
                // be the wrong one, also when it is the only one left.
                let alike = |n: &&Entry<P::El>| n.role == e.role && !e.label.is_empty() && n.label == e.label;
                let were = self.apps.get(&act.app.pid).and_then(|m| m.screen.as_ref()).map_or(0, |s| s.entries.iter().filter(alike).count());
                let screen = self.reread(act, None)?;
                let are = screen.entries.iter().filter(alike).count();
                return screen.entries.iter().find(|n| n.id == id).or_else(|| if were <= 1 && are == 1 { screen.entries.iter().find(alike) } else { None })
                    .and_then(|n| n.target.clone()).ok_or_else(|| { act.miss = Miss::Unfound; format!("{id} ({}) is gone from the screen", e.text) });
            }
        }
        e.target.ok_or_else(|| format!("{id} is not something to act on"))
    }

    fn resolve_label(&mut self, act: &mut Act, name: &str, need: Need) -> Res<Target<P::El>> {
        let fresh = !act.stale;
        if fresh {
            if let Some(Match::One(hit)) = self.apps.get(&act.app.pid).and_then(|m| m.screen.as_ref()).map(|s| find(name, &s.entries, need, false)) {
                if let Some(t) = hit.target.clone() { if !matches!(&t, Target::El(e) if !self.p.alive(e)) { return Ok(t); } }
            }
        }
        // Not there yet: the previous step may still be opening it.
        let app = act.app.clone();
        let begun = Instant::now();
        let mut settled = fresh;
        let mut out = None;
        self.until(&app, if fresh { 600 } else { 2500 }, |x| {
            if begun.elapsed() > Duration::from_millis(5) || fresh { x.p.quiet(&act.app, 300); }
            // Only a part of a name: something that is called exactly this may still be on its way.
            let part = fresh || begun.elapsed() > Duration::from_millis(900);
            out = x.look_for(act, name, need, part, std::mem::take(&mut settled)).transpose();
            // The old menu may be on its way out while the new one is there already.
            if x.hung.is_some() && begun.elapsed() < Duration::from_millis(600) && matches!(&out, Some(Err(why)) if why.contains(" fits ")) { out = None; }
            out.is_some()
        });
        if let Some(found) = out { return found; }
        // Scrolled out of view, or drawn without an accessibility element.
        let screen = self.reread(act, Some(name))?;
        if let Some(e) = cell(name, &screen.entries) { self.p.scroll_into_view(&e); return Ok(Target::El(e)); }
        match find(name, &screen.entries, need, true) {
            Match::One(hit) => { if let Some(n) = piece(name, hit) { act.notes.push(n); } return Ok(hit.target.clone().unwrap()); }
            Match::Many(all) => return Err(format!("\"{name}\" fits {} things, use the id of the one you mean: {}", all.len(), choices(&all, &screen.entries))),
            Match::None => {}
        }
        // Something is called this, but it is not of the kind that was asked for. The step itself says best what is wrong with it.
        if need != Need::Any { if let Match::One(hit) = find(name, &screen.entries, Need::Any, false) { return Ok(hit.target.clone().unwrap()); } }
        let w = self.window(&act.app.clone())?.0;
        if let Some(e) = self.p.far_row(&w, name) { return Ok(Target::El(e)); }
        if let Some(e) = self.far_cell(act, name)? { return Ok(Target::El(e)); }
        if need == Need::Any {
            if let Ok(spots) = self.spots(&act.app.clone()) {
                if let Match::One(hit) = find(name, &spots, need, true) { act.notes.push(format!("\"{name}\" found by reading the picture")); return Ok(hit.target.clone().unwrap()); }
            }
        }
        act.miss = Miss::Unfound;
        Err(format!("nothing labelled \"{name}\" on screen{}. {}", if need == Need::Any { "" } else { " that takes a value" }, nearby(name, &screen.entries, need)))
    }

    /// "Water, February" in a row that its table makes only when it comes into view: the table is moved along until it does.
    fn far_cell(&mut self, act: &mut Act, name: &str) -> Res<Option<P::El>> {
        let Some((_, column)) = name.rsplit_once(", ").map(|(r, c)| (r, c.to_lowercase())) else { return Ok(None) };
        let screen = self.reread(act, None)?;
        // The first row in view of a table that has such a column and goes on, and how far one view of it reaches.
        let goes_on = |s: &Screen<P::El>| s.entries.iter().enumerate().find_map(|(i, e)| {
            let (seen, all) = e.text.strip_prefix("# rows ")?.split_once(" of ")?;
            let (a, b) = seen.split_once('-')?;
            let (a, b, all): (f64, f64, f64) = (a.parse().ok()?, b.parse().ok()?, all.split(' ').next()?.parse().ok()?);
            let row = s.entries[i..].iter().find(|x| x.role == "Row").filter(|x| x.places.iter().any(|p| p.to_lowercase().ends_with(&format!(", {column}"))))?;
            if let Some(Target::El(x)) = &row.target { Some((x.clone(), (b - a).max(1.0) / (all - (b - a)).max(1.0))) } else { None }
        });
        let Some((_, step)) = goes_on(&screen) else { return Ok(None) };
        let (mut at, until) = (0.0, act.end.min(Instant::now() + Duration::from_secs(8)));
        while Instant::now() < until && !stopped() {
            let Some((row, _)) = goes_on(&self.reread(act, None)?) else { return Ok(None) };
            if !self.p.scroll_to(&row, f64::min(at, 1.0)) { return Ok(None); }
            self.p.quiet(&act.app, 200);
            if let Some(e) = cell(name, &self.reread(act, None)?.entries) { self.p.scroll_into_view(&e); return Ok(Some(e)); }
            if at >= 1.0 { break; }
            at += step;
        }
        Ok(None)
    }

    /// One look at the screen for it. None if it is not there (yet).
    fn look_for(&mut self, act: &mut Act, name: &str, need: Need, part: bool, settled: bool) -> Res<Option<Target<P::El>>> {
        let screen = self.reread(act, None)?;
        // The box in a cell, if there is one, is called the same and is what is meant.
        let boxed = screen.entries.iter().any(|e| !e.is_note() && e.role != "Row" && e.label.to_lowercase() == name.to_lowercase());
        if let Some(e) = cell(name, &screen.entries).filter(|_| !boxed) { return Ok(Some(Target::El(e))); }
        match find(name, &screen.entries, need, part) {
            Match::One(hit) => { if let Some(n) = piece(name, hit) { act.notes.push(n); } return Ok(hit.target.clone()); }
            Match::Many(all) => {
                // A link and the words in it, both of the same name: whichever is pressed, it is the same press.
                let places: Vec<Option<Rect>> = all.iter().map(|e| if let Some(Target::El(x)) = &e.target { self.p.rect(x) } else { None }).collect();
                if let Some(Some(big)) = places.iter().max_by(|a, b| a.map_or(0.0, |r| r.w * r.h).total_cmp(&b.map_or(0.0, |r| r.w * r.h))) {
                    let same_role = all.iter().all(|e| e.role == all[0].role);
                    let inside = |r: &Rect| r.w > 0.0 && r.x >= big.x - 2.0 && r.y >= big.y - 2.0 && r.x + r.w <= big.x + big.w + 2.0 && r.y + r.h <= big.y + big.h + 2.0
                        && (!same_role || (r.center().x - big.center().x).abs() < 3.0 && (r.center().y - big.center().y).abs() < 3.0);
                    if places.iter().all(|p| p.as_ref().is_some_and(inside)) { return Ok(all[0].target.clone()); }
                }
                return Err(format!("\"{name}\" fits {} things, use the id of the one you mean: {}", all.len(), choices(&all, &screen.entries)));
            }
            Match::None => {}
        }
        if self.open_again(act, &screen) { return Ok(None); }
        // Nothing is on its way, and a table goes on out of view: a row that is called exactly this is no reason to wait.
        if settled && screen.entries.iter().any(|e| e.text.starts_with("# rows ")) {
            let q = name.to_lowercase();
            let row = |e: &&Entry<P::El>| { let l = e.label.to_lowercase(); e.role == "Row" && (l == q || l.split(" | ").next() == Some(&q)) };
            return Ok(self.reread(act, Some(name))?.entries.iter().find(row).and_then(|e| e.target.clone()));
        }
        Ok(None)
    }

    fn element(&mut self, act: &mut Act, r: &Ref, need: Need) -> Res<P::El> {
        match self.aim(act, r, need)? { Target::El(e) => Ok(e), Target::Spot(_) => Err("that is a spot on screen, not an element: click it instead".into()) }
    }

    /// {replace:"Tuesday", with:"Friday"} names the text itself: the field that has it, if only one does or it has the focus.
    fn holder(&mut self, act: &mut Act, r: &Ref, find: &str) -> Res<Option<P::El>> {
        let Ref::Name(name) = r else { return Ok(None) };
        if !(find.contains(name.as_str()) || name.contains(find)) || self.apps.get(&act.app.pid).is_some_and(|m| m.ids.known.contains_key(name)) { return Ok(None); }
        let fields: Vec<_> = self.reread(act, None)?.entries.into_iter().filter(|e| matches!(e.role, "TextArea" | "TextField")).filter_map(|e| if let Some(Target::El(x)) = e.target { Some((e.focused, x)) } else { None }).collect();
        let mut hits: Vec<_> = fields.into_iter().filter(|(_, x)| self.p.text(x).contains(find)).collect();
        if hits.len() > 1 { hits.retain(|h| h.0); }
        Ok((hits.len() == 1).then(|| hits.remove(0).1))
    }

    fn point(&mut self, act: &mut Act, t: &Target<P::El>) -> Res<Point> {
        let mut e = match t { Target::Spot(p) => return Ok(*p), Target::El(e) => e.clone() };
        // What was made just now may not have found its place yet.
        let mut at = None;
        self.becomes(act, &mut e, 480, |s, e| {
            s.p.scroll_into_view(e);
            at = s.p.rect(e).filter(|r| r.w > 0.0 && r.h > 0.0).map(|r| r.center());
            at.is_some()
        });
        // Nothing was pressed yet, and the next look may find what took its place.
        if at.is_none() { act.miss = Miss::Undone; }
        at.ok_or("element has no place on screen".into())
    }

    fn enter(&mut self, act: &mut Act) -> Res<Window<P::El>> {
        if !act.inside {
            let left = act.end.saturating_duration_since(Instant::now()).as_millis() as u64;
            if !self.p.enter(&act.app, left.max(100)) { act.miss = Miss::Final; return Err(if stopped() { "stopped".into() } else { "another agent kept this app busy; try again".into() }); }
            act.inside = true;
            self.look_around(act)?;
        } else { self.follow(act)?; }
        Ok(self.window(&act.app)?.0)
    }

    fn exit(&mut self, act: &mut Act) { if act.inside { self.p.end_input(); self.p.leave(); act.inside = false; } }

    /// Give the window its input and run `f`. The platform decides what that takes; often nothing.
    fn with_input<T>(&mut self, act: &mut Act, f: impl FnOnce(&mut Self, &Window<P::El>) -> Res<T>) -> Res<T> {
        let mut w = self.enter(act)?;
        // A window that closed or was swapped for another in that very moment cannot take it: ask which one it is now.
        if self.p.begin_input(&w).is_err() { sleep(60); w = self.enter(act)?; self.p.begin_input(&w)?; }
        self.look_around(act)?; // taking the keyboard may make the app call this window focused: that is no news
        f(self, &w)
    }

    fn mouse(&mut self, act: &mut Act, at: Point, what: Mouse, mods: Mods) -> Res<()> {
        if act.look.is_none() { act.look = self.look(&act.app.clone()); }
        // A menu that is open takes the mouse, not the window under it.
        let menu = self.p.windows(&act.app)?.into_iter().find(|w| w.popup);
        self.with_input(act, |s, w| s.p.mouse(menu.as_ref().unwrap_or(w), at, what, mods))
    }

    fn look(&mut self, app: &AppInfo) -> Option<Vec<u8>> {
        let (w, _) = self.window(app).ok()?;
        self.p.capture(Some(&w)).ok().map(|p| thumbnail(&p))
    }

    fn click(&mut self, act: &mut Act, t: &Target<P::El>, right: bool, count: u32, mods: Mods) -> Res<()> {
        // A switch may glide to its other side, and has not told the app before it is there.
        let was = match t { Target::El(e) if !right && count == 1 && matches!(self.role(act, e), "CheckBox" | "Switch") => self.p.checked(e).map(|on| (e.clone(), on)), _ => None };
        self.click_once(act, t, right, count, mods)?;
        if let Some((mut e, on)) = was { self.becomes(act, &mut e, 400, |x, e| x.p.checked(e) != Some(on)); }
        Ok(())
    }

    fn click_once(&mut self, act: &mut Act, t: &Target<P::El>, right: bool, count: u32, mods: Mods) -> Res<()> {
        let plain = mods == Mods::default();
        if let Target::El(e) = t {
            let entry = self.entry(act, e);
            // Save, Next, OK... are often enabled a moment after the field before them is filled in.
            if !right && entry.as_ref().is_some_and(|x| !x.enabled) {
                let app = act.app.clone();
                if !self.until(&app, 400, |s| s.reread(act, None).is_ok() && s.entry(act, e).is_none_or(|x| x.enabled)) { act.miss = Miss::Final; return Err("it is disabled (greyed out)".into()); }
            }
            if right { if plain && self.p.show_menu(e) { return Ok(()); } }
            else if count == 1 && plain {
                if let Some(entry) = &entry {
                    if entry.is_text() || entry.role == "Stepper" {
                        (self.writing, self.all) = (Some(e.clone()), false);
                        let w = self.enter(act)?;
                        if self.p.focus(&w, e) { return Ok(()); }
                        self.press_mouse(act, t, false, 1, mods)?;
                        // The next keys are meant for it. Not every app says where its caret is, so this only waits.
                        let app = act.app.clone();
                        if self.until(&app, 300, |s| s.reread(act, None).is_ok() && s.entry(act, e).is_none_or(|x| x.focused)) { return Ok(()); }
                        // But while another box has it, they would go there: an app that is frozen just now has not heard of the click yet.
                        let mut other = String::new();
                        let moved = self.until(&app, 2500, |s| s.reread(act, None).is_ok_and(|now| match now.entries.iter().find(|x| x.focused && x.is_text() && !matches!(&x.target, Some(Target::El(t)) if t == e)) {
                            Some(x) => { other = x.label.clone(); false }
                            None => true,
                        }));
                        if moved || other.is_empty() || !self.p.alive(e) { return Ok(()); }
                        act.miss = Miss::Undone;
                        return Err(format!("this did not take the caret, which is still in \"{}\"", clip(&other, 40)));
                    }
                    if entry.role == "Row" && self.p.select(e) { return Ok(()); }
                }
                // An error says that it was not pressed.
                let pressed = self.p.press(e).inspect_err(|x| act.miss = if x.contains("disabled") || doubtful(x) { Miss::Final } else { Miss::Undone })?;
                if pressed || self.p.select(e) { return Ok(()); }
            }
        }
        self.press_mouse(act, t, right, count, mods)
    }

    fn press_mouse(&mut self, act: &mut Act, t: &Target<P::El>, right: bool, count: u32, mods: Mods) -> Res<()> {
        // What the app has still to draw can push it to another place.
        if self.enter(act).is_ok_and(|w| self.p.caught_up(&w)) { act.stale = true; }
        // The picture takes a while, in which the thing can move: it comes before the place is looked up, not after.
        if act.look.is_none() { act.look = self.look(&act.app.clone()); }
        let at = self.point(act, t)?;
        self.p.aim(if let Target::El(e) = t { Some(e) } else { None });
        let r = self.mouse(act, at, Mouse::Click { right, count }, mods);
        self.p.aim(None);
        // Something else was there: a page may have moved in that very moment.
        if r.is_err() { act.miss = Miss::Undone; }
        r
    }

    fn value_of(&self, app: &AppInfo, e: &P::El) -> Option<String> { self.apps.get(&app.pid)?.screen.as_ref()?.entries.iter().find(|x| matches!(&x.target, Some(Target::El(t)) if t == e)).map(|x| x.value.clone()) }
    fn role(&self, act: &Act, e: &P::El) -> &'static str { self.entry(act, e).map_or("", |x| x.role) }
    fn entry(&self, act: &Act, e: &P::El) -> Option<Entry<P::El>> {
        let m = self.apps.get(&act.app.pid)?;
        m.screen.iter().flat_map(|s| s.entries.iter()).chain(m.ids.known.values()).find(|x| matches!(&x.target, Some(Target::El(t)) if t == e)).cloned()
    }

    /// One rule for every step. One that names a state ("Country is Japan") and not a deed can be done again without harm: before it is
    /// called a failure, it is done again from the start, with everything looked up anew, once the app has come to rest. A press is a
    /// deed, and only repeated if nothing was pressed yet.
    fn carry_out(&mut self, act: &mut Act, step: &Step) -> Res<()> {
        let waits = matches!(step, Step::Wait(_) | Step::WaitFor(..) | Step::Expect(..));
        self.hung = match step {
            Step::Click { on: Ref::Name(_), right: false, count: 1, times: 1, mods } if *mods == Mods::default() => self.opened.take(),
            _ if waits => None,
            _ => { self.opened = None; None }
        };
        let list = self.apps.get(&act.app.pid).and_then(|m| m.list.clone());
        if !waits && !matches!(step, Step::Key(..) | Step::Type(_, None)) { self.writing = None; }
        let begun = Instant::now();
        for turn in 0.. {
            let said = act.notes.len();
            (act.miss, act.again) = (Miss::Final, turn > 0);
            let Err(why) = self.run(act, step) else { return Ok(()) };
            if waits || act.miss == Miss::Final || doubtful(&why) || turn >= 2 && !replaced(&why) || out_of_time(act, begun) { return Err(why); }
            // An option of a drop-down that the step before opened, and that says what it offers only while it is open.
            if let (Some((e, names)), Step::Click { on: Ref::Name(n), right: false, count: 1, mods, .. }, Miss::Unfound) = (&list, step, act.miss) {
                if names.is_empty() && *mods == Mods::default() && self.set(act, &e.clone(), &Value::from(n.as_str())).is_ok() { act.notes.truncate(said); act.stale = true; return Ok(()); }
                act.miss = Miss::Unfound;
            }
            if act.miss == Miss::Unfound && !self.coming_up(act) { return Err(why); }
            act.notes.truncate(said);
            if let (Some(l), Some(m)) = (&list, self.apps.get_mut(&act.app.pid)) { m.list = Some(l.clone()); }
            self.p.quiet(&act.app, 600);
            act.stale = true;
        }
        unreachable!("one of the turns is the last")
    }

    fn opener(&mut self, act: &Act, e: &P::El, x: &Entry<P::El>) -> Option<Opener<P::El>> {
        if x.label.trim().is_empty() || x.expanded == Some(true) || matches!(x.role, "PopUpButton" | "Row") ||
            x.expanded.is_none() && !matches!(x.role, "MenuItem" | "MenuButton") { return None; }
        let screen = self.apps.get(&act.app.pid)?.screen.as_ref()?;
        if screen.windows.len() != 1 { return None; }
        let o = Opener { el: e.clone(), role: x.role, label: x.label.clone(), window: *screen.windows.first()?,
            place: self.p.rect(e).filter(|r| r.w > 0.0 && r.h > 0.0), expanded: x.expanded, menu: screen.menu };
        matches!(&o.find(screen)?.target, Some(Target::El(t)) if t == e).then_some(o)
    }

    // A menu item can just be a command. Remember it only if we saw it open something.
    fn opened_menu(&mut self, act: &mut Act, o: Opener<P::El>) -> Option<Opener<P::El>> {
        self.p.quiet(&act.app, 100);
        let screen = self.reread(act, None).ok()?;
        let x = o.find(&screen)?;
        (x.expanded == Some(true) || !o.menu && screen.menu).then_some(o)
    }

    // Drawing a new button need not close its menu. Look at both on this same reading.
    fn open_again(&mut self, act: &Act, screen: &Screen<P::El>) -> bool {
        let Some(o) = &self.hung else { return false };
        if screen.menu || stopped() || Instant::now() >= act.end { return false; }
        let Some(x) = o.find(screen) else { return false };
        if x.expanded != o.expanded { return false; }
        let Some(Target::El(now)) = &x.target else { return false };
        if *now != o.el && (self.p.alive(&o.el) || o.place.is_none() || self.p.rect(now) != o.place) { return false; }
        if !self.p.alive(now) { return false; }
        self.hung = None;
        if !self.p.expand(now, true) { let _ = self.p.press(now); }
        true
    }

    /// Is the app still busy with what it shows, or is there nothing on its page yet?
    fn coming_up(&mut self, act: &mut Act) -> bool {
        if self.p.busy(&act.app) { return true; }
        let mut look = |s: &mut Self| s.reread(act, None).ok().map(|x| (x.busy || x.entries.iter().position(|e| e.role == "WebArea").is_some_and(|i| !x.entries[i + 1..].iter().any(|e| e.is_control())), x.entries.iter().filter(|e| e.is_control()).map(|e| e.id.clone()).collect::<Vec<_>>()));
        let was = look(self);
        sleep(250);
        let now = look(self);
        now.as_ref().is_none_or(|n| n.0) || was != now
    }

    fn run(&mut self, act: &mut Act, step: &Step) -> Res<()> {
        if stopped() { return Err("stopped".into()); }
        if Instant::now() >= act.end { return Err(format!("out of time ({BUDGET:.0} s per act)")); }
        match step {
            Step::Wait(s) => { self.exit(act); let end = act.end.min(Instant::now() + Duration::from_secs_f64(*s)); while Instant::now() < end && !stopped() { sleep(10); } return Ok(()); }
            // Usually true at once: only a real wait lets other agents into this app.
            Step::WaitFor(t, gone, s) => {
                if self.wait_for(act, t, *gone, 0.0).is_ok() { return Ok(()); }
                // It may be the answer to what was written, once the box is left.
                if !gone && self.filled.as_ref().is_some_and(|f| f.1) && *s > 1.0 { if self.wait_for(act, t, *gone, 0.7).is_ok() { return Ok(()); } self.leave_box(act, true); }
                self.exit(act);
                return self.wait_for(act, t, *gone, *s);
            }
            Step::Expect(r, v, gone, s) => { if self.expect(act, r, v.as_ref(), *gone, s.min(0.3)).is_ok() { return Ok(()); } self.exit(act); return self.expect(act, r, v.as_ref(), *gone, *s); }
            Step::App(a) => { self.exit(act); act.app = self.launch(a, None)?; return Ok(()); }
            Step::Window(t) => return self.switch(&act.app.clone(), t),
            // What the step before set off has to be over: a press on what is just being replaced reaches nobody.
            _ => { self.enter(act)?; if act.stale { self.p.quiet(&act.app, 300); } }
        }
        // What a drop-down offers can be clicked next. Keys go to the list itself, so then it has to be unfolded.
        if let Some((mut e, mut names)) = self.apps.get_mut(&act.app.pid).and_then(|m| m.list.take()) {
            let known = !names.is_empty();
            if let (false, Step::Click { on: Ref::Name(_), right: false, count: 1, .. }) = (known, step) { self.becomes(act, &mut e, 800, |s, e| { names = s.p.offers(e); !names.is_empty() }); }
            match step {
                Step::Click { on: Ref::Name(n), right: false, count: 1, mods, .. } if *mods == Mods::default() => if let Some(name) = names.iter().find(|x| x.to_lowercase() == n.to_lowercase()) {
                    let r = self.set(act, &e, &Value::from(name.as_str()));
                    act.stale = true;
                    return r;
                },
                Step::Key(..) | Step::Type(_, None) if known => { if let Some(e) = self.now(act, &e) { self.press_mouse(act, &Target::El(e), false, 1, Mods::default())?; self.p.quiet(&act.app, 300); } }
                _ => {}
            }
        }
        // A command whose name ends in dots asks something before it does it. The keys that follow are meant for that, and until it
        // is there the window behind would get them.
        if let (Some(before), Step::Key(..) | Step::Type(_, None)) = (act.question.take(), step) {
            let app = act.app.clone();
            self.until(&app, 1500, |x| x.p.windows(&app).is_ok_and(|all| all.iter().any(|w| !w.popup && !before.contains(&w.key))));
            self.enter(act)?;
        }
        act.modals = self.p.windows(&act.app)?.iter().filter(|w| w.modal).map(|w| w.key).collect();
        if let Step::Menu(m) = step { if m.trim_end().ends_with("...") || m.trim_end().ends_with('…') { act.question = Some(act.seen.clone()); } }
        let r = self.perform(act, step);
        act.stale = true;
        r
    }

    fn perform(&mut self, act: &mut Act, step: &Step) -> Res<()> {
        match step {
            Step::Click { on, right, count, times, mods } => {
                let mut t = self.aim(act, on, Need::Any)?;
                self.hung = None;
                let mut opener = None;
                if let (Target::El(e), false, 1, true) = (&t, right, count, *mods == Mods::default()) {
                    // In the background a list is not unfolded over the user's windows: what it offers is known without.
                    let entry = self.entry(act, e);
                    let role = entry.as_ref().map_or("", |x| x.role);
                    if *times == 1 { opener = entry.as_ref().and_then(|x| self.opener(act, e, x)); }
                    if role == "PopUpButton" {
                        let names = self.p.offers(e);
                        if names.is_empty() { if let Some(m) = self.apps.get_mut(&act.app.pid) { m.list = Some((e.clone(), names)); } }
                        else {
                            act.notes.push(format!("it offers: {}. Click one of these, or use set", clip(&names.join(", "), 600)));
                            if let Some(m) = self.apps.get_mut(&act.app.pid) { m.list = Some((e.clone(), names)); }
                            return Ok(());
                        }
                    }
                }
                for i in 0..*times {
                    act.miss = Miss::Final;
                    let mut r = Ok(());
                    if i > 0 {
                        self.p.quiet(&act.app, 300);
                        act.stale = true;
                        if let Target::El(e) = &t { match self.now(act, e).map_or_else(|| self.resolve(act, on, Need::Any), |e| Ok(Target::El(e))) { Ok(now) => t = now, Err(why) => r = Err(why) } }
                    }
                    if r.is_ok() { act.miss = Miss::Final; r = self.click(act, &t, *right, *count, *mods); }
                    // Pressed twice of three times is not to be begun again: only the one that did not come about is.
                    if i > 0 {
                        let begun = Instant::now();
                        while let Err(why) = &r {
                            if act.miss != Miss::Undone || act.again && !replaced(why) || out_of_time(act, begun) { break; }
                            act.again = true;
                            self.p.quiet(&act.app, 300);
                            act.stale = true;
                            act.miss = Miss::Final;
                            r = match self.resolve(act, on, Need::Any) { Ok(now) => { t = now; self.click(act, &t, *right, *count, *mods) } Err(why) => Err(why) };
                        }
                        act.miss = Miss::Final;
                        r = r.map_err(|why| format!("pressed {i} of {times} times, and then: {why}"));
                    }
                    r?;
                }
                self.opened = opener.and_then(|o| self.opened_menu(act, o));
            }
            Step::Hover(on) => { let t = self.resolve(act, on, Need::Any)?; let at = self.point(act, &t)?; self.mouse(act, at, Mouse::Move, Mods::default())?; }
            Step::Drag { from, to, mods } => {
                let (a, b) = (self.resolve(act, from, Need::Any)?, self.resolve(act, to, Need::Any)?);
                let (a, b) = (self.point(act, &a)?, self.point(act, &b)?);
                self.mouse(act, a, Mouse::Drag { to: b }, *mods)?;
            }
            Step::Set(on, v) => {
                let need = match v { Value::Bool(_) => Need::Switch, v if v.as_str().map(on_or_off).unwrap_or_else(|| on_or_off(&v.to_string())).is_some() => Need::Either, _ => Need::Value };
                let e = self.element(act, on, need)?;
                self.before_writing(act);
                self.set(act, &e, v)?;
            }
            Step::Type(s, into) => {
                let mut at = None;
                if let Some(r) = into {
                    let t = self.aim(act, r, Need::Value)?;
                    self.before_writing(act);
                    // These hold no caret: what is typed into them is what they are to be set to.
                    if let Target::El(e) = &t { if matches!(self.role(act, e), "DateField" | "PopUpButton" | "Slider") { return self.set(act, e, &Value::from(s.as_str())); } }
                    self.click(act, &t, false, 1, Mods::default())?;
                    self.confirm_moved(act, &t)?;
                    if let Target::El(e) = t { at = Some(e); }
                }
                if into.is_none() { at = self.caret_back(act); }
                let all = std::mem::take(&mut self.all);
                let was = at.as_ref().map(|e| (e.clone(), self.p.text(e)));
                let notes = act.notes.len();
                self.type_in(act, s, at, into.is_some())?;
                // Drawn anew between the choice of all of it and the first letter: then the old text is still there, beside the new.
                // Or at a line end in it, where a box may be done with what it has: then the rest of the lines went nowhere.
                if let (true, Some((original, old))) = (!s.is_empty() && (all || s.contains('\n')), &was) { if let Some(mut e) = self.now(act, original) {
                    let now = self.p.text(&e);
                    let whole = if all { s.clone() } else { format!("{old}{s}") };
                    if (all || now.len() > old.len()) && interrupted(&now, &whole, if all { old } else { "" }, e != *original) {
                        // The line break was part of the text. Set the complete value only if that exact fragment
                        // is still there. Replaying the keys could submit a form twice or type in another field.
                        act.miss = Miss::Final;
                        if self.p.text(&e) != now || !self.p.set_text(&e, &whole) ||
                            !self.becomes(act, &mut e, 1000, |x, e| x.p.text(e) == whole) {
                            return Err("the field took only part of the replacement; check it before typing again".into());
                        }
                        act.notes.truncate(notes);
                        // A following Tab must leave this editor, even if the old one had the focus.
                        let w = self.enter(act)?;
                        if !self.p.focus(&w, &e) { return Err("the replacement was saved but the new editor did not take the caret".into()); }
                        self.writing = Some(e.clone());
                        self.filled = Some((e.clone(), into.is_some()));
                        self.wrote = Some((e, Value::from(whole), now));
                        return Ok(());
                    }
                    if all && !old.is_empty() && !same(&now, s) && [format!("{s}{old}"), format!("{old}{s}")].iter().any(|x| same(&now, x)) { return self.set(act, &e, &Value::from(s.as_str())); }
                    // Or the app put another box there while the keys were on their way, with what it knew before: all of it was to be this.
                    if all && !s.contains('\n') && e != *original && !now.is_empty() && !hidden(&now) && !same(&now, s) && !took(&now, s, old) {
                        act.notes.truncate(notes);
                        return self.set(act, &e, &Value::from(s.as_str()));
                    }
                } }
                if let Some((e, old)) = was {
                    let now = self.p.text(&e);
                    if !self.p.alive(&e) {
                        // Drawn anew already, before anybody could look at it: what it said then is known if it was all of it.
                        if (all || old.is_empty()) && !s.is_empty() && !s.contains(['\n', '\t']) { self.wrote = Some((e, Value::from(s.as_str()), old)); }
                    } else if now != old && !now.is_empty() && !hidden(&now) { self.wrote = Some((e, Value::from(now), old)); }
                }
            }
            Step::Key(keys, times) => {
                self.caret_back(act);
                let wrote = self.wrote.take(); // from here on the app may send it off or tidy it up
                for _ in 0..*times { for (k, m) in keys { self.with_input(act, |x, w| x.p.key(w, k, *m))?; } }
                // Tab only leaves the box. The app can have drawn that anew just before, and then an empty one was left.
                if let ([(k, m)], 1, Some(_)) = (&keys[..], *times, &wrote) { if k == "tab" && !(m.ctrl || m.alt || m.meta) {
                    self.wrote = wrote;
                    let begun = Instant::now();
                    self.p.quiet(&act.app, 150);
                    while self.written_still(act) && !out_of_time(act, begun) {
                        let (Some((e, ..)), Ok(w)) = (self.wrote.clone(), self.enter(act)) else { break };
                        if !self.p.focus(&w, &e) { break; }
                        self.with_input(act, |x, w| x.p.key(w, k, *m))?;
                        self.filled = None;
                        self.p.quiet(&act.app, 150);
                    }
                    self.wrote = None;
                } }
                if keys.iter().any(|(k, _)| matches!(k.as_str(), "tab" | "return" | "enter" | "escape" | "esc")) { self.writing = None; }
                self.all = self.writing.is_some() && keys.last().is_some_and(|(k, m)| k == "a" && *m == Mods { ctrl: true, ..Mods::default() });
            }
            Step::Replace { on, find, with, all } => {
                let e = match self.holder(act, on, find)? { Some(e) => e, None => self.element(act, on, Need::Value)? };
                self.before_writing(act);
                // A page that is just drawing this anew fills it in a moment later.
                let mut e = e;
                let mut whole = self.p.text(&e);
                if !whole.contains(find.as_str()) { self.becomes(act, &mut e, 500, |x, e| { whole = x.p.text(e); whole.contains(find.as_str()) }); }
                let found: Vec<usize> = whole.match_indices(find.as_str()).map(|(at, _)| whole[..at].chars().count()).collect();
                if found.is_empty() { return Err(format!("\"{}\" not found in text", clip(find, 60))); }
                let len = find.chars().count();
                // From the last to the first, so the places still ahead stay where they were.
                let turns = if *all { found.len() } else { 1 };
                let want = whole.replacen(find.as_str(), with, turns);
                let mut fine = true;
                for (done, start) in found[..turns].iter().rev().enumerate() {
                    if self.p.replace(&e, *start, len, with) { continue; }
                    if done > 0 { return Err(format!("only the last {done} of {turns} places were replaced; read the text before going on")); }
                    fine = false;
                    break;
                }
                if !fine || !self.becomes(act, &mut e, 300, |x, e| same(&x.p.text(e), &want)) {
                    let role = self.role(act, &e);
                    if !is_text(role) && !self.p.set_text(&e, &want) { return Err("this text cannot be edited in place: click it and type".into()); }
                    if is_text(role) { self.write(act, &mut e, &want)?; }
                }
                // What is typed next belongs in this text, and only a box that has the caret can be left, which is when many apps take note.
                let w = self.enter(act)?;
                if !self.p.focus(&w, &e) && is_text(self.role(act, &e)) { self.press_mouse(act, &Target::El(e.clone()), false, 1, Mods::default())?; }
                let now = self.p.text(&e);
                if !self.p.alive(&e) { self.wrote = Some((e.clone(), Value::from(want), whole)); }
                else if now != whole && !now.is_empty() { self.wrote = Some((e.clone(), Value::from(now), whole)); }
                self.filled = Some((e, true));
                if *all { act.notes.push(format!("replaced \"{}\" in {turns} place{}", clip(find, 40), if turns == 1 { "" } else { "s" })); }
                else if found.len() > 1 { act.notes.push(format!("\"{}\" occurs {} times; replaced the first (all:true replaces every one)", clip(find, 40), found.len())); }
            }
            Step::Select(on, find) => {
                let named = match on { Ref::Name(n) if !self.apps.get(&act.app.pid).is_some_and(|m| m.ids.known.contains_key(n)) => Some(n.clone()), _ => None };
                let words = find.clone().or(named);
                let held = match &words { Some(w) => self.holder(act, on, w)?, None => None };
                let e = match held { Some(e) => e, None => self.element(act, on, Need::Any)? };
                if !is_text(self.role(act, &e)) {
                    if find.is_some() { return Err("this is not a text field, so no words can be selected in it".into()); }
                    return self.click(act, &Target::El(e), false, 1, Mods::default());
                }
                let whole = self.p.text(&e);
                let found: Vec<usize> = words.iter().flat_map(|w| whole.match_indices(w.as_str())).map(|(at, _)| whole[..at].chars().count()).collect();
                if let Some(f) = find.as_ref().filter(|_| found.is_empty()) { return Err(format!("\"{}\" not found in text", clip(f, 60))); }
                let (start, len) = match (found.first(), &words) { (Some(at), Some(w)) => (*at, w.chars().count()), _ => (0, whole.chars().count()) };
                self.click(act, &Target::El(e.clone()), false, 1, Mods::default())?;
                if !self.p.select_text(&e, start, len) && !self.select_with_keys(act, &e, &whole, start, len)? { return Err("the app does not let words be selected this way: drag over them, or click and use shift with the arrow keys".into()); }
                if found.len() > 1 { act.notes.push(format!("\"{}\" occurs {} times; selected the first (a longer piece of the text picks another)", clip(words.as_deref().unwrap_or(""), 40), found.len())); }
            }
            Step::Menu(path) => self.menu(act, path)?,
            Step::Scroll(on, dx, dy) => { let at = self.scroll_point(act, on)?; self.mouse(act, at, Mouse::Scroll { dx: *dx, dy: *dy }, Mods::default())?; }
            Step::ScrollEnd(on, f) => {
                let e = match on { Some(r) => self.element(act, r, Need::Any)?, None => self.window(&act.app.clone())?.0.el };
                if !self.p.scroll_to(&e, *f) {
                    let at = self.scroll_point(act, on)?;
                    let mut was = self.reread(act, None)?;
                    // Until nothing moves any more.
                    for _ in 0..20 {
                        self.mouse(act, at, Mouse::Scroll { dx: 0, dy: if *f < 0.5 { 300 } else { -300 } }, Mods::default())?;
                        self.p.quiet(&act.app, 400);
                        let now = self.reread(act, None)?;
                        if diff(&was, &now).is_empty() { break; }
                        was = now;
                    }
                }
            }
            Step::ScrollTo(on) => { let e = self.element(act, on, Need::Any)?; if !self.p.scroll_into_view(&e) { return Err("this element cannot scroll into view by itself: use scroll".into()); } }
            Step::Move(p) => { let w = self.window(&act.app.clone())?.0; self.p.place(&w, Some(*p), None); }
            Step::Size(p) => { let w = self.window(&act.app.clone())?.0; self.p.place(&w, None, Some(*p)); }
            Step::Focus => { let w = self.window(&act.app.clone())?.0; if !self.p.bring_to_front(w.key, false) { return Err("could not bring it to the front".into()); } }
            Step::Quit => { for w in self.p.windows(&act.app)? { if !w.popup && !self.p.close(&w) { return Err("could not close its window".into()); } } }
            _ => unreachable!("handled in run"),
        }
        Ok(())
    }

    /// As a person would: to the start, along, and on with shift held. True if that is then what the app says is selected.
    fn select_with_keys(&mut self, act: &mut Act, e: &P::El, whole: &str, start: usize, len: usize) -> Res<bool> {
        if start + len > 2000 { return Ok(false); }
        let area = self.entry(act, e).is_some_and(|x| x.role == "TextArea");
        // The click that put the caret here can come so soon after another one that it chooses a word: let that pass first.
        sleep(60);
        self.p.quiet(&act.app, 300);
        self.with_input(act, |x, w| {
            x.p.key(w, "home", Mods { ctrl: area, ..Mods::default() })?;
            for _ in 0..start { x.p.key(w, "right", Mods::default())?; }
            for _ in 0..len { x.p.key(w, "right", Mods { shift: true, ..Mods::default() })?; }
            Ok(())
        })?;
        let want = format!("(selected \"{}\")", clip(&whole.chars().skip(start).take(len).collect::<String>(), 60));
        for i in 0..6 {
            if i > 0 { sleep(80); }
            if self.reread(act, None)?.entries.iter().any(|x| x.text.contains(&want) && matches!(&x.target, Some(Target::El(t)) if t == e)) { return Ok(true); }
        }
        Ok(false)
    }

    /// The caret is still in another field than the one that was clicked: what is typed next would go there.
    fn confirm_moved(&mut self, act: &mut Act, to: &Target<P::El>) -> Res<()> {
        let held = |s: &Screen<P::El>| s.entries.iter().find(|e| e.focused && e.is_text()).and_then(|e| if let Some(Target::El(x)) = &e.target { Some((x.clone(), e.label.clone())) } else { None });
        let Some((was, name)) = self.apps.get(&act.app.pid).and_then(|m| m.screen.as_ref()).and_then(held) else { return Ok(()) };
        if matches!(to, Target::El(e) if *e == was) { return Ok(()); }
        let Some(there) = self.p.rect(&was) else { return Ok(()) };
        let at = match to { Target::Spot(p) => Some(*p), Target::El(e) => self.p.rect(e).map(|r| r.center()) };
        if at.is_some_and(|p| p.x >= there.x && p.x <= there.x + there.w && p.y >= there.y && p.y <= there.y + there.h) { return Ok(()); }
        let app = act.app.clone();
        if self.until(&app, 400, |s| s.reread(act, None).is_ok_and(|now| held(&now).is_none_or(|now| now.0 != was))) { return Ok(()); }
        act.miss = Miss::Undone;
        Err(format!("this did not take the caret, which is still in \"{}\"; nothing was typed", clip(&name, 40)))
    }

    /// Type where the caret is: in `at`, if a step said so, else in whatever has it. Typing ends when the box shows the text, not when
    /// the keys are sent, for they are on their way for a while. `leave`: the page is to take note of it.
    fn type_in(&mut self, act: &mut Act, s: &str, at: Option<P::El>, leave: bool) -> Res<()> {
        let w = self.enter(act)?;
        // A redraw can leave the native keyboard on the field that was edited just
        // before this step.  Windows' fast insertion path writes to the current
        // HWND, so explicitly restore the requested target after resolving the
        // element that took its place.  Without this, a later {type: ..., into: T}
        // can silently replace the previous field while reporting success.
        let mut at = at;
        if let Some(e) = at.as_mut() {
            if let Some(now) = self.now(act, e) { *e = now; }
            if !self.p.focus(&w, e) {
                self.press_mouse(act, &Target::El(e.clone()), false, 1, Mods::default())?;
                self.confirm_moved(act, &Target::El(e.clone()))?;
            }
        }
        if self.p.insert_text(&w, s) { if let Some(e) = at { self.filled = Some((e, leave)); } return Ok(()); }
        let caret = |screen: Screen<P::El>| screen.entries.into_iter().find(|e| e.focused && e.is_text()).and_then(|e| if let Some(Target::El(x)) = e.target { Some(x) } else { None });
        let Some(mut e) = (match at { Some(e) => Some(e), None => self.reread(act, None).ok().and_then(caret) }) else { return self.with_input(act, |x, w| x.p.type_text(w, s)) };
        let (was, first) = (self.p.text(&e), e.clone());
        let mut now = was.clone();
        for turn in 0..2 {
            self.with_input(act, |x, w| x.p.type_text(w, s))?;
            // A line end can send the text off, and the box is empty again or gone.
            if s.is_empty() { return Ok(()); }
            if s.contains('\n') && self.role(act, &e) != "TextArea" {
                // Not every app says that a box has several lines, though, and then all of it is to be there.
                self.becomes(act, &mut e, 600, |x, e| { now = x.p.text(e); now.is_empty() || took(&now, s, &was) });
                if now.is_empty() || now == was || !self.p.alive(&e) { return Ok(()); }
                if now.contains('\n') { self.filled = Some((e, leave)); }
                if !took(&now, s, &was) { act.notes.push(format!("the field now reads \"{}\"", clip(&now, 60))); }
                return Ok(());
            }
            self.filled = Some((e.clone(), leave));
            let begun = Instant::now();
            if self.becomes(act, &mut e, 1000, |x, e| { now = x.p.text(e); (now != was || begun.elapsed() > Duration::from_millis(100) && same(&now, s)) && (took(&now, s, &was) || same(&now, s) || hidden(&now)) }) { return Ok(()); }
            // Drawn anew under the first letter, and none of them reached what stands there now.
            if turn > 0 || now != was || e == first || !self.p.focus(&w, &e) { break; }
        }
        // A box may write things its own way, or send them off and be empty again.
        if now != was { act.notes.push(format!("the field now reads \"{}\"", clip(&now, 60))); return Ok(()); }
        // Nor does every editor say what is in it.
        if now.is_empty() || !self.p.alive(&e) { act.notes.push("the box this was typed into shows nothing of it: check".into()); return Ok(()); }
        Err(format!("the box does not show what was typed: it still reads \"{}\"", clip(&now, 60)))
    }

    fn scroll_point(&mut self, act: &mut Act, on: &Option<Ref>) -> Res<Point> {
        let t = match on { Some(r) => self.resolve(act, r, Need::Any)?, None => Target::El(self.window(&act.app.clone())?.0.el) };
        match &t { Target::Spot(p) => Ok(*p), Target::El(e) => self.p.rect(e).map(|r| r.center()).ok_or_else(|| "nothing to scroll there".into()) }
    }

    /// Walk a menu path, opening each level.
    fn menu(&mut self, act: &mut Act, path: &str) -> Res<()> {
        let parts: Vec<&str> = path.split('>').map(str::trim).filter(|p| !p.is_empty()).collect();
        let w = self.enter(act)?;
        if self.p.menu(&w, &parts) { return Ok(()); }
        let mut recovered = false;
        for (i, part) in parts.iter().enumerate() {
            let end = Instant::now() + Duration::from_millis(if i == 0 { 600 } else { 1500 });
            let q = part.to_lowercase();
            let clean = |s: &str| s.to_lowercase().trim_end_matches(['…', '.']).to_string();
            let hit = loop {
                // The whole name, or a beginning that only one of them has.
                let screen = self.reread(act, None)?;
                let items: Vec<_> = screen.entries.iter().filter(|e| matches!(e.role, "MenuItem" | "MenuButton")).collect();
                let begin: Vec<_> = items.iter().filter(|e| e.label.to_lowercase().starts_with(&q)).collect();
                if let Some(e) = items.iter().find(|e| clean(&e.label) == clean(&q)).or(if begin.len() == 1 { Some(begin[0]) } else { None }) { break (*e).clone(); }
                if Instant::now() > end || stopped() || begin.len() > 1 {
                    // Leave no half-open menu behind.
                    for _ in 0..i { let _ = self.with_input(act, |s, w| s.p.key(w, "escape", Mods::default())); }
                    if begin.len() > 1 { return Err(format!("\"{part}\" fits several menu items: {}", begin.iter().map(|e| e.label.as_str()).collect::<Vec<_>>().join(", "))); }
                    return Err(format!("no menu item \"{part}\"; have: {}", items.iter().map(|e| e.label.as_str()).filter(|l| !l.is_empty()).take(30).collect::<Vec<_>>().join(", ")));
                }
                recovered |= self.open_again(act, &screen);
                sleep(40);
            };
            self.hung = None;
            let Some(Target::El(e)) = hit.target.clone() else { return Err("that menu item cannot be pressed".into()) };
            let opener = if !recovered && i + 1 < parts.len() { self.opener(act, &e, &hit) } else { None };
            if !self.p.press(&e)? { self.press_mouse(act, &Target::El(e), false, 1, Mods::default())?; }
            self.hung = opener.and_then(|o| self.opened_menu(act, o));
            act.stale = true;
            self.p.quiet(&act.app, 200);
        }
        Ok(())
    }

    /// Wait up to `ms` for something. Time in which the app was so busy that it did not answer is no time it had for it.
    fn until(&mut self, app: &AppInfo, ms: u64, mut f: impl FnMut(&mut Self) -> bool) -> bool {
        let (mut end, last) = (Instant::now() + Duration::from_millis(ms), Instant::now() + Duration::from_millis(ms + 4000));
        loop {
            let asked = Instant::now();
            if f(self) { return true; }
            if asked.elapsed() > Duration::from_millis(400) { end += asked.elapsed(); }
            if stopped() || Instant::now() >= last { return false; }
            if Instant::now() >= end { if !self.p.busy(app) { return false; } end = Instant::now() + Duration::from_millis(ms.min(300)); }
            sleep(12);
        }
    }

    fn set(&mut self, act: &mut Act, e: &P::El, v: &Value) -> Res<()> {
        // If the page draws itself anew just then, what took the place of this is meant.
        act.miss = Miss::Undone;
        let mut e = self.now(act, e).ok_or("it is gone from the screen")?;
        let role = self.role(act, &e);
        let s = v.as_str().map(String::from).unwrap_or_else(|| v.to_string());
        let toggle = matches!(role, "CheckBox" | "RadioButton" | "Switch" | "MenuItem");
        if role.is_empty() && self.p.opens_to_write(&e) {
            // Twice, but not as a double click, which could open what the row stands for.
            for _ in 0..2 { self.press_mouse(act, &Target::El(e.clone()), false, 1, Mods::default())?; sleep(450); }
            self.with_input(act, |x, w| {
                x.p.key(w, "a", Mods { ctrl: true, ..Mods::default() })?;
                if s.is_empty() { x.p.key(w, "delete", Mods::default())? } else { x.p.type_text(w, &s)? }
                // This takes it like Return would. If there was no box after all it only goes one row down.
                x.p.key(w, "down", Mods::default())
            })?;
            if self.becomes(act, &mut e, 1500, |x, e| x.p.text(e) == s) { return Ok(()); }
            self.with_input(act, |x, w| x.p.key(w, "escape", Mods::default()))?;
            return Err(format!("this cell did not take it, perhaps it cannot be changed: it reads \"{}\"", clip(&self.p.text(&e), 60)));
        }
        if let (Some(open), false) = (v.as_bool().or_else(|| on_or_off(&s).filter(|_| !is_text(role) && role != "PopUpButton")), toggle) {
            let is = |x: &mut Self, act: &mut Act, e: &P::El| x.reread(act, None).ok().and_then(|_| x.entry(act, e)).and_then(|n| n.open());
            if let Some(now) = is(self, act, &e) {
                if now == open { return Ok(()); }
                // Twice only if the app put another in its place meanwhile: the first press went to the old one.
                for _ in 0..2 {
                    let was = e.clone();
                    if !(self.p.expand(&e, open) || self.p.press(&e)?) { break; }
                    let app = act.app.clone();
                    if self.until(&app, 2000, |x| x.now(act, &e).is_some_and(|n| { e = n; is(x, act, &e) == Some(open) })) { return Ok(()); }
                    if e == was { break; }
                }
                return Err(format!("it did not {}", if open { "open" } else { "close" }));
            }
        }
        if let (true, Some(now)) = (toggle, self.p.checked(&e)) {
            let Some(on) = on_or_off(&s) else { act.miss = Miss::Final; return Err(format!("this is on or off: give true or false, not \"{}\"", clip(&s, 40))) };
            if now == on { return Ok(()); }
            if !self.p.press(&e)? { self.press_mouse(act, &Target::El(e.clone()), false, 1, Mods::default())?; }
            return if self.becomes(act, &mut e, 2000, |x, e| x.p.checked(e) == Some(on)) { Ok(()) } else { Err(format!("pressed, but it is still {}", if on { "off" } else { "on" })) };
        }
        match role {
            "PopUpButton" | "MenuButton" => return self.choose(act, &mut e, s.trim()),
            "DateField" => return self.set_date(act, &mut e, &s),
            "Slider" | "Stepper" => return self.set_number(act, &mut e, &s, role == "Slider"),
            "Row" | "Cell" => {
                let w = self.enter(act)?;
                if let Some(done) = self.p.rename(&w, &e, &s) { act.notes.push(format!("the file is now \"{}\"", done?)); return Ok(()); }
                // What it shows counts, not what it answers: it may be drawn anew before it has.
                let told = self.p.set_text(&e, &s);
                if self.becomes(act, &mut e, if told { 1000 } else { 300 }, |x, e| x.p.text(e) == s) { return Ok(()); }
                // Selecting everything here would select the whole list, and the text would go to its search.
                return Err("this item does not take a value: double_click it, or select it and press f2, then type".into());
            }
            _ if is_text(role) => {}
            // Clicking anything else would press it.
            _ => return if { let told = self.p.set_text(&e, &s); self.becomes(act, &mut e, if told { 1000 } else { 300 }, |x, e| x.p.text(e) == s) } { Ok(()) } else {
                let there = self.apps.get(&act.app.pid).and_then(|m| m.screen.as_ref()).map(|x| nearby("", &x.entries, Need::Value)).unwrap_or_default();
                if !role.is_empty() { act.miss = Miss::Final; }
                Err(format!("{} cannot be given a value: click it, or name the field you mean. {there}", if role.is_empty() { "this" } else { role }))
            },
        }
        let old = self.p.text(&e);
        self.write(act, &mut e, &s)?;
        self.wrote = Some((e.clone(), v.clone(), old));
        self.writing = Some(e.clone());
        self.filled = Some((e, true));
        Ok(())
    }

    /// Put this text, and only this, into a box.
    fn write(&mut self, act: &mut Act, e: &mut P::El, s: &str) -> Res<()> {
        if self.p.set_text(e, s) && self.becomes(act, e, 300, |x, e| x.p.text(e) == s) {
            // The next key belongs in this field.
            let (w, begun, mut lost) = (self.enter(act)?, Instant::now(), false);
            loop {
                if out_of_time(act, begun) { return Err("the app keeps drawing this box anew, and what was written into it was lost".into()); }
                // The page may have taken note of it at once, and drawn the box anew. Or it knew nothing of it yet when it did, and the new
                // one says what the old one said before.
                let Some(now) = self.now(act, e) else { return Ok(()) };
                lost |= now != *e;
                *e = now;
                if lost && self.p.text(e) != s && !(self.p.set_text(e, s) && self.p.text(e) == s) { sleep(20); continue; }
                let focused = self.p.focus(&w, e);
                if self.p.alive(e) { return if focused { Ok(()) } else { self.press_mouse(act, &Target::El(e.clone()), false, 1, Mods::default()) }; }
            }
        }
        // The app ignores set values: select everything and type over it. Once more if the box was made anew under the keys.
        let (mut said, app) = (String::new(), act.app.clone());
        for _ in 0..2 {
            let old = self.p.text(e);
            let had = e.clone();
            self.click(act, &Target::El(e.clone()), false, 1, Mods::default())?;
            self.confirm_moved(act, &Target::El(e.clone()))?;
            self.with_input(act, |x, w| { x.p.key(w, "a", Mods { ctrl: true, ..Mods::default() })?; if s.is_empty() { x.p.key(w, "delete", Mods::default()) } else { x.p.type_text(w, s) } })?;
            let mut now = String::new();
            let (begun, mut looked) = (Instant::now(), Instant::now());
            if self.becomes(act, e, 1500, |x, e| {
                now = x.p.text(e);
                // Some apps (GTK 4) say late what is in a field, and only to somebody who reads the window again.
                if !same(&now, s) && looked.elapsed() > Duration::from_millis(250) {
                    looked = Instant::now();
                    if x.read(&app, None, false).is_ok() { if let Some(v) = x.value_of(&app, e) { now = v; } }
                }
                // Its own way of writing it is good enough once it has had a moment to finish.
                same(&now, s) || begun.elapsed() > Duration::from_millis(400) && took(&now, s, &old)
            }) {
                if !same(&now, s) { act.notes.push(format!("the field now reads \"{}\"", clip(&now, 60))); }
                return Ok(());
            }
            if hidden(&now) && now.chars().count() == s.chars().count() { return Ok(()); }
            // An empty field can show its hint as if it were its text.
            if s.is_empty() && now != old { act.notes.push(format!("the field now reads \"{}\"", clip(&now, 60))); return Ok(()); }
            said = now;
            if *e == had { break; }
        }
        Err(format!("the field did not take it: it reads \"{}\"", clip(&said, 60)))
    }

    fn choose(&mut self, act: &mut Act, e: &mut P::El, s: &str) -> Res<()> {
        let w = self.enter(act)?;
        let old = self.p.text(e);
        // What is chosen already is not pressed again: a list may take it back. If it is open, it is closed.
        if self.role(act, e) == "PopUpButton" && old.trim().to_lowercase() == s.to_lowercase() {
            if self.reread(act, None).is_ok() && self.entry(act, e).and_then(|x| x.open()) == Some(true) { self.p.expand(e, false); }
            return Ok(());
        }
        // Picked is not taken: a list can mark the option and leave the control, and the page behind it, as they were.
        let want = s.to_lowercase();
        let exact = self.p.offers(e).iter().any(|n| n.trim().to_lowercase() == want);
        if let Err(why) = self.p.choose(&w, e, s) {
            // The page may have been drawing it anew. Only what took its place gets a second try.
            self.p.quiet(&act.app, 300);
            let n = self.now(act, e).filter(|n| n != e).ok_or(why)?;
            *e = n;
            self.p.choose(&w, e, s)?;
        }
        let mut now = old.clone();
        let shows = |t: &str| { let t = t.trim().to_lowercase(); t == want || !exact && t.contains(&want) };
        if old.is_empty() || self.becomes(act, e, 1500, |x, e| { now = x.p.text(e); now.is_empty() || shows(&now) }) { return Ok(()); }
        Err(format!("it did not take \"{}\": it reads \"{}\"", clip(s, 40), clip(&now, 60)))
    }

    fn set_number(&mut self, act: &mut Act, e: &mut P::El, s: &str, slider: bool) -> Res<()> {
        act.miss = Miss::Final;
        let want: f64 = s.trim_matches([' ', '%']).parse().ok().filter(|n: &f64| n.is_finite()).ok_or("needs a number")?;
        act.miss = Miss::Undone;
        let known = self.p.number(e);
        if let Some((_, lo, hi)) = known { if want < lo || want > hi { act.miss = Miss::Final; return Err(format!("range is {lo}..{hi}")); } }
        // A slider goes in steps too small to matter; a number is that number.
        let near = known.filter(|_| slider).map_or(1e-6, |(_, lo, hi)| ((hi - lo) * 0.004).max(1e-6));
        let there = |x: &mut Self, e: &P::El| x.p.number(e).is_some_and(|n| (n.0 - want).abs() <= near);
        let told = known.is_some() && self.p.set_number(e, want);
        // A page may show what it was told only once it has thought about it.
        if told && (self.becomes(act, e, 400, there) || slider && self.p.number(e).map(|n| n.0) == known.map(|n| n.0) && self.becomes(act, e, 800, there)) { return Ok(()); }
        if !slider {
            let (old, s) = (self.p.text(e), s.trim().trim_end_matches('%'));
            self.write(act, e, s)?;
            self.wrote = Some((e.clone(), Value::from(s), old));
            self.filled = Some((e.clone(), true));
            return Ok(());
        }
        let (_, lo, hi) = known.ok_or("it does not report a value")?;
        // Click the track where the value sits, then correct for the knob's own width.
        let mut aim = want;
        for _ in 0..4 {
            self.point(act, &Target::El(e.clone()))?; // out of view it has no place to click
            let r = self.p.rect(e).ok_or("it has no place on screen")?;
            let t = ((aim - lo) / (hi - lo)).clamp(0.0, 1.0);
            let at = if r.h > r.w { Point { x: r.x + r.w / 2.0, y: r.y + r.h * (1.0 - t) } } else { Point { x: r.x + r.w * t, y: r.y + r.h / 2.0 } };
            let was = self.p.number(e).map_or(lo, |n| n.0);
            self.mouse(act, at, Mouse::Click { right: false, count: 1 }, Mods::default())?;
            self.becomes(act, e, 150, |x, e| x.p.number(e).is_some_and(|n| n.0 != was));
            let now = self.p.number(e).map_or(lo, |n| n.0);
            if (now - want).abs() <= near * 2.0 { return Ok(()); }
            aim += want - now;
        }
        if told && self.p.set_number(e, want) && self.becomes(act, e, 1200, there) { return Ok(()); }
        let now = self.p.number(e).map_or(lo, |n| n.0);
        if (now - want).abs() > (hi - lo) * 0.05 { return Err(format!("it did not go there: it is at {now}")); }
        act.notes.push(format!("closest reachable value is {now}"));
        Ok(())
    }

    /// Each part of a date takes its own keys.
    fn set_date(&mut self, act: &mut Act, e: &mut P::El, s: &str) -> Res<()> {
        act.miss = Miss::Final;
        let when = dates::parse(s).ok_or_else(|| format!("cannot read \"{}\" as a date or time: write 2027-03-14, 14:30 or 2027-03-14 14:30", clip(s, 40)))?;
        act.miss = Miss::Undone;
        let wanted = |parts: &[Part<P::El>]| -> Vec<(usize, dates::Kind, String, u32)> {
            let kinds = dates::kinds(parts);
            let twelve = kinds.contains(&Some(dates::Kind::Half));
            kinds.iter().enumerate().filter_map(|(i, k)| { let k = (*k)?; let (keys, n) = when.part(k, twelve)?; Some((i, k, keys, n)) }).collect()
        };
        let all = wanted(&self.p.date(e));
        if all.is_empty() { return Err(if self.p.date(e).is_empty() { "this date box does not show its parts: click it and type" } else { "this box has no such part: it takes a date like 2027-03-14 or a time like 14:30, whichever it shows" }.into()); }
        let w = self.enter(act)?;
        if let Some(took) = self.p.put_date(&w, e, &when) {
            if took && self.becomes(act, e, 1000, |x, e| { let parts = x.p.date(e); !parts.is_empty() && wanted(&parts).into_iter().all(|(i, k, _, n)| dates::reads(k, &parts[i].text) == Some(n)) }) { self.filled = Some((e.clone(), true)); return Ok(()); }
            return Err(format!("the field did not take it: it reads \"{}\"", dates::said(&self.p.date(e))));
        }
        let missing = |parts: &[Part<P::El>]| wanted(parts).into_iter().find(|(i, k, _, n)| dates::reads(*k, &parts[*i].text) != Some(*n));
        // A day that the old month does not have is not taken, but is when the month has changed: so go round twice.
        for round in 0..2 {
            for (_, kind, keys, n) in &all {
                let Some(now) = self.now(act, e) else { break };
                *e = now;
                let parts = self.p.date(e);
                let Some(part) = dates::kinds(&parts).iter().position(|k| *k == Some(*kind)).map(|i| parts[i].clone()) else { continue };
                if dates::reads(*kind, &part.text) == Some(*n) { continue; }
                let w = self.enter(act)?;
                if !self.p.focus(&w, &part.el) { self.press_mouse(act, &Target::El(part.el), false, 1, Mods::default())?; }
                // What of an earlier try is in it would stay in front of this.
                if round > 0 || act.again { self.with_input(act, |x, w| x.p.key(w, "backspace", Mods::default()))?; }
                self.with_input(act, |x, w| x.p.type_text(w, keys))?;
                self.becomes(act, e, 400, |x, e| { let parts = x.p.date(e); dates::kinds(&parts).iter().position(|k| k == &Some(*kind)).is_some_and(|i| dates::reads(*kind, &parts[i].text) == Some(*n)) });
            }
            if self.becomes(act, e, 400, |x, e| { let parts = x.p.date(e); !parts.is_empty() && missing(&parts).is_none() }) { self.filled = Some((e.clone(), true)); return Ok(()); }
        }
        Err(format!("the field did not take it: it reads \"{}\"", dates::said(&self.p.date(e))))
    }

    // ---- waiting and checking

    fn wait_for(&mut self, act: &mut Act, wanted: &str, gone: bool, timeout: f64) -> Res<()> {
        let q = wanted.to_lowercase();
        let end = act.end.min(Instant::now() + Duration::from_secs_f64(timeout));
        // An id is that element, not text that happens to read "e1".
        let known = self.apps.get(&act.app.pid).and_then(|m| m.ids.known.get(wanted)).cloned();
        let begun = Instant::now();
        let (mut searched, mut asking) = (false, None);
        loop {
            // While waiting for something to go, the window itself may be what goes. An app that does not answer, or not in
            // time, shows nothing, which does not mean that it is gone.
            let (there, sure) = match self.read(&act.app.clone(), None, false) {
                Ok(s) => {
                    let there = s.entries.iter().any(|e| if known.is_some() { e.id == wanted } else { e.says(&q) });
                    // A table goes on out of view. That it is gone from all of it is looked up each time, that it is there once.
                    let look = !there && known.is_none() && s.entries.iter().any(|e| e.text.starts_with("# rows ")) && (gone || !searched && begun.elapsed() > Duration::from_millis(500));
                    if look { searched = true; let far = self.read(&act.app.clone(), Some(wanted), false)?; (far.entries.iter().any(|e| e.says(&q)), !far.partial) } else { (there, !s.partial) }
                }
                Err(e) if gone => (false, self.closed(&act.app, &e)),
                Err(e) => return Err(e),
            };
            // A row can be scrolled out of view and still be there.
            let there = there || gone && matches!(&known, Some(Entry { role: "Row", target: Some(Target::El(e)), .. }) if self.p.alive(e));
            if there != gone && (sure || !gone) { return Ok(()); }
            if stopped() { return Err("stopped".into()); }
            // Nothing goes on while the app asks something.
            if !gone && self.asks(act) {
                if asking.get_or_insert_with(Instant::now).elapsed() > Duration::from_millis(1200) { return Err(format!("\"{wanted}\" did not appear, because the app asks something first: answer that")); }
            } else { asking = None; }
            if Instant::now() >= end { return Err(format!("\"{wanted}\" {} on screen after {timeout} s", if gone { "is still" } else { "did not appear" })); }
            sleep(60);
        }
    }

    /// A dialog has come up since the last step that did something, with nothing in it but words and a few buttons.
    fn asks(&mut self, act: &Act) -> bool {
        let Ok(all) = self.p.windows(&act.app) else { return false };
        if !all.iter().any(|w| w.modal && !act.modals.contains(&w.key)) { return false; }
        let Some(s) = self.apps.get(&act.app.pid).and_then(|m| m.screen.as_ref()) else { return false };
        let of = |r: &str| s.entries.iter().filter(|e| !e.is_note() && e.role == r).count();
        (1..=6).contains(&of("Button")) && s.entries.iter().all(|e| e.is_note() || matches!(e.role, "Button" | "Text" | "Heading" | "Image" | "Group" | "Link" | "CheckBox"))
    }

    /// Has the app ended, or closed its last window? Not known if the system does not say.
    fn closed(&mut self, app: &AppInfo, _why: &str) -> bool {
        match self.p.apps() { Ok(all) if !all.iter().any(|a| a.pid == app.pid) => true, Ok(_) => self.p.windows(app).is_ok_and(|w| w.is_empty()), Err(_) => false }
    }

    /// A check: true now or within `timeout`, else the act stops here and says what was there instead.
    fn expect(&mut self, act: &mut Act, r: &Ref, value: Option<&Value>, gone: bool, timeout: f64) -> Res<()> {
        let Ref::Name(name) = r else { return Err("expect takes an id, a label or text".into()) };
        let Some(value) = value else { return self.wait_for(act, name, gone, timeout) };
        let want = value.as_str().map(String::from).unwrap_or_else(|| value.to_string());
        let end = act.end.min(Instant::now() + Duration::from_secs_f64(timeout));
        let mut was = None;
        loop {
            let screen = self.read(&act.app.clone(), None, false)?;
            let entry = match screen.entries.iter().find(|e| &e.id == name) {
                Some(e) => Some(e),
                None => match find(name, &screen.entries, Need::Any, true) {
                    Match::One(e) => Some(e), Match::None => None,
                    Match::Many(all) => { if Instant::now() < end && !stopped() { sleep(50); continue; } return Err(format!("\"{name}\" fits {} things, use the id of the one you mean: {}", all.len(), choices(&all, &screen.entries))); }
                },
            };
            if let Some((Some(Target::El(e)), label, shown, holds)) = entry.map(|e| (e.target.clone(), e.label.clone(), e.value.clone(), e.is_text())) {
                // An empty field is empty, whatever it is called.
                let now = match (value, self.p.checked(&e)) { (Value::Bool(_), Some(c)) => c.to_string(), _ => { let t = if shown.is_empty() { self.p.text(&e) } else { shown }; if t.is_empty() && !holds { label } else { t } } };
                let same = now.to_lowercase() == want.to_lowercase() || matches!((now.parse::<f64>(), want.parse::<f64>()), (Ok(a), Ok(b)) if (a - b).abs() < 1e-6);
                if same { return Ok(()); }
                was = Some(now);
            }
            if stopped() { return Err("stopped".into()); }
            if Instant::now() >= end { return Err(match was { Some(w) if w.is_empty() => format!("expected {name} to be \"{want}\" but it is empty"), Some(w) => format!("expected {name} to be \"{want}\" but it is \"{}\"", clip(&w, 120)), None => format!("expected {name} to be \"{want}\" but it is not on screen") }); }
            sleep(50);
        }
    }

    // ---- act

    fn act(&mut self, a: &Value) -> Res<Reply> {
        let steps = Step::parse_all(&a["steps"])?;
        let app = self.launch(arg(a, "app").unwrap_or(""), None)?;
        // One agent at a time, or the second would take the first one's app for the user's and go back to that.
        let _turn = if flag(a, "foreground") { Some(self.p.turn("front", 20000).ok_or("another agent is using the foreground; try again, or work in the background")?) } else { None };
        // If the first read fails, the user's window must still be in front.
        let first = app.pid;
        let before = match self.apps.get(&first).and_then(|m| m.screen.clone()) { Some(s) => s, None => self.read(&app, None, false)? };
        let before_front = if flag(a, "foreground") {
            let front = self.p.front();
            let w = self.window(&app)?.0;
            if !self.p.bring_to_front(w.key, false) { return Err(format!("could not bring {} to the front", app.name)); }
            Some((front, w.key))
        } else { None };
        let there = app.clone();
        let mut act = self.begin(app);
        let result = self.run_all(&mut act, &steps, first, &before, a);
        self.exit(&mut act);
        // A {focus} step also grants real input, even without a window to restore.
        let result = match before_front {
            Some((Some(front), ours)) => self.restore_front(front, ours, &there, result),
            _ => result,
        };
        self.p.release_front();
        result
    }

    fn restore_front(&mut self, front: u64, ours: u64, there: &AppInfo, result: Res<Reply>) -> Res<Reply> {
        // The user may have moved on to something else meanwhile: then it is theirs. What the steps set off can still
        // pull the app forward again just after, so look once more.
        // A dialog that is just closing has the front, or nobody has it for a moment, and then the window behind it does.
        let still_ours = |s: &mut Self| match s.p.front() { None => true, Some(now) => now == ours || now != front && s.p.belongs(now, there) };
        let was_theirs = front == ours || self.p.belongs(front, there);
        let mut back = true;
        for _ in 0..3 {
            if was_theirs || !still_ours(self) { break; }
            back = self.p.bring_to_front(front, true);
            sleep(60);
        }
        if back && (was_theirs || self.p.front() == Some(front) || !still_ours(self)) { return result; }
        let note = "\nnote: the app is still in front: the system did not let it go back";
        match result { Ok(mut r) => { r.text += note; Ok(r) } Err(e) => Err(e + note) }
    }

    fn run_all(&mut self, act: &mut Act, steps: &[Step], first: u32, before: &Screen<P::El>, a: &Value) -> Res<Reply> {
        let trace = std::env::var_os("CU_TRACE").is_some();
        let (mut done, mut out, mut failed) = (vec![], String::new(), false);
        // The last step that wrote something: what cannot be confirmed later is that one's.
        let mut wrote = None;
        let not_run = |left: usize| if left > 0 { format!("{left} later step{} not run\n", if left == 1 { "" } else { "s" }) } else { String::new() };
        for (i, step) in steps.iter().enumerate() {
            let t = Instant::now();
            let r = self.carry_out(act, step);
            let said = self.describe(act, step);
            if trace { eprintln!("{:.0} ms  {said}", t.elapsed().as_secs_f64() * 1000.0); }
            if let Some(why) = act.lost.take() {
                let ran = i + usize::from(r.is_ok());
                if r.is_ok() { done.push(said.clone()); }
                let at = wrote.unwrap_or(i);
                let what = if at < done.len() { done.remove(at) } else { said };
                out = format!("step {} ({what}) failed: {why}\n{}", at + 1, not_run(steps.len() - ran));
                failed = true;
                break;
            }
            if let Err(e) = r {
                out = format!("step {} ({said}) failed: {e}\n{}", i + 1, not_run(steps.len() - i - 1));
                failed = true;
                break;
            }
            if matches!(step, Step::Set(..) | Step::Type(..) | Step::Replace { .. }) { wrote = Some(i); }
            done.push(said);
        }
        if a.get("return_state").and_then(|v| v.as_bool()) == Some(false) {
            // What was written counts only once the box is left.
            if self.wrote.is_some() || self.filled.as_ref().is_some_and(|f| f.1) { let _ = self.settle(act, None); }
            if let Some(why) = act.lost.take() { out += &format!("step {} failed: {why}\n", wrote.unwrap_or(0) + 1); failed = true; }
            let notes: String = act.notes.iter().map(|n| format!("note: {n}\n")).collect();
            return if failed { Err(out + &notes) } else { Ok(if notes.is_empty() { "ok".to_string() } else { format!("ok\n{notes}") }.into()) };
        }
        let mut wants_picture = flag(a, "screenshot");
        let same_app = act.app.pid == first;
        // It has its own to say about a box that is left only now.
        let after = self.settle(act, if same_app { Some(before) } else { None });
        // What could not be confirmed only now is not among what was done.
        if let Some(why) = act.lost.take() {
            let at = wrote.unwrap_or(0);
            let what = if at < done.len() { format!(" ({})", done.remove(at)) } else { String::new() };
            out += &format!("step {}{what} failed: {why}\n", at + 1);
            failed = true;
        }
        match done.len() { 0 => {} n if n > 6 => out += &format!("did: {n} steps ({}; {}; ... {})\n", done[0], done[1], done[n - 1]), _ => out += &format!("did: {}\n", done.join("; ")) }
        for n in &act.notes { out += &format!("note: {n}\n"); }
        match after {
            Err(_) => out += &format!("{} has closed", act.app.name),
            Ok(after) => {
                let change = if same_app { diff(before, &after) } else { format!("(now in {})\n{}", act.app.name, after.entries.iter().take(120).map(|e| e.line()).collect::<Vec<_>>().join("\n")) };
                // Changes that carry no content ("the field area moved") do not answer what the agent wants to know.
                let says = change.lines().any(|l| !l.starts_with("~ ") || [" = \"", "Text", " on", " off", "*", "expanded", "disabled"].iter().any(|w| l.contains(w)));
                out += &change;
                if change.is_empty() && act.look.clone().is_some_and(|was| self.look(&act.app.clone()).is_some_and(|now| different(&was, &now))) {
                    out += "(the UI tree did not change but the picture did: see it below)";
                    wants_picture = true;
                } else if !says {
                    // The steps may well have worked and ended where they began (the same sum again), so show what is there.
                    let there: Vec<String> = after.entries.iter().filter(|e| e.role == "Text" || e.focused).take(8).map(|e| e.line()).collect();
                    out += &format!("{}{}", if change.is_empty() { "(looks the same as before" } else { "\n(nothing else changed" }, if there.is_empty() { ")".into() } else { format!("; now on screen:)\n{}", there.join("\n")) });
                }
            }
        }
        let mut jpeg = None;
        if wants_picture { match self.picture(Some(&act.app.clone()), 1024.0) { Ok((j, ..)) => jpeg = Some(j), Err(e) => out += &format!("\n(no picture: {e})") } }
        if failed { Err(out) } else { Ok(Reply { text: out, jpeg }) }
    }

    /// Wait until the app has finished reacting, then read it once. If nothing changed at first, give a slow app a
    /// little longer before saying so.
    fn settle(&mut self, act: &mut Act, before: Option<&Screen<P::El>>) -> Res<Screen<P::El>> {
        self.p.quiet(&act.app, 400);
        let mut s = self.reread(act, None)?;
        self.written_still(act);
        // Leave the box that was written into last, unless something turned up for it, such as towns to choose from.
        let mut new = self.anything_new(act, &s);
        // While an app draws its page anew, half of it is there without its names, which looks like something new.
        if new && self.filled.as_ref().is_some_and(|f| f.1) { sleep(60); self.p.quiet(&act.app, 200); s = self.reread(act, None)?; new = self.anything_new(act, &s); }
        if self.filled.as_ref().is_some_and(|f| f.1) && !new && self.leave_written(act, true) {
            self.p.quiet(&act.app, 300);
            s = self.reread(act, None)?;
        }
        self.exit(act);
        let start = Instant::now();
        while s.busy && start.elapsed() < Duration::from_secs(4) && Instant::now() < act.end && !stopped() { sleep(120); s = self.reread(act, None)?; }
        while before.is_some_and(|b| diff(b, &s).is_empty()) && start.elapsed() < Duration::from_millis(400) { sleep(80); s = self.reread(act, None)?; }
        Ok(s)
    }

    /// Is there something to press that was not there before? What an app has only drawn anew is the same as it was.
    fn anything_new(&self, act: &Act, s: &Screen<P::El>) -> bool {
        s.entries.iter().any(|e| e.is_control() && !self.was_there(act, &e.id))
    }

    /// Was this there before the act wrote into a box, or when it began? Known by its kind and name if the app has drawn it anew: a look at
    /// the screen right then finds half of it, and what is drawn after that gets new ids.
    fn was_there(&self, act: &Act, id: &str) -> bool {
        if act.start.contains(id) || act.begun.contains(id) { return true; }
        let Some(known) = self.apps.get(&act.app.pid).map(|m| &m.ids.known) else { return false };
        let Some(e) = known.get(id) else { return false };
        act.start.iter().chain(&act.begun).filter_map(|id| known.get(id)).any(|b| b.role == e.role && b.label == e.label)
    }

    fn describe(&self, act: &Act, step: &Step) -> String {
        let name = |r: &Ref| match r {
            Ref::At(p) => format!("[{},{}]", p.x as i64, p.y as i64),
            Ref::Name(n) => match self.apps.get(&act.app.pid).and_then(|m| m.ids.known.get(n)) { Some(e) => format!("{n} {}{}", e.role, if e.label.is_empty() { String::new() } else { format!(" \"{}\"", clip(&e.label, 40)) }), None => format!("\"{}\"", clip(n, 40)) },
        };
        match step {
            Step::Click { on, right, count, times, .. } => format!("{}{}{}", if *right { "right-click " } else if *count > 1 { "double-click " } else { "click " }, name(on), if *times > 1 { format!(" x{times}") } else { String::new() }),
            Step::Hover(r) => format!("hover {}", name(r)),
            Step::Drag { from, to, .. } => format!("drag {} to {}", name(from), name(to)),
            // Not what was typed: it can be a password, and this line ends up in logs. What a field reads now is in the change.
            Step::Set(r, _) => format!("set {}", name(r)),
            Step::Type(s, into) => { let n = s.chars().count(); format!("type {n} character{}{}", if n == 1 { "" } else { "s" }, into.as_ref().map(|r| format!(" into {}", name(r))).unwrap_or_default()) }
            Step::Key(k, n) => format!("key {}{}", k.iter().map(|(k, m)| format!("{}{}{}{}{k}", if m.ctrl { "ctrl+" } else { "" }, if m.alt { "alt+" } else { "" }, if m.shift { "shift+" } else { "" }, if m.meta { "win+" } else { "" })).collect::<Vec<_>>().join(" "), if *n > 1 { format!(" x{n}") } else { String::new() }),
            Step::Replace { on, .. } => format!("replace in {}", name(on)),
            Step::Select(on, f) => format!("select {}{}", f.as_ref().map_or(String::new(), |f| format!("\"{}\" in ", clip(f, 40))), name(on)),
            Step::Menu(m) => format!("menu {m}"),
            Step::Scroll(..) | Step::ScrollEnd(..) => "scroll".into(),
            Step::ScrollTo(r) => format!("scroll to {}", name(r)),
            Step::WaitFor(t, gone, _) => format!("wait {} \"{t}\"", if *gone { "until gone" } else { "for" }),
            Step::Expect(r, v, gone, _) => format!("expect {}{}", name(r), if *gone { " gone".into() } else { v.as_ref().map(|v| format!(" = {v}")).unwrap_or_default() }),
            Step::Wait(_) => "wait".into(), Step::Window(w) => format!("window {w}"), Step::App(a) => format!("app {a}"),
            Step::Move(_) => "move".into(), Step::Size(_) => "size".into(), Step::Focus => "focus".into(), Step::Quit => "quit".into(),
        }
    }

    // ---- cu test flow.json

    fn test(&mut self, path: &str) -> Res<Reply> {
        let body = std::fs::read_to_string(path).map_err(|e| format!("cannot read {path}: {e}"))?;
        let root: Value = serde_json::from_str(&body).map_err(|e| format!("{path}: {e}"))?;
        let tests = root["tests"].as_array().filter(|t| !t.is_empty()).ok_or_else(|| format!("{path} must be JSON like {{\"app\":\"Name\",\"tests\":[{{\"name\":\"...\",\"steps\":[...]}}]}}"))?;
        // Read the whole file before touching any app, so a typo in the last test is not found after running the others.
        for list in tests.iter().map(|t| &t["steps"]).chain([&root["setup"], &root["teardown"]].into_iter().filter(|v| !v.is_null())) { Step::parse_all(list)?; }
        let (start, mut lines, mut failures) = (Instant::now(), vec![], 0);
        for (i, t) in tests.iter().enumerate() {
            let began = Instant::now();
            let app = arg(t, "app").or(arg(&root, "app")).unwrap_or("").to_string();
            let run = |s: &mut Self, steps: &Value| if steps.is_null() { Ok(()) } else { s.act(&serde_json::json!({"app": app, "steps": steps})).map(|_| ()) };
            let mut result = match arg(t, "open") { Some(f) => self.open(&serde_json::json!({"app": app, "file": f})).map(|_| ()), None => Ok(()) };
            if result.is_ok() { result = run(self, &root["setup"]); }
            if result.is_ok() { result = run(self, &t["steps"]); }
            let after = run(self, &root["teardown"]);
            if result.is_ok() { result = after.map_err(|e| format!("teardown: {e}")); }
            lines.push(format!("{} {} ({} ms)", if result.is_ok() { "ok  " } else { "FAIL" }, arg(t, "name").unwrap_or(&format!("test {}", i + 1)), began.elapsed().as_millis()));
            if let Err(e) = result {
                failures += 1;
                lines.extend(e.lines().take(12).map(|l| format!("       {l}")));
                if let Ok(Some(app)) = self.find_app(&app) {
                    if let Ok((jpeg, ..)) = self.picture(Some(&app), 1280.0) {
                        let out = std::env::temp_dir().join(format!("cu-test-{}.jpg", i + 1));
                        if std::fs::write(&out, jpeg).is_ok() { lines.push(format!("       picture: {}", out.display())); }
                    }
                }
            }
            if stopped() { break; }
        }
        lines.push(format!("{} of {} passed in {:.1} s", tests.len() - failures, tests.len(), start.elapsed().as_secs_f64()));
        if failures > 0 { Err(lines.join("\n")) } else { Ok(lines.join("\n").into()) }
    }
}

/// Ctrl+A followed by typing. If the editor was replaced at a line break, the next one can hold
/// just the lines typed up to that point. A final line break left from the old selection can also survive.
fn interrupted(now: &str, want: &str, old: &str, redrawn: bool) -> bool {
    if now == old || now == want || want.is_empty() || want.contains('\t') || !now.ends_with('\n') { return false; }
    redrawn && want.starts_with(now) || old.ends_with('\n') && now.strip_suffix('\n') == Some(want)
}

/// The field took the text, perhaps in its own way of writing it: 1000 as 1,000, a name completed. Not when what is over is a
/// piece of the text itself or of what was there before: then it was typed next to it, or twice.
fn took(now: &str, want: &str, old: &str) -> bool {
    let letters = |s: &str| s.to_lowercase().chars().filter(|c| c.is_alphanumeric()).collect::<String>();
    let (a, b, before) = (letters(now), letters(want), letters(old));
    if b.is_empty() { return if want.is_empty() { now.is_empty() } else { now.contains(want.trim()) }; }
    let digits = b.chars().all(|c| c.is_ascii_digit());
    if let Some(i) = a.find(&b).filter(|_| a.len() > b.len()) {
        let twice = |over: &str| !over.is_empty() && (over == b || over == before || !digits && over.chars().count() > 1 && (b.contains(over) || before.contains(over)));
        if twice(&a[..i]) || twice(&a[i + b.len()..]) { return false; }
    }
    let sorted = |s: &str| { let mut v: Vec<char> = s.chars().collect(); v.sort(); v };
    a.contains(&b) || digits && sorted(&a) == sorted(&b)
}
/// "Java" found only as a piece of "JavaScript" may be something else than was meant: say so.
fn piece<E>(name: &str, hit: &Entry<E>) -> Option<String> {
    let (l, q) = (hit.label.to_lowercase(), name.to_lowercase());
    (!has_words(&l, &q) && l.contains(&q)).then(|| format!("nothing is called \"{}\"; took \"{}\"", clip(name, 40), clip(&hit.label, 40)))
}
/// The same text; how a browser keeps two spaces in a row, and a line end after the last line, say nothing.
fn same(now: &str, want: &str) -> bool { let flat = |s: &str| s.replace('\u{a0}', " ").replace("\r\n", "\n"); flat(now).trim_end() == flat(want).trim_end() }
/// A password.
fn hidden(text: &str) -> bool { let mut signs = text.chars(); signs.next().is_some_and(|c| matches!(c, '•' | '●' | '*') && signs.all(|d| d == c)) }
fn on_or_off(s: &str) -> Option<bool> { match s.trim().to_lowercase().as_str() { "1" | "true" | "on" | "yes" | "checked" => Some(true), "0" | "false" | "off" | "no" | "unchecked" => Some(false), _ => None } }

/// What there is to use instead: names that share a word with the one that was given first, then what is on the page, then the rest.
fn nearby<E>(name: &str, entries: &[Entry<E>], need: Need) -> String {
    let words = |s: &str| s.to_lowercase().split(|c: char| !c.is_alphanumeric()).filter(|w| w.chars().count() > 2).map(String::from).collect::<HashSet<_>>();
    let wanted = words(name);
    let page = entries.iter().position(|e| e.role == "WebArea").unwrap_or(0);
    let mut all: Vec<(bool, bool, &Entry<E>)> = entries.iter().enumerate().filter(|(_, e)| e.is_control() && !e.label.is_empty() && e.fits(need)).map(|(i, e)| (words(&e.label).is_disjoint(&wanted), i < page, e)).collect();
    all.sort_by_key(|x| (x.0, x.1));
    if all.is_empty() { return if need == Need::Any { "Nothing here has a name: look at a screenshot".into() } else { "There is nothing here to write in".into() }; }
    format!("{}: {}", if need == Need::Any { "Controls here" } else { "What takes a value here" }, all.iter().take(40).map(|x| format!("{} {}", x.2.id, clip(&x.2.label, 30))).collect::<Vec<_>>().join(", "))
}

/// What several things of one name are next to, which is how a person tells them apart.
fn choices<E>(all: &[&Entry<E>], entries: &[Entry<E>]) -> String {
    let alike = all.iter().all(|e| e.label == all[0].label);
    let said = all.iter().take(8).map(|e| {
        let before = entries.iter().position(|x| x.id == e.id).filter(|_| alike).and_then(|i| entries[..i].iter().rev().find(|x| !x.is_note() && !x.label.is_empty() && x.label != e.label));
        e.line() + &before.map(|b| format!(" (after \"{}\")", clip(&b.label, 40))).unwrap_or_default()
    }).collect::<Vec<_>>().join("; ");
    said + &if all.len() > 8 { format!(" and {} more", all.len() - 8) } else { String::new() }
}

#[cfg(test)]
mod tests {
    #[test]
    fn only_a_recognisable_interrupted_replacement_can_be_completed() {
        use super::interrupted;
        assert!(interrupted("one\n", "one\ntwo", "old", true));
        assert!(interrupted("δ\n一\n", "δ\n一\n二", "", true));
        assert!(interrupted("new\n", "new", "old\n", false));
        for (now, want, old, redrawn) in [
            ("one\n", "one\ntwo", "old", false),
            ("one\n", "one\n", "old", true),
            ("one", "one\ntwo", "old", true),
            ("one\n", "one\ntwo", "one\n", true),
            ("one\n", "one\ntwo\tmore", "", true),
            ("", "one\ntwo", "old", true),
            ("new\n", "new", "old", true),
            ("new \n", "new", "old\n", true),
            ("different\n", "one\ntwo", "", true),
        ] { assert!(!interrupted(now, want, old, redrawn), "{now:?} {want:?}"); }
    }

    #[test]
    fn a_field_may_write_things_its_own_way_but_not_drop_them() {
        for (now, want) in [("1,000", "1000"), ("24/12/2026", "2026-12-24"), ("New York", "new yo"), ("", ""), ("(555) 123", "555123")] { assert!(super::took(now, want, ""), "{now} {want}"); }
        for (now, want) in [("", "Ada"), ("hel", "hello"), ("old", "new"), ("old", "")] { assert!(!super::took(now, want, ""), "{now} {want}"); }
        for (now, want, old) in [("oldnew", "new", "old"), ("adaada", "ada", ""), ("Grace Hopper Grace", "Grace Hopper", "Grace")] { assert!(!super::took(now, want, old), "{now} {want} {old}"); }
        assert!(super::same("two \u{a0}spaces\n", "two  spaces") && !super::same("two spaces", "two  spaces"));
    }
}

/// Average each block of pixels: text stays readable, unlike picking single pixels.
fn shrink(p: &Picture, scale: f64) -> (usize, usize, Vec<u8>) {
    if scale >= 1.0 { return (p.w, p.h, p.rgb.clone()); }
    let (w, h) = (((p.w as f64 * scale) as usize).max(1), ((p.h as f64 * scale) as usize).max(1));
    let mut out = Vec::with_capacity(w * h * 3);
    for y in 0..h {
        let (y0, y1) = (y * p.h / h, ((y + 1) * p.h / h).max(y * p.h / h + 1));
        for x in 0..w {
            let (x0, x1) = (x * p.w / w, ((x + 1) * p.w / w).max(x * p.w / w + 1));
            let mut sum = [0u32; 3];
            for yy in y0..y1 { for xx in x0..x1 { let i = (yy * p.w + xx) * 3; for c in 0..3 { sum[c] += p.rgb[i + c] as u32; } } }
            let n = ((y1 - y0) * (x1 - x0)) as u32;
            out.extend(sum.map(|s| (s / n) as u8));
        }
    }
    (w, h, out)
}

fn thumbnail(p: &Picture) -> Vec<u8> {
    if p.w < 160 || p.h < 120 { return p.rgb.clone(); }
    let (_, _, rgb) = shrink(&Picture { w: p.w, h: p.h, rgb: p.rgb.clone(), origin: p.origin }, 160.0 / p.w as f64);
    rgb
}
/// More than a blinking caret changed.
fn different(a: &[u8], b: &[u8]) -> bool { a.len() != b.len() || a.iter().zip(b).filter(|(a, b)| a.abs_diff(**b) > 12).count() > 24 }
