//! Linux: elements come from the accessibility bus (AT-SPI), which works the same on X11 and Wayland. Pictures, keys and
//! mouse go through X11 (or XWayland).
use crate::guard::Guard;
use crate::dbus::{Arg, Bus, Call, Fail, V};
use crate::platform::*;
use crate::tidy::{head, number, tidy};
use crate::x11::{XWindow, X};
use std::collections::HashMap;
use std::process::{Command, Stdio};
use std::rc::Rc;
use std::time::{Duration, Instant};

pub const ROOT: &str = "/org/a11y/atspi/accessible/root";
const ACCESSIBLE: &str = "org.a11y.atspi.Accessible";
const PROPERTIES: &str = "org.freedesktop.DBus.Properties";
const ACTION: &str = "org.a11y.atspi.Action";
const TEXT: &str = "org.a11y.atspi.Text";
const EDITABLE: &str = "org.a11y.atspi.EditableText";
const VALUE: &str = "org.a11y.atspi.Value";
const COMPONENT: &str = "org.a11y.atspi.Component";
const SELECTION: &str = "org.a11y.atspi.Selection";
const TABLE: &str = "org.a11y.atspi.Table";
const MS: u64 = 1500;
/// Marks the window of an app that is on the accessibility bus and does not answer there.
const MUTE: &str = "mute";
const ANSWER: u64 = 400; // an action that opens a dialog may not answer until the dialog closes

/// An element: which app, and which object in it. A row of a grid that has no object of its own is its first cell plus
/// the grid. A window without accessibility is `bus` "" with its X number as path.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct El { bus: Rc<str>, path: Rc<str>, grid: Option<Rc<str>> }
impl El {
    fn new(v: &V) -> El { El { bus: v.at(0).str().into(), path: v.at(1).str().into(), grid: None } }
    fn none(&self) -> bool { self.bus.is_empty() || &*self.path == "/org/a11y/atspi/null" }
    fn call(&self, interface: &'static str, member: &'static str, args: Vec<Arg>) -> Call { Call { to: self.bus.clone(), path: self.path.clone(), interface, member, args } }
    fn get(&self, interface: &'static str, property: &'static str) -> Call { self.call(PROPERTIES, "Get", vec![Arg::S(interface.into()), Arg::S(property.into())]) }
}

#[derive(Clone, Copy, Default)]
struct States(u64);
#[rustfmt::skip]
mod state { pub const ACTIVE: u8 = 1; pub const BUSY: u8 = 3; pub const CHECKED: u8 = 4; pub const EDITABLE: u8 = 7; pub const ENABLED: u8 = 8; pub const EXPANDABLE: u8 = 9; pub const EXPANDED: u8 = 10;
    pub const FOCUSED: u8 = 12; pub const MODAL: u8 = 16; pub const MULTI_LINE: u8 = 17; pub const PRESSED: u8 = 20; pub const SELECTABLE: u8 = 22; pub const SELECTED: u8 = 23; pub const SENSITIVE: u8 = 24; pub const SHOWING: u8 = 25; pub const VISIBLE: u8 = 30;
    pub const INDETERMINATE: u8 = 32; pub const CHECKABLE: u8 = 41; }
impl States {
    fn read(v: &V) -> States { States(v.at(0).int() as u64 | (v.at(1).int() as u64) << 32) }
    fn has(self, n: u8) -> bool { self.0 >> n & 1 == 1 }
}

struct App { bus: Rc<str>, name: String, pid: u32, toolkit: String, version: String }

/// What one element said about itself in the first round.
struct Raw { el: El, role: u32, name: String, states: States, faces: Vec<String>, children: Vec<El> }

pub struct Linux { bus: Bus, x: Option<X>, apps: HashMap<Rc<str>, Rc<App>>, focus: HashMap<u32, El>, turn: Option<std::fs::File>, watching: bool, guard: Guard,
    /// The guard may take our pointer away.
    given: bool,
    /// Ctrl+A was the last input. X lets only one app at a time keep text highlighted, so another agent's app may have
    /// cleared it by the time we type over it.
    /// The window where ctrl+a was the last thing done: its app may not say yet that everything is selected.
    all_selected: Option<u64>,
    /// Windows of the app that uses our pointer as its own at the moment.
    adopted: Vec<u32>,
    /// Firefox processes that have been asked for everything once (see `warm`).
    warm: Vec<Rc<str>>,
    work: Work }

fn env_address() -> Res<String> {
    if let Ok(a) = std::env::var("DBUS_SESSION_BUS_ADDRESS") { return Ok(a); }
    let p = format!("/run/user/{}/bus", unsafe { libc::getuid() });
    if std::path::Path::new(&p).exists() { Ok(format!("unix:path={p}")) } else { Err("no D-Bus session here: run inside the desktop session, or use --space for a private one".into()) }
}

/// A connection to the bus that apps show themselves on.
pub fn accessibility() -> Res<Bus> {
    let mut session = Bus::connect(&env_address()?)?;
    let call = |interface, member, args| Call { to: "org.a11y.Bus".into(), path: "/org/a11y/bus".into(), interface, member, args };
    let address = session.call(call("org.a11y.Bus", "GetAddress", vec![]), 5000).map_err(|e| format!("this desktop has no accessibility service (install at-spi2-core): {e:?}"))?;
    // Apps that build their tree only when asked look at this switch.
    let _ = session.call(call(PROPERTIES, "Set", vec![Arg::S("org.a11y.Status".into()), Arg::S("IsEnabled".into()), Arg::Var(Box::new(Arg::B(true)))]), 1000);
    Bus::connect(address.str())
}

impl Linux { fn take_back(&mut self) { 
    if !std::mem::take(&mut self.given) { return; }
    let (lent, Some(x)) = (self.guard.take_back(), self.x.as_mut()) else { return };
    match lent { Some(all) => for w in all { x.lend(w, None); }, None => x.forget() }
} }
impl Drop for Linux { fn drop(&mut self) { if self.turn.is_some() { self.leave(); } crate::x11::helper_stays(); } }

impl Linux {
    pub fn new() -> Res<Self> {
        crate::x11::outlive();
        let mut bus = accessibility()?;
        // Ask apps to announce changes; the messages themselves are only delivered while we act (see `watch`).
        let events = ["object:children-changed", "object:state-changed", "object:text-changed", "object:property-change", "window:"];
        let calls: Vec<Call> = events.iter().map(|e| Call { to: "org.a11y.atspi.Registry".into(), path: "/org/a11y/atspi/registry".into(), interface: "org.a11y.atspi.Registry", member: "RegisterEvent", args: vec![Arg::S(e.to_string())] }).collect();
        bus.batch(&calls, 1000);
        Ok(Linux { bus, x: X::connect().ok(), apps: HashMap::new(), focus: HashMap::new(), turn: None, watching: false, guard: Guard::new(), given: false, all_selected: None, adopted: vec![], warm: vec![], work: Work::default() })
    }

    fn x(&mut self) -> Res<&mut X> { self.x.as_mut().ok_or_else(|| "keys, mouse and pictures need X11 or XWayland; here use click, set and menu on ids".into()) }
    /// X, for what is done to this window. A program that draws on Wayland itself has no window there.
    fn x_of(&mut self, key: u64) -> Res<&mut X> {
        if key >> 63 == 1 && wayland() { return Err("this is a native Wayland window: keys, mouse and pictures cannot reach it; use click, set and menu on ids".into()); }
        self.x()
    }

    fn watch(&mut self, on: bool) {
        if self.watching == on { return; }
        self.watching = on;
        let _ = self.bus.driver(if on { "AddMatch" } else { "RemoveMatch" }, vec![Arg::S("type='signal',interface='org.a11y.atspi.Event.Object'".into())]);
    }

    fn catch_up(&mut self) { if let Some(x) = self.x.as_mut() { x.catch_up(); } }
    fn ask(&mut self, c: Call) -> Option<V> { self.catch_up(); self.bus.call(c, MS).ok() }
    fn asks(&mut self, calls: &[Call]) -> Vec<V> { self.catch_up(); self.bus.batch(calls, MS).into_iter().map(|r| r.unwrap_or(V::Null)).collect() }
    fn states(&mut self, e: &El) -> States { self.ask(e.call(ACCESSIBLE, "GetState", vec![])).map(|v| States::read(&v)).unwrap_or_default() }
    fn children(&mut self, e: &El) -> Vec<El> { self.ask(e.call(ACCESSIBLE, "GetChildren", vec![])).map(|v| v.list().iter().map(El::new).filter(|e| !e.none()).collect()).unwrap_or_default() }
    fn parent(&mut self, e: &El) -> Option<El> { self.ask(e.get(ACCESSIBLE, "Parent")).map(|v| El::new(&v)).filter(|e| !e.none()) }
    fn index(&mut self, e: &El) -> i32 { self.ask(e.call(ACCESSIBLE, "GetIndexInParent", vec![])).map_or(-1, |v| v.int() as i32) }
    fn app_of(&self, e: &El) -> Option<Rc<App>> { self.apps.get(&e.bus).cloned() }
    /// A browser, or an app made of web pages. It takes text only as keys, and tells about its pages a moment late.
    fn browser(&self, e: &El) -> bool { self.app_of(e).is_some_and(|a| matches!(&*a.toolkit, "Gecko" | "Chromium")) }
    fn attribute(&mut self, e: &El, name: &str) -> Option<String> { self.ask(e.call(ACCESSIBLE, "GetAttributes", vec![]))?.list().iter().find(|a| a.at(0).str() == name).map(|a| a.at(1).str().to_string()) }
    fn gecko(&self, e: &El) -> bool { self.app_of(e).is_some_and(|a| a.toolkit == "Gecko") }
    /// What an element can do, by name. Asked for all at once GTK 3 leaves the names out and Firefox calls each of them ";;".
    fn actions(&mut self, e: &El) -> Vec<String> {
        let all: Vec<String> = self.ask(e.call(ACTION, "GetActions", vec![])).unwrap_or(V::Null).list().iter().map(|a| a.at(0).str().to_lowercase()).collect();
        if all.iter().any(|n| !matches!(n.as_str(), "" | ";;")) { return all; }
        let n = self.ask(e.get(ACTION, "NActions")).map_or(0, |v| v.int()).clamp(0, 12);
        self.asks(&(0..n).map(|i| e.call(ACTION, "GetName", vec![Arg::I(i as i32)])).collect::<Vec<_>>()).iter().map(|v| v.str().to_lowercase()).collect()
    }
    fn window_of(&mut self, e: &El) -> Option<Window<El>> {
        let pid = self.app_of(e)?.pid;
        self.windows(&AppInfo { name: String::new(), id: String::new(), pid, front: false }).ok()?.into_iter().find(|w| w.el.bus == e.bus && !w.popup)
    }
    /// Click a drop-down until it says that it is open: one whose neighbour is still closing misses the first click. False if it
    /// does not say, or is open already.
    fn unfold(&mut self, e: &El) -> bool {
        let s = self.states(e);
        if !s.has(state::EXPANDABLE) || s.has(state::EXPANDED) { return false; }
        // What a page calls a drop-down may answer to a click in any way; only the real ones unfold.
        if self.browser(e) && !self.real_select(e) { return false; }
        let Some(w) = self.window_of(e) else { return false };
        for _ in 0..3 {
            self.scroll_into_view(e);
            let Some(at) = self.rect(e).map(|r| r.center()) else { return false };
            if self.mouse(&w, at, Mouse::Click { right: false, count: 1 }, Mods::default()).is_err() { return false; }
            let begun = Instant::now();
            while begun.elapsed() < Duration::from_millis(500) || begun.elapsed() < Duration::from_secs(3) && self.at_work(e) {
                if self.states(e).has(state::EXPANDED) { return true; }
                std::thread::sleep(Duration::from_millis(10));
            }
        }
        false
    }
    fn real_select(&mut self, e: &El) -> bool { self.gecko(e) && self.attribute(e, "tag").is_some_and(|t| t == "select") }
    /// Close Firefox's unfolded list again: it would catch the next click.
    fn fold(&mut self, e: &El) -> bool {
        let Some(w) = self.window_of(e) else { return false };
        // It says that it is unfolded a moment before the list is there.
        for _ in 0..80 { if self.unfolded(&w).is_some() || !self.states(e).has(state::EXPANDED) { break; } std::thread::sleep(Duration::from_millis(10)); }
        if !self.states(e).has(state::EXPANDED) { return true; }
        self.begin_input(&w).and_then(|_| self.key(&w, "escape", Mods::default())).is_ok() && self.folded(e)
    }
    /// Wait until a list has folded up: until then it swallows the next click.
    fn folded(&mut self, list: &El) -> bool {
        let begun = Instant::now();
        while self.states(list).has(state::EXPANDED) {
            if begun.elapsed() > Duration::from_millis(500) && (begun.elapsed() > Duration::from_secs(3) || !self.at_work(list)) { return false; }
            std::thread::sleep(Duration::from_millis(10));
        }
        true
    }
    /// The unfolded drop-down whose panel this option is in.
    fn list_of(&mut self, option: &El) -> Option<El> {
        let list = self.parent(option).and_then(|panel| self.parent(&panel))?;
        let v = self.asks(&[list.call(ACCESSIBLE, "GetRole", vec![]), list.call(ACCESSIBLE, "GetState", vec![])]);
        (v[0].int() == 11 && States::read(&v[1]).has(state::EXPANDED)).then_some(list)
    }
    /// Take an option of a list Firefox has unfolded, with the keyboard: its own way is a click at the option's place, and that
    /// is another option's while the list is still unfolding.
    fn take_unfolded(&mut self, list: &El, option: &El) -> Res<bool> {
        let Some(w) = self.window_of(option) else { return Ok(false) };
        self.begin_input(&w)?;
        self.walk_to(&w, list, option)
    }
    /// Walk to an option of an unfolded list and take it. False if the list does not say where in it the keyboard is.
    fn walk_to(&mut self, w: &Window<El>, list: &El, option: &El) -> Res<bool> {
        let app = AppInfo { name: String::new(), id: String::new(), pid: self.app_of(option).map_or(0, |a| a.pid), front: false };
        for _ in 0..8 {
            self.quiet(&app, 200);
            let open: Vec<El> = self.options(list).into_iter().map(|o| o.0).collect();
            let (Some(on), Some(to)) = (self.look(&open).into_iter().position(|r| r.states.has(state::FOCUSED)), open.iter().position(|o| o == option)) else { continue };
            if on == to {
                self.key(w, "return", Mods::default())?;
                self.folded(list);
                return Ok(true);
            }
            for _ in 0..to.abs_diff(on) { self.key(w, if to > on { "down" } else { "up" }, Mods::default())?; }
        }
        Ok(false)
    }
    /// The option of an unfolded drop-down. False if the row belongs to no such list, or another option has the same name.
    fn take_option(&mut self, e: &El) -> Res<bool> {
        let (mut up, mut n) = (self.parent(e), 0);
        while let Some(p) = up.filter(|p| &*p.path != ROOT && n < 24) {
            n += 1;
            let v = self.asks(&[p.call(ACCESSIBLE, "GetRole", vec![]), p.call(ACCESSIBLE, "GetState", vec![])]);
            if v[0].int() == 11 {
                if !States::read(&v[1]).has(state::EXPANDED) { return Ok(false); }
                let all = self.options(&p);
                let Some(name) = all.iter().find(|o| o.0 == *e).map(|o| o.1.clone()) else { return Ok(false) };
                if all.iter().filter(|o| o.1.to_lowercase() == name.to_lowercase()).count() > 1 { return Ok(false); }
                let Some(w) = self.window_of(e) else { return Ok(false) };
                return self.choose(&w, &p, &name).map(|_| true);
            }
            up = self.parent(&p);
        }
        Ok(false)
    }
    /// A row of a list in an app that is no browser.
    fn real_click(&mut self, e: &El) -> bool { self.x.is_some() && !self.browser(e) && self.ask(e.call(ACCESSIBLE, "GetRole", vec![])).is_some_and(|r| matches!(r.int(), 32 | 91)) }
    fn gtk(&self, e: &El, major: &str) -> bool { self.app_of(e).is_some_and(|a| a.toolkit.eq_ignore_ascii_case("gtk") && a.version.starts_with(major)) }

    /// Apps on the accessibility bus. What does not change about an app is asked once.
    fn accessible(&mut self) -> Vec<Rc<App>> {
        let root = El { bus: "org.a11y.atspi.Registry".into(), path: ROOT.into(), grid: None };
        let found = self.children(&root);
        // One that was asked while it was still starting did not know its own name yet: ask again.
        self.apps.retain(|_, a| !a.name.is_empty() && !a.toolkit.is_empty());
        let new: Vec<El> = found.iter().filter(|e| !self.apps.contains_key(&e.bus)).cloned().collect();
        let mut calls = vec![];
        for e in &new {
            calls.push(e.get(ACCESSIBLE, "Name"));
            calls.push(Call { to: "org.freedesktop.DBus".into(), path: "/org/freedesktop/DBus".into(), interface: "org.freedesktop.DBus", member: "GetConnectionUnixProcessID", args: vec![Arg::S(e.bus.to_string())] });
            calls.push(e.get("org.a11y.atspi.Application", "ToolkitName"));
            calls.push(e.get("org.a11y.atspi.Application", "Version"));
        }
        let said = self.asks(&calls);
        for (e, v) in new.iter().zip(said.chunks(4)) {
            let pid = v[1].int() as u32;
            if v[0].str().is_empty() && pid == 0 { continue; }
            self.apps.insert(e.bus.clone(), Rc::new(App { bus: e.bus.clone(), name: v[0].str().into(), pid, toolkit: v[2].str().into(), version: v[3].str().into() }));
        }
        self.apps.retain(|b, _| found.iter().any(|e| e.bus == *b));
        found.iter().filter_map(|e| self.apps.get(&e.bus).cloned()).collect()
    }

    /// One round of questions about many elements at once.
    fn look(&mut self, els: &[El]) -> Vec<Raw> {
        let calls: Vec<Call> = els.iter().flat_map(|e| [e.call(ACCESSIBLE, "GetRole", vec![]), e.get(ACCESSIBLE, "Name"), e.call(ACCESSIBLE, "GetState", vec![]), e.call(ACCESSIBLE, "GetInterfaces", vec![]), e.call(ACCESSIBLE, "GetChildren", vec![])]).collect();
        let said = self.asks(&calls);
        els.iter().zip(said.chunks(5)).map(|(e, v)| Raw { el: e.clone(), role: v[0].int() as u32, name: v[1].str().into(), states: States::read(&v[2]),
            faces: v[3].list().iter().filter_map(|f| f.str().rsplit('.').next()).map(String::from).collect(), children: v[4].list().iter().map(El::new).filter(|e| !e.none()).collect() }).collect()
    }
}

const TABLES: [u32; 3] = [55, 65, 66];

fn role(r: &Raw) -> &'static str {
    let s = r.states;
    let text = |r: &Raw| if s.has(state::EDITABLE) { if s.has(state::MULTI_LINE) { "TextArea" } else { "TextField" } } else if r.role == 79 { "TextField" } else { "Text" };
    match r.role {
        43 | 62 if s.has(state::CHECKABLE) && r.role == 62 => "CheckBox",
        43 | 62 | 26 => "Button", 129 => "MenuButton", 7 => "CheckBox", 130 => "Switch", 44 => "RadioButton", 11 if s.has(state::EDITABLE) => "TextField", 11 => "PopUpButton", 12 => "DateField",
        8 | 35 | 45 | 33 | 59 => "MenuItem", 34 => "MenuBar", 41 => "Menu", 88 => "Link", 37 => "Tab", 38 => "TabGroup", 51 | 15 => "Slider", 52 => "Stepper",
        40 => "TextField", 79 | 61 | 76 | 77 => text(r), 60 => "TextArea", 27 | 100 => "Image", 29 | 116 | 1 | 64 | 81 | 115 => "Text", 83 => "Heading", 42 | 103 => "Progress",
        55 | 65 | 66 => "Table", 31 | 98 => "List", 32 | 91 if s.has(state::SELECTABLE) => "Row", 90 => "Row", 56 | 10 | 47 | 57 | 58 => "Cell",
        82 | 95 => "WebArea", 23 | 16 | 19 | 69 | 2 | 9 | 22 => "Window", 6 | 18 => "Canvas", 101 | 102 => "Group", 73 | 85 if s.has(state::EDITABLE) => "TextArea",
        _ => "Group",
    }
}

fn wayland() -> bool { std::env::var_os("WAYLAND_DISPLAY").is_some() }

fn name_of_process(pid: u32) -> String { std::fs::read_to_string(format!("/proc/{pid}/comm")).unwrap_or_default().trim().into() }

impl Platform for Linux {
    type El = El;
    type Turn = std::fs::File;

    fn apps(&mut self) -> Res<Vec<AppInfo>> {
        let windows = self.x.as_ref().map(|x| x.windows()).unwrap_or_default();
        let front = windows.iter().find(|w| w.active).map(|w| w.pid);
        let mut out: Vec<AppInfo> = vec![];
        for a in self.accessible() {
            // Desktop services sit on the bus too; an app is something with a window.
            let shown = windows.iter().any(|w| w.pid == a.pid && !w.popup) || (self.x.is_none() || windows.iter().all(|w| w.pid != a.pid)) && !self.children(&El { bus: a.bus.clone(), path: ROOT.into(), grid: None }).is_empty();
            if !shown || out.iter().any(|o| o.pid == a.pid) { continue; }
            let id = name_of_process(a.pid);
            out.push(AppInfo { name: if a.name.is_empty() { id.clone() } else { a.name.clone() }, id, pid: a.pid, front: front == Some(a.pid) });
        }
        for w in windows.iter().filter(|w| !w.popup && w.pid != 0) {
            if out.iter().all(|o| o.pid != w.pid) { out.push(AppInfo { name: if w.class.is_empty() { name_of_process(w.pid) } else { w.class.clone() }, id: name_of_process(w.pid), pid: w.pid, front: w.active }); }
        }
        Ok(out)
    }

    fn launch(&mut self, name: &str, document: Option<&str>) -> Res<()> {
        let (program, mut args) = command_for(name, document).ok_or_else(|| format!("no app called \"{name}\""))?;
        if chromium_based(&program) { args.insert(0, SHOW_PAGES.into()); }
        self.guard.arm(0, Duration::from_secs(8));
        let child = Command::new(&program).args(&args)
            // Time 0 tells the window manager not to give the new window the focus.
            .env("DESKTOP_STARTUP_ID", crate::guard::mark())
            .env("ACCESSIBILITY_ENABLED", "1").env("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "1").env("QT_ACCESSIBILITY", "1").env("GNOME_ACCESSIBILITY", "1")
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn();
        let mut child = child.map_err(|e| format!("cannot start {program}: {e}"))?;
        std::thread::spawn(move || child.wait());
        Ok(())
    }

    fn windows(&mut self, app: &AppInfo) -> Res<Vec<Window<El>>> {
        let mut shown: Vec<XWindow> = self.x.as_ref().map(|x| x.windows()).unwrap_or_default().into_iter().filter(|w| w.pid == app.pid).collect();
        let real = shown.iter().any(|w| !w.popup);
        let mut out = vec![];
        let buses: Vec<Rc<App>> = self.accessible().into_iter().filter(|a| a.pid == app.pid).collect();
        let mut mute = false;
        for a in buses {
            let root = El { bus: a.bus.clone(), path: ROOT.into(), grid: None };
            self.catch_up();
            let tops: Vec<El> = match self.bus.call(root.call(ACCESSIBLE, "GetChildren", vec![]), MS) {
                Ok(v) => v.list().iter().map(El::new).filter(|e| !e.none()).collect(),
                Err(why) => { mute |= why == Fail::Timeout; vec![] }
            };
            let calls: Vec<Call> = tops.iter().flat_map(|e| [e.get(ACCESSIBLE, "Name"), e.call(ACCESSIBLE, "GetRole", vec![]), e.call(ACCESSIBLE, "GetState", vec![]), e.call(COMPONENT, "GetExtents", vec![Arg::U(0)])]).collect();
            let said = self.asks(&calls);
            // Those with a title first: they are easy to match, and what is left then is not taken for one of them.
            let mut tops: Vec<(El, &[V])> = tops.into_iter().zip(said.chunks(4)).collect();
            tops.sort_by_key(|(_, v)| v[0].str().is_empty());
            for (e, v) in tops {
                let (title, kind, s) = (v[0].str().to_string(), v[1].int(), States::read(&v[2]));
                // Its X window: same title first, then same place, then the only one left of its kind.
                let r = rect_of(&v[3]);
                let popup = matches!(kind, 69 | 41 | 33 | 64);
                let near = |w: &XWindow| r.is_some_and(|r| (w.rect.w - r.w).abs() < 60.0 && (w.rect.h - r.h).abs() < 80.0 && (w.rect.x - r.x).abs() < 60.0 && (w.rect.y - r.y).abs() < 80.0);
                let at = shown.iter().position(|w| !title.is_empty() && w.title == title && near(w)).or_else(|| shown.iter().position(|w| !title.is_empty() && w.title == title))
                    .or_else(|| shown.iter().position(|w| w.popup == popup && near(w))).or_else(|| { let mut same = shown.iter().enumerate().filter(|(_, w)| w.popup == popup); same.next().filter(|_| same.next().is_none() && !popup).map(|(i, _)| i) })
                    .or_else(|| shown.iter().position(near));
                let xw = at.map(|i| shown.remove(i));
                // Browsers also list boxes that are not on screen at all, such as an empty list of suggestions.
                if xw.is_none() && self.x.is_some() && (!s.has(state::SHOWING) || !popup && real && !shown.iter().any(|w| !w.popup)) { continue; }
                if popup && xw.as_ref().is_none_or(|w| w.popup) && !s.has(state::SHOWING) { continue; }
                let key = xw.as_ref().map_or_else(|| path_key(&e), |w| w.id as u64);
                out.push(Window { key, title: if title.is_empty() { xw.as_ref().map(|w| w.title.clone()).unwrap_or_default() } else { title },
                    focused: s.has(state::ACTIVE) || xw.as_ref().is_some_and(|w| w.active), modal: s.has(state::MODAL) || xw.as_ref().is_some_and(|w| w.modal), popup: xw.as_ref().map_or(popup, |w| w.popup), el: e });
            }
        }
        // Windows that say nothing about themselves can still be seen and clicked.
        if out.is_empty() {
            for w in shown.iter().filter(|w| !w.popup) { out.push(Window { el: El { bus: "".into(), path: w.id.to_string().into(), grid: mute.then(|| MUTE.into()) }, key: w.id as u64, title: w.title.clone(), focused: w.active, modal: w.modal, popup: false }); }
        }
        out.sort_by_key(|w| !w.focused);
        Ok(out)
    }

    fn tree(&mut self, window: &Window<El>, options: &ReadOptions) -> Res<Tree<El>> {
        if window.el.bus.is_empty() { return Ok(Tree { root: Node::new(window.el.clone(), "Window"), busy: false, partial: window.el.grid.is_some() }); }
        let start = Instant::now();
        let mut read = Reading { all: vec![], links: vec![], busy: false, partial: false };
        let mut wave = vec![(usize::MAX, window.el.clone())];
        // GTK 3 says "not showing" of what is further down in a scrolled part. `down` are the elements inside of one.
        let (three, mut down) = (self.gtk(&window.el, "3"), vec![]);
        // Level by level: every element of a level is asked at the same time.
        while !wave.is_empty() {
            if start.elapsed() > Duration::from_secs(5) || read.all.len() > 12000 { read.partial = true; break; }
            let raws = self.look(&wave.iter().map(|(_, e)| e.clone()).collect::<Vec<_>>());
            let mut next = vec![];
            for ((parent, _), mut raw) in wave.into_iter().zip(raws) {
                let top = parent == usize::MAX;
                let web = !top && read.web(parent);
                // On a web page things below the fold count too: scrolling to them is automatic.
                if !top && !(raw.states.has(state::SHOWING) || (web || down[parent]) && raw.states.has(state::VISIBLE)) { continue; }
                // Scroll bars, separators, and the button that is part of a drop-down.
                if matches!(raw.role, 48 | 50) || (raw.role == 62 && !top && read.all[parent].0.role == 11) { continue; }
                // Of a closed drop-down only the box to write in, if it has one.
                if !top && read.all[parent].0.role == 11 && !read.all[parent].0.states.has(state::EXPANDED) && !raw.states.has(state::EDITABLE) { continue; }
                // The panel of an unfolded one is no option, though Firefox names it after the chosen one.
                if raw.role == 33 && !top && read.all[parent].0.role == 11 { raw.role = 39; raw.name.clear(); }
                read.busy |= raw.states.has(state::BUSY) && matches!(raw.role, 82 | 95);
                let i = read.all.len();
                let grid = TABLES.contains(&raw.role) && raw.faces.iter().any(|f| f == "Table") && !web;
                // Closed menus and lists, and grids (read by row below), are not walked.
                let shut = three && raw.role == 62 && raw.states.has(state::EXPANDABLE) && !raw.states.has(state::EXPANDED) || !top && down[parent] && raw.role == 37 && !raw.states.has(state::SELECTED);
                // A list of thousands is not read to its end.
                down.push(three && !shut && (raw.role == 49 || !top && down[parent]) && raw.children.len() < 200);
                if !(grid || shut || raw.role == 35 && !raw.name.is_empty() && !raw.states.has(state::EXPANDED) || matches!(raw.role, 8 | 45 | 52)) { next.extend(raw.children.iter().map(|c| (i, c.clone()))); }
                read.links.push(vec![]);
                if !top { read.links[parent].push(i); }
                read.all.push((raw, grid, web));
            }
            wave = next;
        }
        // An app that answers nothing has not shown an empty window.
        if read.all.first().is_none_or(|(r, ..)| r.role == 0) { return Ok(Tree { root: Node::new(window.el.clone(), "Window"), busy: false, partial: true }); }
        if self.warm(&read) { return self.tree(window, options); }
        let mut nodes = self.details(&read);
        self.dates(&read, &mut nodes);
        for i in 0..read.all.len() { if read.all[i].1 { let grid = self.grid(&read.all[i].0, options, &mut read.partial); if let (Some(g), Some(n)) = (grid, nodes[i].as_mut()) { n.children = g.children; n.columns = g.columns; n.total_rows = g.total_rows; } } }
        // Children come after their parents, so building from the end finds every child ready.
        for i in (0..read.all.len()).rev() {
            let kids: Vec<Node<El>> = read.links[i].iter().filter_map(|c| nodes[*c].take()).collect();
            if let Some(n) = nodes[i].as_mut() {
                if !read.all[i].1 { n.children = kids; }
                // A label around a field repeats what the field already says about itself.
                if n.role == "Text" && crate::screen::holds_control(&n.children) { n.role = "Group"; n.label.clear(); n.value.clear(); }
                let rows = n.children.iter().filter(|c| c.role == "Row").count();
                // A drop-down that can also be written in is a box to write in, under the drop-down's name.
                if n.role == "PopUpButton" { if let Some(k) = n.children.iter().position(|c| c.role == "TextField") { let mut c = n.children.remove(k); if c.label.is_empty() || !n.label.is_empty() { c.label = n.label.clone(); } *n = c; } }
                if n.role == "Table" && rows > 0 { head(n); }
                if n.role != "Table" { let mut k = n.row; for c in n.children.iter_mut().filter(|c| c.role == "Row" && c.row == 0) { k += 1; c.row = k; } }
                else if n.total_rows == 0 { let mut k = 0; number(&mut n.children, &mut k); n.total_rows = rows.max(k); }
                tidy(n);
            }
        }
        if let Some(e) = read.all.iter().rev().find(|(r, ..)| r.states.has(state::FOCUSED) && r.role != 23) { self.focus.insert(self.apps.get(&window.el.bus).map_or(0, |a| a.pid), e.0.el.clone()); }
        Ok(Tree { root: nodes[0].take().unwrap(), busy: read.busy, partial: read.partial })
    }

    fn alive(&mut self, e: &El) -> bool {
        if e.bus.is_empty() { return true; }
        matches!(self.bus.call(e.call(ACCESSIBLE, "GetState", vec![]), MS), Ok(v) if !States::read(&v).has(6) && States::read(&v).0 != 0)
    }

    fn rect(&mut self, e: &El) -> Option<Rect> {
        if e.bus.is_empty() { let id: u32 = e.path.parse().ok()?; return self.x.as_ref()?.windows().iter().find(|w| w.id == id).map(|w| w.rect); }
        if !self.gtk(e, "4") {
            let r = self.ask(e.call(COMPONENT, "GetExtents", vec![Arg::U(0)])).and_then(|v| rect_of(&v));
            return if r.is_none() && self.gtk(e, "3") { self.place_in_list(e) } else { r };
        }
        // GTK 4 only knows places inside its window: add where that window is.
        let pid = self.app_of(e)?.pid;
        let mut line = vec![e.clone()];
        while line.len() < 64 { match self.parent(line.last().unwrap()) { Some(p) if &*p.path != ROOT => line.push(p), _ => break } }
        let places: Vec<Option<Rect>> = self.asks(&line.iter().map(|e| e.call(COMPONENT, "GetExtents", vec![Arg::U(1)])).collect::<Vec<_>>()).iter().map(rect_of).collect();
        let mine = places[0]?;
        let app = AppInfo { name: String::new(), id: String::new(), pid, front: false };
        let key = self.windows(&app).ok()?.into_iter().find(|w| w.el == *line.last().unwrap())?.key as u32;
        let x = self.x.as_ref()?;
        let shown = x.windows();
        // Inside an open menu or list, which is a window of its own: recognised by its size.
        for p in places.iter().flatten() {
            if let Some(w) = shown.iter().find(|w| w.popup && w.pid == pid && w.rect.w > 20.0 && (w.rect.w - p.w).abs() < 4.0 && (w.rect.h - p.h).abs() < 16.0) {
                return Some(Rect { x: mine.x - p.x + w.rect.x, y: mine.y - p.y + w.rect.y + (w.rect.h - p.h) / 2.0, ..mine });
            }
        }
        let (w, s) = (shown.iter().find(|w| w.id == key)?, x.shadow(key));
        Some(Rect { x: mine.x + w.rect.x + s.x, y: mine.y + w.rect.y + s.y, ..mine })
    }

    fn press(&mut self, e: &El) -> Res<bool> {
        self.all_selected = None;
        if e.bus.is_empty() || e.grid.is_some() { return Ok(false); }
        // Choosing a row is not all a click does: many apps answer to the press, which a list tells them of only after a real one.
        if self.real_click(e) { return self.take_option(e); }
        if self.gecko(e) && self.x.is_some() { if let Some(list) = self.list_of(e) { return self.take_unfolded(&list, e); } }
        // Menus opened this way would grab the user's keyboard and mouse; opened with our own pointer they grab ours.
        let v = self.asks(&[e.call(ACCESSIBLE, "GetRole", vec![]), e.call(ACCESSIBLE, "GetState", vec![])]);
        let opens = matches!(v[0].int(), 33 | 11 | 129) || States::read(&v[1]).has(42);
        // Those a page draws itself grab nothing.
        if self.x.is_some() && opens && (v[0].int() == 11 || self.page_of(e).is_none()) { return Ok(v[0].int() == 11 && self.unfold(e)); }
        // Firefox presses with a click at the element's place, which goes wrong while the page is still scrolling to it.
        if self.gecko(e) { self.scroll_into_view(e); }
        let wanted = ["click", "press", "toggle", "activate", "jump", "select", "check", "uncheck", "open", "expand or contract", "showmenu", "push"];
        let names = self.actions(e);
        let Some(i) = wanted.iter().find_map(|w| names.iter().position(|n| n == w || n.ends_with(&format!(".{w}")))) else { return Ok(false) };
        match self.bus.call(e.call(ACTION, "DoAction", vec![Arg::I(i as i32)]), ANSWER) {
            Ok(V::B(false)) => Ok(false),
            Ok(_) | Err(Fail::Timeout) => {
                // GTK 4 holds the button down for a quarter of a second, tells the app only then, and does not hear another press before.
                // Without our keyboard: a dialog that closes with it in it takes the user's along for a moment.
                if matches!(v[0].int(), 43 | 62) && self.gtk(e, "4") { self.end_input(); std::thread::sleep(Duration::from_millis(270)); }
                Ok(true)
            }
            Err(Fail::Gone(_)) => Ok(true), // it closed because of the press
            Err(Fail::Error(_)) => Ok(false),
        }
    }

    // Its own action for this would raise the window over the user's.
    fn opens_to_write(&mut self, e: &El) -> bool { self.actions(e).iter().any(|n| n == "edit") }

    fn expand(&mut self, e: &El, open: bool) -> bool {
        // Firefox offers to, says that it did, and does nothing. On a page a press does it.
        if self.browser(e) { if open || !self.real_select(e) { return false; } self.fold(e); return true; }
        // In a table the cell knows how, not the row.
        let e = El { grid: None, ..e.clone() };
        let names = self.actions(&e);
        let Some(i) = ["expand or contract", "expand", "toggle", "activate"].iter().find_map(|w| names.iter().position(|n| n == w)) else { return false };
        self.ask(e.call(ACTION, "DoAction", vec![Arg::I(i as i32)]));
        true
    }

    fn focus(&mut self, w: &Window<El>, e: &El) -> bool {
        self.all_selected = None;
        // A browser whose window lost our keyboard in between still says what had the caret then: ask for it again.
        if !self.browser(e) && self.states(e).has(state::FOCUSED) { return true; }
        // GTK 3 answers a focus request by raising its window over the user's: click instead.
        if self.gtk(e, "3") || e.grid.is_some() { return false; }
        let _ = self.begin_input(w);
        if !self.ask(e.call(COMPONENT, "GrabFocus", vec![])).is_some_and(|v| v.yes()) { return false; }
        let begun = Instant::now();
        loop {
            if self.states(e).has(state::FOCUSED) { return true; }
            let t = begun.elapsed();
            if t > Duration::from_secs(3) || t > Duration::from_millis(500) && !self.at_work(e) { return false; }
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    fn leave_box(&mut self, w: &Window<El>, e: &El) -> bool {
        if !self.browser(e) {
            // Elsewhere it is enough that the window loses the keyboard: the box is told that it was left.
            let Some(x) = self.x.as_mut().filter(|_| !e.bus.is_empty()) else { return false };
            x.unfocus();
            return true;
        }
        if !self.states(e).has(state::FOCUSED) { return false; }
        // The page itself takes the caret, which is nowhere then.
        let Some(page) = self.page_of(e) else { return false };
        let _ = self.begin_input(w);
        if !self.ask(page.call(COMPONENT, "GrabFocus", vec![])).is_some_and(|v| v.yes()) { return false; }
        let begun = Instant::now();
        while self.states(e).has(state::FOCUSED) && (begun.elapsed() < Duration::from_millis(300) || begun.elapsed() < Duration::from_secs(3) && self.at_work(e)) { std::thread::sleep(Duration::from_millis(5)); }
        true
    }

    fn select(&mut self, e: &El) -> bool {
        if let Some(grid) = &e.grid {
            let grid = El { bus: e.bus.clone(), path: grid.clone(), grid: None };
            let i = self.index(e);
            let Some(row) = self.ask(grid.call(TABLE, "GetRowAtIndex", vec![Arg::I(i)])).map(|v| v.int() as i32).filter(|r| *r >= 0) else { return false };
            if let Some(V::A(now)) = self.ask(grid.call(TABLE, "GetSelectedRows", vec![])) { for r in now { if r.int() as i32 != row { self.ask(grid.call(TABLE, "RemoveRowSelection", vec![Arg::I(r.int() as i32)])); } } }
            return self.ask(grid.call(TABLE, "AddRowSelection", vec![Arg::I(row)])).is_some_and(|v| v.yes());
        }
        if self.real_click(e) || !self.states(e).has(state::SELECTABLE) { return false; }
        let Some(parent) = self.parent(e) else { return false };
        let i = self.index(e);
        if i < 0 || !self.ask(parent.call(SELECTION, "SelectChild", vec![Arg::I(i)])).is_some_and(|v| v.yes()) { return false; }
        self.states(e).has(state::SELECTED)
    }

    fn scroll_into_view(&mut self, e: &El) -> bool {
        if e.bus.is_empty() { return false; }
        // Browsers know what is in view, and would move the page even when nothing is gained.
        let web = self.browser(e);
        if self.gtk(e, "") { return self.scroll_panes(e); }
        let mut was = self.rect(e);
        if web && self.states(e).has(state::SHOWING) {
            // Chromium says so too of what lies just outside the part of the page that is in view.
            let Some(page) = self.page_of(e) else { return true };
            let view = self.rect(&page);
            if let (Some(p), Some(r)) = (view, was) { let c = r.center(); if c.x >= p.x && c.y >= p.y && c.x <= p.x + p.w && c.y <= p.y + p.h { return true; } } else { return true; }
        }
        if !self.ask(e.call(COMPONENT, "ScrollTo", vec![Arg::U(6)])).is_some_and(|v| v.yes()) { return false; }
        if !web { return true; }
        // The page glides there: wait until it has arrived.
        let mut moved = false;
        for _ in 0..40 {
            std::thread::sleep(Duration::from_millis(15));
            let now = self.rect(e);
            if now == was && (moved || self.states(e).has(state::SHOWING)) { break; }
            moved |= now != was;
            was = now;
        }
        true
    }

    fn text(&mut self, e: &El) -> String {
        if e.bus.is_empty() { return String::new(); }
        let said = self.asks(&[e.call(ACCESSIBLE, "GetRole", vec![]), e.call(TEXT, "GetText", vec![Arg::I(0), Arg::I(-1)])]);
        // A drop-down says what it shows, not everything it has to offer.
        if said[0].int() == 11 && !self.states(e).has(state::EDITABLE) { return self.shown_choice(e); }
        let mut t = said[1].str().replace('\u{fffc}', "");
        // Some boxes of GTK 4 have nothing to say to "all of it", and all of it when they are told how much that is.
        if t.is_empty() { if let Some(n) = self.ask(e.get(TEXT, "CharacterCount")).map(|v| v.int() as i32).filter(|n| *n > 0) { t = self.ask(e.call(TEXT, "GetText", vec![Arg::I(0), Arg::I(n)])).map(|v| v.str().replace('\u{fffc}', "")).unwrap_or_default(); } }
        if !t.is_empty() { return t; }
        // A container: the text of everything in it.
        let (mut out, mut wave) = (vec![], self.children(e));
        let has_text = self.ask(e.call(ACCESSIBLE, "GetInterfaces", vec![])).is_some_and(|v| v.list().iter().any(|f| f.str() == TEXT));
        if has_text && self.states(e).has(state::EDITABLE) { return t; }
        let start = Instant::now();
        while let Some(next) = wave.pop() {
            if start.elapsed() > Duration::from_secs(3) { break; }
            let r = self.look(&[next]).pop().unwrap();
            if !r.states.has(state::VISIBLE) { continue; }
            if r.children.is_empty() {
                let own = if r.faces.iter().any(|f| f == "Text") { self.ask(r.el.call(TEXT, "GetText", vec![Arg::I(0), Arg::I(-1)])).map(|v| v.str().to_string()).unwrap_or_default() } else { String::new() };
                let s = if own.trim().is_empty() { r.name } else { own };
                if !s.trim().is_empty() { out.push(s.trim_end().to_string()); }
            } else { wave.extend(r.children.into_iter().rev()); }
        }
        if out.is_empty() { self.ask(e.get(ACCESSIBLE, "Name")).map(|v| v.str().into()).unwrap_or_default() } else { out.join("\n") }
    }

    fn set_text(&mut self, e: &El, text: &str) -> bool { !e.bus.is_empty() && !self.browser(e) && self.ask(e.call(EDITABLE, "SetTextContents", vec![Arg::S(text.into())])).is_some_and(|v| v.yes()) }

    fn insert_text(&mut self, w: &Window<El>, text: &str) -> bool {
        let all_selected = self.all_selected.take() == Some(w.key);
        let Some(app) = self.app_of(&w.el) else { return false };
        if !app.toolkit.eq_ignore_ascii_case("gtk") && !app.toolkit.eq_ignore_ascii_case("qt") { return false; }
        let known = self.focus.get(&app.pid).cloned();
        let mut s = known.as_ref().map(|e| self.states(e)).unwrap_or_default();
        if !s.has(state::FOCUSED) { let _ = self.tree(w, &ReadOptions::default()); }
        let Some(e) = self.focus.get(&app.pid).cloned() else { return false };
        if !s.has(state::FOCUSED) { s = self.states(&e); }
        if !s.has(state::FOCUSED) || !s.has(state::EDITABLE) || (text.contains('\n') && !s.has(state::MULTI_LINE)) { return false; }
        let said = self.asks(&[e.get(TEXT, "CaretOffset"), e.get(TEXT, "CharacterCount"), e.call(TEXT, "GetSelection", vec![Arg::I(0)])]);
        let (mut caret, mut count) = (said[0].int() as i32, said[1].int());
        let (mut a, mut b) = (said[2].at(0).int() as i32, said[2].at(1).int() as i32);
        if all_selected { (a, b) = (0, count as i32); }
        if b > a { if !self.ask(e.call(EDITABLE, "DeleteText", vec![Arg::I(a), Arg::I(b)])).is_some_and(|v| v.yes()) { return false; } caret = a; count -= (b - a) as i64; }
        let n = text.chars().count() as i64;
        // The interface is documented in characters but GTK counts bytes.
        let len = if self.gtk(&e, "") { text.len() } else { n as usize };
        self.ask(e.call(EDITABLE, "InsertText", vec![Arg::I(caret), Arg::S(text.into()), Arg::I(len as i32)]));
        if self.ask(e.get(TEXT, "CharacterCount")).is_none_or(|v| v.int() != count + n) { return false; }
        self.ask(e.call(TEXT, "SetCaretOffset", vec![Arg::I(caret + n as i32)]));
        true
    }

    fn replace(&mut self, e: &El, start: usize, len: usize, text: &str) -> bool {
        let (a, b) = (start as i32, (start + len) as i32);
        if self.browser(e) {
            // Choose the words and type over them. An empty text cannot be typed, and a key that deletes does it.
            let Some(w) = self.window_of(e) else { return false };
            if !self.focus(&w, e) || !self.select_text(e, start, len) || self.begin_input(&w).is_err() { return false; }
            return if text.is_empty() { self.key(&w, "delete", Mods::default()) } else { self.type_text(&w, text) }.is_ok();
        }
        if !self.ask(e.call(EDITABLE, "DeleteText", vec![Arg::I(a), Arg::I(b)])).is_some_and(|v| v.yes()) { return false; }
        let n = if self.gtk(e, "") { text.len() } else { text.chars().count() };
        text.is_empty() || self.ask(e.call(EDITABLE, "InsertText", vec![Arg::I(a), Arg::S(text.into()), Arg::I(n as i32)])).is_some()
    }

    fn select_text(&mut self, e: &El, start: usize, len: usize) -> bool {
        let (a, b) = (start as i32, (start + len) as i32);
        self.all_selected = None;
        // The first call changes a selection there already is, the second makes one.
        let _ = self.ask(e.call(TEXT, "SetSelection", vec![Arg::I(0), Arg::I(a), Arg::I(b)]));
        let there = |x: &mut Self| (0..if x.browser(e) { 20 } else { 1 }).any(|i| { if i > 0 { std::thread::sleep(Duration::from_millis(10)); } x.ask(e.call(TEXT, "GetSelection", vec![Arg::I(0)])).is_some_and(|v| (v.at(0).int(), v.at(1).int()) == (a as i64, b as i64)) });
        if there(self) { return true; }
        let _ = self.ask(e.call(TEXT, "AddSelection", vec![Arg::I(a), Arg::I(b)]));
        there(self)
    }

    fn checked(&mut self, e: &El) -> Option<bool> { let s = self.states(e); if s.0 == 0 { None } else { Some(s.has(state::CHECKED) || s.has(state::PRESSED)) } }

    fn number(&mut self, e: &El) -> Option<(f64, f64, f64)> {
        let v = self.asks(&[e.get(VALUE, "CurrentValue"), e.get(VALUE, "MinimumValue"), e.get(VALUE, "MaximumValue")]);
        // Without a lowest or highest it can go anywhere; Firefox then says nothing, or 0 for both.
        let (now, lo, hi) = (v[0].num()?, v[1].num(), v[2].num());
        Some(match (lo, hi) { (Some(lo), Some(hi)) if hi > lo => (now, lo, hi), (None, Some(hi)) if hi > 0.0 => (now, f64::MIN, hi), _ => (now, lo.filter(|_| hi.is_none()).unwrap_or(f64::MIN), f64::MAX) })
    }

    fn set_number(&mut self, e: &El, n: f64) -> bool {
        // Firefox writes the number in a box and tells the page nothing about it. Its sliders do tell.
        if self.gecko(e) && self.ask(e.call(ACCESSIBLE, "GetRole", vec![])).is_some_and(|v| v.int() == 52) { return false; }
        self.bus.call(e.call(PROPERTIES, "Set", vec![Arg::S(VALUE.into()), Arg::S("CurrentValue".into()), Arg::Var(Box::new(Arg::D(n)))]), MS).is_ok()
    }

    fn offers(&mut self, e: &El) -> Vec<String> {
        if !self.browser(e) && !self.gtk(e, "3") { return vec![]; }
        let mut all = self.options(e);
        if all.is_empty() && self.gecko(e) && self.states(e).has(state::EXPANDED) { if let Some(open) = self.window_of(e).and_then(|w| self.unfolded(&w)) { all = self.options(&open); } }
        all.into_iter().map(|o| o.1).filter(|n| !n.is_empty()).collect()
    }

    fn date(&mut self, e: &El) -> Vec<Part<El>> {
        let (mut out, mut wave) = (vec![], vec![e.clone()]);
        for _ in 0..4 {
            // In order: a part takes the place of its parent in the line.
            let mut next = vec![];
            for r in self.look(&wave) {
                if r.role == 52 || r.role == 79 && r.el != *e { next.push((true, r.el.clone(), r.name.clone())); } else if r.role != 43 { next.extend(r.children.iter().map(|c| (false, c.clone(), String::new()))); }
            }
            if next.is_empty() { break; }
            if next.iter().all(|n| n.0) || next.iter().any(|n| n.0) {
                let parts: Vec<_> = next.into_iter().map(|n| n.1).collect();
                for r in self.look(&parts).into_iter().filter(|r| matches!(r.role, 52 | 79)) {
                    let said = self.asks(&[r.el.call(TEXT, "GetText", vec![Arg::I(0), Arg::I(-1)]), r.el.get(VALUE, "MinimumValue"), r.el.get(VALUE, "MaximumValue"), r.el.call(ACCESSIBLE, "GetAttributes", vec![])]);
                    // Browsers write what a part shows in its description; Chromium has no text for it.
                    let shows = said[3].list().iter().find(|a| a.at(0).str() == "valuetext").map_or(said[0].str(), |a| a.at(1).str());
                    let range = said[1].num().zip(said[2].num()).filter(|(lo, hi)| hi > lo);
                    out.push(Part { el: r.el.clone(), name: r.name.clone(), text: shows.replace('\u{fffc}', "").trim().to_string(), range });
                }
                break;
            }
            wave = next.into_iter().map(|n| n.1).collect();
        }
        out
    }

    fn choose(&mut self, w: &Window<El>, e: &El, option: &str) -> Res<()> {
        let q = option.to_lowercase();
        let app = AppInfo { name: String::new(), id: String::new(), pid: self.app_of(e).map_or(0, |a| a.pid), front: false };
        let pick = |all: &[(El, String)]| all.iter().position(|(_, n)| n.to_lowercase() == q).or_else(|| all.iter().position(|(_, n)| n.to_lowercase().contains(&q)));
        let mut all = self.options(e);
        // Unknown for a list that is open already: see `took`.
        let was = if !self.browser(e) && self.states(e).has(state::EXPANDED) { String::new() } else { self.shown_choice(e) };
        if self.browser(e) && (pick(&all).is_some() || all.is_empty() && self.gecko(e)) { return self.choose_on_page(w, e, &all, option, &was); }
        // Some lists can be set without opening them.
        if let Some(i) = pick(&all) {
            if self.ask(e.call(SELECTION, "SelectChild", vec![Arg::I(i as i32)])).is_some_and(|v| v.yes()) {
                for _ in 0..20 { if self.shown_choice(e).to_lowercase() == all[i].1.to_lowercase() { return Ok(()); } std::thread::sleep(Duration::from_millis(10)); }
            }
        }
        let open = |x: &mut Linux| x.states(e).has(state::EXPANDED);
        // While it is unfolded the option under the pointer passes for the chosen one: only a list that has closed says what was taken.
        let took = |x: &mut Linux, name: &str, tries: u32| (0..tries).any(|i| { if i > 0 { std::thread::sleep(Duration::from_millis(10)); } !open(x) && x.shown_choice(e).to_lowercase() == name.to_lowercase() });
        if !open(self) && !self.press(e)? { let at = self.rect(e).ok_or("it has no place on screen")?.center(); self.mouse(w, at, Mouse::Click { right: false, count: 1 }, Mods::default())?; }
        let (mut end, mut missed) = (Instant::now() + Duration::from_millis(1500), 0);
        loop {
            all = self.options(e).into_iter().collect();
            for p in self.windows(&app)?.iter().filter(|w| w.popup) { all.extend(self.options(&p.el)); }
            if let Some(i) = pick(&all) {
                let (el, name) = all[i].clone();
                if !self.real_click(&el) && self.states(&el).has(state::SHOWING) && self.press(&el)? && took(self, &name, 30) { return Ok(()); }
                self.scroll_into_view(&el);
                if let Some(r) = self.rect(&el).filter(|r| r.w > 0.0) {
                    self.mouse(w, r.center(), Mouse::Click { right: false, count: 1 }, Mods::default())?;
                    // A list that is still unfolding can miss the click. Not every list says what it shows.
                    if took(self, &name, 40) { return Ok(()); }
                    let now = self.shown_choice(e);
                    if !open(self) && (now.is_empty() || !was.is_empty() && now != was) { return Ok(()); }
                    if missed == 2 { let _ = self.begin_input(w).and_then(|_| self.key(w, "escape", Mods::default())); return Err(format!("it still shows \"{now}\" after \"{name}\" was clicked")); }
                    missed += 1; end = Instant::now() + Duration::from_millis(1500);
                    if !open(self) && (self.states(e).has(state::EXPANDABLE) || !self.states(&el).has(state::SHOWING)) { let _ = self.press(e); std::thread::sleep(Duration::from_millis(150)); }
                    continue;
                }
                // Lists a browser draws itself have no places; they follow the keyboard.
                if self.states(e).has(state::FOCUSED) || self.focus(w, e) {
                    self.begin_input(w)?; self.type_text(w, &name)?; self.key(w, "return", Mods::default())?;
                    if took(self, &name, 30) { return Ok(()); }
                }
            }
            if Instant::now() > end { let _ = self.begin_input(w).and_then(|_| self.key(w, "escape", Mods::default())); return Err(format!("no option \"{option}\"; have: {}", all.iter().map(|(_, n)| n.as_str()).collect::<Vec<_>>().join(", "))); }
            std::thread::sleep(Duration::from_millis(30));
        }
    }

    /// Menu commands can be given without opening the menu.
    fn menu(&mut self, w: &Window<El>, path: &[&str]) -> bool {
        if w.el.bus.is_empty() { return false; }
        let mut wave = vec![w.el.clone()];
        let clean = |s: &str| s.to_lowercase().trim_end_matches(['…', '.', ' ']).to_string();
        let mut at = None;
        for _ in 0..8 {
            let raws = self.look(&wave);
            if let Some(b) = raws.iter().find(|r| r.role == 34) { at = Some(b.el.clone()); break; }
            wave = raws.into_iter().filter(|r| matches!(r.role, 20 | 23 | 39 | 63 | 85) && r.states.has(state::SHOWING)).flat_map(|r| r.children).collect();
        }
        for (i, part) in path.iter().enumerate() {
            let Some(e) = at else { return false };
            let kids = self.children(&e);
            let Some(hit) = self.look(&kids).into_iter().find(|r| clean(&r.name) == clean(part) && r.states.has(state::SENSITIVE)) else { return false };
            if i + 1 == path.len() && hit.role == 33 { return false; }
            at = Some(hit.el);
        }
        at.is_some_and(|e| self.press(&e).unwrap_or(false))
    }

    fn begin_input(&mut self, w: &Window<El>) -> Res<()> {
        let (key, chromium) = (w.key as u32, self.app_of(&w.el).is_some_and(|a| a.toolkit == "Chromium"));
        if w.el.bus.is_empty() && w.el.grid.is_some() { return Err("the app does not answer; nothing was sent to it".into()); }
        let x = self.x_of(w.key)?;
        if chromium { x.be_heard(); }
        x.focus(key)
    }
    fn end_input(&mut self) {
        // An open menu or suggestion list would close if its window lost the keyboard.
        if let Some(x) = self.x.as_mut() { if !x.windows().iter().any(|w| w.popup) { x.unfocus(); } }
    }
    fn mouse(&mut self, w: &Window<El>, at: Point, what: Mouse, mods: Mods) -> Res<()> { let key = w.key as u32; self.all_selected = None;
        if w.el.bus.is_empty() && w.el.grid.is_some() { return Err("the app does not answer; nothing was pressed".into()); }
        if matches!(what, Mouse::Click { .. }) {
            // A list or menu that is just closing would swallow a click beside it.
            let inside = |r: &Rect| at.x >= r.x && at.y >= r.y && at.x < r.x + r.w && at.y < r.y + r.h;
            for _ in 0..40 {
                let Some(x) = self.x.as_ref() else { break };
                let (pid, all) = (x.pid(key), x.windows());
                let open: Vec<_> = all.iter().filter(|m| m.popup && m.pid == pid && m.id != key).collect();
                if open.is_empty() || open.iter().any(|m| inside(&m.rect)) { break; }
                std::thread::sleep(Duration::from_millis(10));
            }
        }
        // A covered window is lifted for a moment: two agents doing that at once could click into each other's.
        let _alone = lock("pointer", 5000).ok_or("another agent kept the pointer busy; try again")?;
        self.x_of(w.key)?.mouse(key, at, what, mods)
    }
    fn key(&mut self, w: &Window<El>, key: &str, mods: Mods) -> Res<()> { let at = w.key as u32; self.all_selected = (key == "a" && mods == Mods { ctrl: true, ..Mods::default() }).then_some(w.key); self.x_of(w.key)?.key(at, key, mods) }
    fn type_text(&mut self, w: &Window<El>, text: &str) -> Res<()> { let at = w.key as u32; self.all_selected = None; self.x_of(w.key)?.type_text(at, text) }

    fn turn(&self, name: &str, ms: u64) -> Option<std::fs::File> { lock(&on_this_screen(name), ms) }
    fn front(&mut self) -> Option<u64> { self.x.as_ref().map(|x| x.active() as u64).filter(|w| *w != 0) }
    fn bring_to_front(&mut self, key: u64, _back: bool) -> bool { self.guard.stand_down(); self.x.as_ref().is_some_and(|x| x.bring_to_front(key as u32)) }
    fn close(&mut self, w: &Window<El>) -> bool { self.x.as_ref().is_some_and(|x| x.close(w.key as u32)) }
    fn place(&mut self, w: &Window<El>, at: Option<Point>, size: Option<Point>) -> bool { self.x.as_ref().is_some_and(|x| x.place(w.key as u32, at, size)) }

    fn capture(&mut self, w: Option<&Window<El>>) -> Res<Picture> {
        // What XWayland has as the whole screen is black.
        if w.is_none() && wayland() { return Err("Wayland does not give out a picture of the whole screen: name an app".into()); }
        let x = match w { Some(w) => self.x_of(w.key)?, None => self.x()? };
        let Some(key) = w.map(|w| w.key as u32) else { return x.capture(None) };
        let mut p = x.capture(Some(key))?;
        // With the app's open menus on it, as a person would see it.
        let pid = x.pid(key);
        for menu in x.windows().iter().rev().filter(|m| m.popup && m.pid == pid && m.id != key && m.rect.w > 8.0) { if let Ok(m) = x.capture(Some(menu.id)) { p.paste(&m); } }
        Ok(p)
    }

    fn origin(&mut self, key: u64) -> Option<Point> { self.x.as_ref()?.origin(key as u32) }

    fn read_picture(&mut self, p: &Picture) -> Res<Vec<(String, Rect)>> {
        use std::io::Write;
        let mut child = Command::new("tesseract").args(["stdin", "stdout", "--psm", "11", "tsv"]).env("OMP_THREAD_LIMIT", "2").stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn()
            .map_err(|_| "reading text from pictures needs tesseract (package tesseract-ocr)")?;
        // Twice the size: screen text is smaller than the scans tesseract was trained on.
        let (w, h) = (p.w * 2, p.h * 2);
        let mut image = format!("P5\n{w} {h}\n255\n").into_bytes();
        for y in 0..h { for x in 0..w { let i = ((y / 2) * p.w + x / 2) * 3; image.push(((p.rgb[i] as u32 * 30 + p.rgb[i + 1] as u32 * 59 + p.rgb[i + 2] as u32 * 11) / 100) as u8); } }
        let (mut pipe, mut said) = (child.stdin.take().unwrap(), child.stdout.take().unwrap());
        std::thread::spawn(move || { let _ = pipe.write_all(&image); });
        let (tell, out) = std::sync::mpsc::channel();
        std::thread::spawn(move || { let mut out = vec![]; let _ = std::io::Read::read_to_end(&mut said, &mut out); let _ = tell.send(out); });
        // One that is stuck must not hold the agent for ever.
        let out = out.recv_timeout(Duration::from_secs(30));
        if out.is_err() { let _ = child.kill(); }
        let _ = child.wait();
        let out = out.map_err(|_| "reading text from the picture took too long")?;
        let mut lines: Vec<(String, String, Rect)> = vec![];
        for l in String::from_utf8_lossy(&out).lines().skip(1) {
            let c: Vec<&str> = l.split('\t').collect();
            if c.len() < 12 || c[0] != "5" || c[11].trim().is_empty() || c[10].parse::<f64>().unwrap_or(0.0) < 30.0 { continue; }
            let n: Vec<f64> = c[6..10].iter().map(|v| v.parse::<f64>().unwrap_or(0.0) / 2.0).collect();
            let (r, key) = (Rect { x: n[0], y: n[1], w: n[2], h: n[3] }, c[1..5].join("."));
            match lines.last_mut() {
                Some((k, s, was)) if *k == key && r.x - (was.x + was.w) < 24.0 => { *s += " "; *s += c[11]; let right = (r.x + r.w).max(was.x + was.w); let low = (r.y + r.h).max(was.y + was.h); was.y = was.y.min(r.y); was.w = right - was.x; was.h = low - was.y; }
                _ => lines.push((key, c[11].into(), r)),
            }
        }
        Ok(lines.into_iter().map(|(_, s, r)| (s, r)).collect())
    }

    fn hint(&mut self, app: &AppInfo) -> Option<String> {
        let exe = std::fs::read_link(format!("/proc/{}/exe", app.pid)).ok()?;
        chromium_based(&exe.to_string_lossy()).then(|| format!("{} keeps its elements to itself unless it was started with {SHOW_PAGES} (open does that when it is not running yet)", app.name))
    }

    /// Changes are announced over the same bus the answers come over, so silence there means the app is done, unless it is still at
    /// work: a page that is frozen by its own script is silent as well, and has not even seen what it was sent.
    fn quiet(&mut self, app: &AppInfo, ms: u64) {
        let was = self.watching;
        self.watch(true);
        self.catch_up();
        let name = self.apps.values().find(|a| a.pid == app.pid).map(|a| a.bus.clone()).unwrap_or_else(|| "".into());
        let start = Instant::now();
        let (mut last, mut worked) = (start, None::<Instant>);
        let most = Duration::from_millis(ms);
        let patience = most + if self.work.never_rests(app.pid) { Duration::ZERO } else { Duration::from_millis(3000) };
        self.work.look(app.pid);
        loop {
            self.bus.listen(Duration::from_millis(25), &name);
            if let Some(t) = self.bus.heard.get(&*name).filter(|t| **t > last) { last = *t; }
            if self.work.since() >= Duration::from_millis(20) && self.work.look(app.pid) { worked = Some(Instant::now()); }
            let (now, still) = (start.elapsed(), Duration::from_millis(24));
            let hard = worked.is_some_and(|t| t.elapsed() < still);
            if hard && now >= patience { self.work.tireless(app.pid); break; }
            if !hard && (last.elapsed() >= still || now >= most) { break; }
        }
        if !was { self.watch(false); }
    }
    fn busy(&mut self, app: &AppInfo) -> bool { !self.work.never_rests(app.pid) && self.work.now(app.pid) }

    /// Works between separate agent processes.
    fn enter(&mut self, app: &AppInfo, ms: u64) -> bool {
        let Some(turn) = lock(&app.pid.to_string(), ms) else { return false };
        self.take_back();
        self.turn = Some(turn);
        self.watch(true);
        self.guard.arm(app.pid, Duration::from_secs(30));
        self.guard.ready();
        if let Some(x) = self.x.as_mut() { if let Some(w) = x.windows().iter().find(|w| w.pid == app.pid) { x.adopt(w.id, true); self.adopted.push(w.id); } }
        true
    }
    fn leave(&mut self) {
        if let Some(x) = self.x.as_mut() {
            let spare = if self.given { None } else { x.spare() };
            if spare.is_none() { for w in self.adopted.drain(..) { x.adopt(w, false); } }
            self.adopted.clear();
            if !self.given { self.given = spare.is_some(); let lent = x.hand_over(); self.guard.give(spare, x.old(), lent); }
        }
        self.turn = None; self.guard.ease(); self.watch(false); }
}

/// How hard an app works, from the time its processes spent running, or waiting to run on a computer that is loaded. Only the
/// main thread of each counts, which is where windows and pages live.
#[derive(Default)]
struct Work { of: u32, all: Vec<u32>, found: Option<Instant>, was: Vec<(u32, u64)>, at: Option<Instant>, tireless: HashMap<u32, Instant> }
impl Work {
    fn since(&self) -> Duration { self.at.map_or(Duration::MAX, |t| t.elapsed()) }
    /// Has any of them been at it for most of the time since the last look?
    fn look(&mut self, pid: u32) -> bool {
        if self.of != pid || self.found.is_none_or(|t| t.elapsed() > Duration::from_secs(1)) {
            // The processes below it: a browser has one for every page.
            let mut all = vec![pid];
            let mut i = 0;
            while i < all.len() && all.len() < 200 {
                for t in std::fs::read_dir(format!("/proc/{}/task", all[i])).into_iter().flatten().flatten() {
                    if let Ok(kids) = std::fs::read_to_string(t.path().join("children")) { all.extend(kids.split_whitespace().filter_map(|k| k.parse::<u32>().ok())); }
                }
                i += 1;
            }
            if self.of != pid { self.was.clear(); self.at = None; }
            (self.of, self.all, self.found) = (pid, all, Some(Instant::now()));
        }
        let gone = self.since();
        let spent = |p: &u32| { let s = std::fs::read_to_string(format!("/proc/{p}/schedstat")).ok()?; let mut n = s.split_whitespace().filter_map(|n| n.parse::<u64>().ok()); Some((*p, n.next()? + n.next()?)) };
        let now: Vec<(u32, u64)> = self.all.iter().filter_map(spent).collect();
        let hard = now.iter().any(|(p, t)| self.was.iter().find(|w| w.0 == *p).is_some_and(|w| t.saturating_sub(w.1) as u128 * 2 > gone.as_nanos()));
        (self.was, self.at) = (now, Some(Instant::now()));
        hard
    }
    fn now(&mut self, pid: u32) -> bool { self.look(pid); std::thread::sleep(Duration::from_millis(24)); self.look(pid) }
    /// A game or a page full of moving things never rests: waiting for that is no use, so for a while nobody does.
    fn tireless(&mut self, pid: u32) { self.tireless.insert(pid, Instant::now()); }
    fn never_rests(&self, pid: u32) -> bool { self.tireless.get(&pid).is_some_and(|t| t.elapsed() < Duration::from_secs(20)) }
}

/// Spaces are separate: what one of them does with its front is nothing to the others.
pub fn on_this_screen(name: &str) -> String { name.to_string() + &std::env::var("DISPLAY").unwrap_or_default().replace('/', "_") }

/// A lock file: it frees itself if its owner dies. None if someone else kept it for `ms`.
pub fn lock(name: &str, ms: u64) -> Option<std::fs::File> {
    use std::os::{fd::AsRawFd, unix::fs::OpenOptionsExt};
    let dir = std::env::var("XDG_RUNTIME_DIR").unwrap_or_else(|_| std::env::temp_dir().to_string_lossy().into_owned());
    let path = format!("{dir}/cu-{}-{name}.lock", unsafe { libc::getuid() });
    let f = std::fs::OpenOptions::new().create(true).truncate(false).write(true).mode(0o600).custom_flags(libc::O_NOFOLLOW).open(path).or_else(|_| std::fs::File::open("/dev/null")).ok()?;
    let end = Instant::now() + Duration::from_millis(ms);
    while unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
        if Instant::now() > end || crate::engine::STOP.load(std::sync::atomic::Ordering::Relaxed) { return None; }
        std::thread::sleep(Duration::from_millis(1));
    }
    Some(f)
}

struct Reading { all: Vec<(Raw, bool, bool)>, links: Vec<Vec<usize>>, busy: bool, partial: bool }
impl Reading { fn web(&self, i: usize) -> bool { self.all[i].2 || matches!(self.all[i].0.role, 82 | 95) } }

impl Linux {
    /// The page an element is on; None for the browser's own buttons and for other apps.
    fn page_of(&mut self, e: &El) -> Option<El> {
        if !self.browser(e) { return None; }
        let mut at = e.clone();
        let mut last = None;
        for _ in 0..80 {
            // A page can hold others. The outermost is the one that has the window.
            let v = self.asks(&[at.call(ACCESSIBLE, "GetRole", vec![]), at.get(ACCESSIBLE, "Parent")]);
            if matches!(v[0].int(), 82 | 95) { last = Some(at.clone()); }
            let up = El::new(&v[1]);
            if up.none() || &*up.path == ROOT { break; }
            at = up;
        }
        last
    }

    fn at_work(&mut self, e: &El) -> bool { let pid = self.app_of(e).map_or(0, |a| a.pid); !self.work.never_rests(pid) && self.work.now(pid) }

    /// Firefox hangs an unfolded list on its window, beside the page. The closed one goes on showing the old choice.
    fn unfolded(&mut self, w: &Window<El>) -> Option<El> {
        let near = self.children(&w.el);
        self.look(&near).into_iter().find(|r| r.role == 11 && r.states.has(state::EXPANDED)).map(|r| r.el)
    }

    /// Choose from a list on a page without unfolding it over the user's windows, where that can be done with one change: a page
    /// takes every option that is passed on the way for a choice.
    fn choose_on_page(&mut self, w: &Window<El>, e: &El, all: &[(El, String)], option: &str, was: &str) -> Res<()> {
        let low = |s: &str| s.trim().to_lowercase();
        let pick = |all: &[(El, String)]| all.iter().position(|o| low(&o.1) == low(option)).or_else(|| all.iter().position(|o| low(&o.1).contains(&low(option))));
        // Not known for a list that says what it offers only while it is open.
        let i = pick(all);
        let mut want = i.map_or(low(option), |i| low(&all[i].1));
        let open = self.gecko(e) && self.states(e).has(state::EXPANDED);
        // One left unfolded would catch the next click.
        if low(was) == want && !open { return Ok(()); }
        let shown = |x: &mut Linux, want: &str, ms: u64| {
            let begun = Instant::now();
            loop {
                if low(&x.shown_choice(e)) == want || !x.alive(e) { return true; }
                if begun.elapsed() > Duration::from_millis(ms) && (begun.elapsed() > Duration::from_secs(4) || !x.at_work(e)) { return false; }
                std::thread::sleep(Duration::from_millis(10));
            }
        };
        // Chromium's options can be pressed as they are. Firefox marks them and tells nobody.
        if let Some(i) = i.filter(|_| !self.gecko(e)) { if self.press(&all[i].0)? && shown(self, &want, 500) { return Ok(()); } }
        if self.gecko(e) && !open && self.unfolded(w).is_some() { self.begin_input(w)?; self.key(w, "escape", Mods::default())?; } // another one's
        if !open && !self.focus(w, e) { return Err("this list does not take the keyboard: click it, then click the option".into()); }
        self.begin_input(w)?;
        // A letter goes to the next option that begins with it.
        let from = all.iter().position(|o| low(&o.1) == low(was));
        let first = want.chars().next().filter(|c| c.is_ascii_alphanumeric());
        if let (Some(from), Some(c), Some(i), None) = (from, first, i, open.then_some(())) {
            if (1..=all.len()).map(|k| (from + k) % all.len()).find(|k| low(&all[*k].1).starts_with(c)) == Some(i) {
                self.type_text(w, &c.to_string())?;
                if shown(self, &want, 500) { return Ok(()); }
            }
        }
        // Else unfold it, go there, and take it: that is one change too.
        if !open { self.key(w, "down", Mods { alt: true, ..Mods::default() })?; }
        let app = AppInfo { name: String::new(), id: String::new(), pid: self.app_of(e).map_or(0, |a| a.pid), front: false };
        for _ in 0..8 {
            self.quiet(&app, 200);
            let list = self.unfolded(w).unwrap_or_else(|| e.clone());
            let open = self.options(&list);
            if open.is_empty() { continue; }
            let Some(i) = pick(&open) else {
                self.key(w, "escape", Mods::default())?;
                return Err(format!("no option \"{option}\"; have: {}", open.iter().map(|o| o.1.as_str()).collect::<Vec<_>>().join(", ")));
            };
            want = low(&open[i].1);
            if self.walk_to(w, &list, &open[i].0)? && shown(self, &want, 700) { return Ok(()); }
            break;
        }
        self.key(w, "escape", Mods::default())?;
        Err(format!("it still shows \"{}\"", self.shown_choice(e)))
    }

    /// Boxes for a date or time: their parts are read as one value.
    fn dates(&mut self, read: &Reading, nodes: &mut [Option<Node<El>>]) {
        for i in 0..read.all.len() {
            let r = &read.all[i].0;
            let mut is = r.role == 12;
            // Firefox calls a time box a panel. What it was in the page tells it from three number boxes that stand together.
            if !is && read.all[i].2 && matches!(r.role, 39 | 85 | 99) && read.links[i].iter().filter(|c| read.all[**c].0.role == 52).count() > 1 {
                let v = self.ask(r.el.call(ACCESSIBLE, "GetAttributes", vec![])).unwrap_or(V::Null);
                is = v.list().iter().any(|a| a.at(0).str() == "text-input-type" && matches!(a.at(1).str(), "time" | "date" | "datetime-local" | "month"));
            }
            if !is { continue; }
            let parts = self.date(&r.el);
            let Some(n) = nodes[i].as_mut() else { continue };
            if parts.is_empty() { n.role = "TextField"; continue; }
            n.role = "DateField";
            n.value = crate::dates::said(&parts);
            n.focused |= read.all.iter().any(|x| x.0.states.has(state::FOCUSED) && parts.iter().any(|p| p.el == x.0.el));
            // The button beside them is of use; the parts and what stands between them are not.
            let mut below = read.links[i].clone();
            while let Some(k) = below.pop() { below.extend(&read.links[k]); if read.all[k].0.role != 43 { if let Some(n) = nodes[k].as_mut() { n.role = "Group"; n.label.clear(); n.value.clear(); n.focused = false; } } }
        }
    }

    /// Firefox collects places, texts and actions of a page only once somebody asks for them, and answers "none" until
    /// then. Ask for each kind once and wait. True if the page has to be read again.
    fn warm(&mut self, read: &Reading) -> bool {
        let bus = read.all[0].0.el.bus.clone();
        if self.warm.contains(&bus) || self.apps.get(&bus).is_none_or(|a| a.toolkit != "Gecko") { return false; }
        let page: Vec<El> = (0..read.all.len()).filter(|i| read.all[*i].2 && !matches!(read.all[*i].0.role, 82 | 95)).take(60).map(|i| read.all[i].0.el.clone()).collect();
        if page.is_empty() { return false; }
        self.warm.push(bus);
        let places = |l: &mut Linux| l.asks(&page.iter().map(|e| e.call(COMPONENT, "GetExtents", vec![Arg::U(0)])).collect::<Vec<_>>()).iter().filter(|v| rect_of(v).is_some()).count();
        let before = places(self);
        for e in &page { self.asks(&[e.call(ACTION, "GetActions", vec![]), e.call(TEXT, "GetText", vec![Arg::I(0), Arg::I(100)]), e.get(VALUE, "CurrentValue"), e.call(ACCESSIBLE, "GetRelationSet", vec![]), e.call(ACCESSIBLE, "GetAttributes", vec![]), e.call(TEXT, "GetSelection", vec![Arg::I(0)])]); }
        for _ in 0..25 { std::thread::sleep(Duration::from_millis(20)); if places(self) > before { break; } }
        true
    }

    /// The second round: values, texts and names that need more than the basics, only where they matter.
    fn details(&mut self, read: &Reading) -> Vec<Option<Node<El>>> {
        // In a menu bar this is an item that opens; on a page it is the list that hangs under a button, of the same name.
        let role = |r: &Raw, web: bool| if web && r.role == 33 { "Menu" } else { role(r) };
        let mut calls = vec![];
        let mut plan = vec![];
        let gecko = self.app_of(&read.all[0].0.el).is_some_and(|a| a.toolkit == "Gecko");
        let three = self.gtk(&read.all[0].0.el, "3");
        for (r, _, web) in &read.all {
            let kind = role(r, *web);
            let from = calls.len();
            let has = |f: &str| r.faces.iter().any(|x| x == f);
            let field = matches!(kind, "TextField" | "TextArea");
            let named = matches!(kind, "Text" | "Heading" | "Cell" | "Row") || matches!(r.role, 73 | 85 | 32 | 20 | 39);
            let text = has("Text") && (field || named && (r.name.is_empty() || kind == "Text")
                // A number box on a page can be empty, which counts as 0; what is written in it says so.
                || kind == "Stepper" && *web && has("Value"));
            // Firefox answers nothing when asked for more than there is.
            if text { calls.push(r.el.call(TEXT, "GetText", vec![Arg::I(0), Arg::I(if gecko { -1 } else { 2000 })])); }
            let number = has("Value") && matches!(kind, "Slider" | "Stepper" | "Progress");
            if number { for p in ["CurrentValue", "MinimumValue", "MaximumValue"] { calls.push(r.el.get(VALUE, p)); } }
            // GTK 3 names or describes a slider by the number beside it, with room for the longest one.
            let number_only = |s: &str| kind == "Slider" && s.trim().replace(',', ".").parse::<f64>().is_ok();
            let unnamed = (r.name.is_empty() || number_only(&r.name)) && (field || matches!(kind, "Button" | "PopUpButton" | "Slider" | "Stepper" | "CheckBox" | "Switch" | "Image" | "MenuButton" | "MenuItem" | "Link"));
            if unnamed { calls.push(r.el.call(ACCESSIBLE, "GetRelationSet", vec![])); calls.push(r.el.get(ACCESSIBLE, "Description")); calls.push(r.el.call(ACCESSIBLE, "GetAttributes", vec![])); }
            let picked = field && r.states.has(state::FOCUSED);
            if picked { calls.push(r.el.call(TEXT, "GetSelection", vec![Arg::I(0)])); }
            // GTK 3 calls a switch, and what opens and folds, a button that stays down. What it can do tells them apart.
            let kind = if three && r.role == 62 && !r.states.has(state::EXPANDABLE) && self.ask(r.el.call(ACTION, "GetName", vec![Arg::I(0)])).is_some_and(|v| v.str() == "toggle") { "Switch" } else { kind };
            plan.push((kind, from, text, number, unnamed, picked));
        }
        let said = self.asks(&calls);
        let mut lookups: Vec<(usize, El)> = vec![];
        let mut nodes = vec![];
        for (i, ((r, ..), (kind, mut at, text, number, unnamed, picked))) in read.all.iter().zip(plan).enumerate() {
            // The window of an open menu is itself a menu, not an item in one.
            let mut n = Node::new(r.el.clone(), if i == 0 && kind == "MenuItem" { "Window" } else { kind });
            let s = r.states;
            n.label = if kind == "Slider" && unnamed { String::new() } else { r.name.clone() };
            n.focused = s.has(state::FOCUSED) && kind != "Window";
            n.selected = s.has(state::SELECTED) && matches!(kind, "Row" | "Tab" | "Cell" | "MenuItem");
            n.enabled = s.has(state::SENSITIVE) || s.has(state::ENABLED);
            if s.has(state::EXPANDABLE) { n.expanded = Some(s.has(state::EXPANDED)); }
            if matches!(kind, "CheckBox" | "RadioButton" | "Switch") || (matches!(r.role, 8 | 45)) { n.check = Some(if s.has(state::INDETERMINATE) { Check::Mixed } else if s.has(state::CHECKED) || s.has(state::PRESSED) { Check::On } else { Check::Off }); }
            // A button that stays down, such as Bold.
            if kind == "Button" && r.role == 62 && !s.has(state::EXPANDABLE) && (s.has(state::CHECKED) || s.has(state::PRESSED)) { n.check = Some(Check::On); }
            if text {
                let t = said[at].str().replace('\u{fffc}', "");
                at += 1;
                if kind == "Stepper" { n.value = t.trim().into(); }
                else if matches!(kind, "TextField" | "TextArea") { n.value = if r.role == 40 { "•".repeat(t.chars().count()) } else { t } }
                else if n.label.is_empty() && !t.trim().is_empty() { n.label = t.trim().into(); if n.role == "Group" { n.role = "Text"; } }
            }
            if number {
                let v: Vec<Option<f64>> = said[at..at + 3].iter().map(V::num).collect();
                at += 3;
                if let (Some(v), false) = (v[0], text) { n.value = format!("{}", (v * 1000.0).round() / 1000.0); }
                if let (Some(lo), Some(hi)) = (v[1], v[2]) { if kind != "Progress" && hi > lo && hi < 1e9 { n.range = Some((lo, hi)); } }
            }
            if unnamed {
                let (relations, about, attributes) = (&said[at], said[at + 1].str(), &said[at + 2]);
                at += 3;
                if let Some(by) = relations.list().iter().find(|r| r.at(0).int() == 2).and_then(|r| r.at(1).list().first()) { lookups.push((i, El::new(by))); }
                let hint = attributes.list().iter().find(|a| a.at(0).str() == "placeholder-text").map_or("", |a| a.at(1).str());
                n.label = if about.is_empty() || kind == "Slider" && about.trim().replace(',', ".").parse::<f64>().is_ok() { hint.into() } else { about.into() };
            }
            if picked { let (a, b) = (said[at].at(0).int() as usize, said[at].at(1).int() as usize); if b > a { n.selection = n.value.chars().skip(a).take(b - a).collect(); } }
            nodes.push(Some(n));
        }
        // Some labels keep their words only as text (GTK 4 menus).
        let names = self.asks(&lookups.iter().flat_map(|(_, e)| [e.get(ACCESSIBLE, "Name"), e.call(TEXT, "GetText", vec![Arg::I(0), Arg::I(-1)])]).collect::<Vec<_>>());
        for ((i, _), v) in lookups.iter().zip(names.chunks(2)) {
            let name = if v[0].str().is_empty() { v[1].str() } else { v[0].str() };
            if let (false, Some(n)) = (name.is_empty(), nodes[*i].as_mut()) { n.label = name.trim_end_matches(':').into(); }
        }
        for i in 0..read.all.len() {
            if read.all[i].0.role == 11 && nodes[i].as_ref().is_some_and(|n| n.role == "PopUpButton") { let v = self.shown_choice(&read.all[i].0.el); if let Some(n) = nodes[i].as_mut() { if n.label == v { n.label.clear(); } n.value = v; } }
        }
        nodes
    }

    /// GTK 3 loses the places of a list's rows once the part they are in is scrolled, but still knows how high each is.
    fn place_in_list(&mut self, e: &El) -> Option<Rect> {
        let list = self.parent(e)?;
        if self.ask(list.call(ACCESSIBLE, "GetRole", vec![]))?.int() != 98 { return None; }
        let whole = self.ask(list.call(COMPONENT, "GetExtents", vec![Arg::U(0)])).and_then(|v| rect_of(&v))?;
        let rows = self.children(&list);
        let i = rows.iter().position(|r| r == e)?;
        let heights: Vec<f64> = self.asks(&rows.iter().map(|r| r.call(COMPONENT, "GetExtents", vec![Arg::U(0)])).collect::<Vec<_>>()).iter().map(|v| if v.list().len() == 1 { v.at(0).at(3).int() } else { v.at(3).int() } as f64).collect();
        // With headings between the rows it would be a guess.
        if (heights.iter().sum::<f64>() - whole.h).abs() > 4.0 { return None; }
        Some(Rect { x: whole.x, y: whole.y + heights[..i].iter().sum::<f64>(), w: whole.w, h: heights[i] })
    }

    /// GTK has no call for scrolling to something, but its scroll bars can be set.
    fn scroll_panes(&mut self, e: &El) -> bool {
        let (mut panes, mut up) = (vec![], self.parent(e));
        while let Some(p) = up.filter(|p| &*p.path != ROOT && panes.len() < 64) { up = self.parent(&p); panes.push(p); }
        let panes: Vec<Raw> = self.look(&panes).into_iter().filter(|r| r.role == 49).collect();
        for pane in panes {
            let Some(view) = self.rect(&pane.el) else { continue };
            let bars: Vec<El> = self.look(&pane.children).into_iter().filter(|r| r.role == 48 && r.states.has(state::SHOWING)).map(|r| r.el).collect();
            for bar in bars {
                let upright = self.rect(&bar).is_some_and(|r| r.h > r.w);
                let v = self.asks(&[bar.get(VALUE, "CurrentValue"), bar.get(VALUE, "MaximumValue")]);
                let (Some(now), Some(end)) = (v[0].num(), v[1].num()) else { continue };
                let (from, size) = if upright { (view.y, view.h) } else { (view.x, view.w) };
                let middle = |x: &mut Linux| x.rect(e).map(|r| if upright { r.center().y } else { r.center().x } - from);
                let set = |x: &mut Linux, to: f64| {
                    let was = x.rect(e);
                    let _ = x.ask(bar.call(PROPERTIES, "Set", vec![Arg::S(VALUE.into()), Arg::S("CurrentValue".into()), Arg::Var(Box::new(Arg::D(to)))]));
                    for _ in 0..20 { if x.rect(e) != was { break; } std::thread::sleep(Duration::from_millis(5)); }
                };
                let mut at = middle(self);
                // GTK 3 does not say where it is until it shows: go through from the top.
                if at.is_none() && upright {
                    let mut to = 0.0;
                    loop { set(self, to); at = middle(self); if at.is_some() || to >= end { break; } to += size * 0.7; }
                }
                let now = if at.is_some() { self.ask(bar.get(VALUE, "CurrentValue")).and_then(|v| v.num()).unwrap_or(now) } else { now };
                // Its middle right on the edge is not in view either: a click there is for what is behind the window.
                if let Some(at) = at.filter(|at| *at < 4.0 || *at > size - 4.0) { set(self, (now + at - size / 2.0).clamp(0.0, end)); }
            }
        }
        // GTK 4 gives what was made just now a place before it has found one: the real one comes with the next picture it draws.
        if self.gtk(e, "4") {
            let mut was = self.rect(e);
            for _ in 0..20 { std::thread::sleep(Duration::from_millis(20)); let now = self.rect(e); if now == was { break; } was = now; }
        }
        true
    }

    /// What a closed drop-down shows.
    fn shown_choice(&mut self, e: &El) -> String {
        let one = self.ask(e.call(SELECTION, "GetSelectedChild", vec![Arg::I(0)])).map(|v| El::new(&v)).filter(|e| !e.none());
        if let Some(name) = one.and_then(|c| self.ask(c.get(ACCESSIBLE, "Name"))).filter(|n| !n.str().is_empty()) { return name.str().into(); }
        // Newer versions of Firefox say what a closed list shows here, and nowhere else.
        if self.gecko(e) { if let Some(t) = self.attribute(e, "valuetext") { return t; } }
        let t = self.ask(e.call(TEXT, "GetText", vec![Arg::I(0), Arg::I(-1)])).map(|v| v.str().replace('\u{fffc}', "")).unwrap_or_default();
        if !t.is_empty() { return t; }
        // GTK 4 names the button inside after the choice, or shows it as a label.
        let own = self.ask(e.get(ACCESSIBLE, "Name")).map(|v| v.str().to_string()).unwrap_or_default();
        let mut wave = self.children(e);
        for _ in 0..7 {
            let raws = self.look(&wave);
            if let Some(r) = raws.iter().find(|r| matches!(r.role, 35 | 32 | 8 | 45) && r.states.has(state::SELECTED) && !r.name.is_empty()) { return r.name.clone(); }
            if let Some(r) = raws.iter().find(|r| matches!(r.role, 62 | 43) && !r.name.is_empty() && r.name != own) { return r.name.clone(); }
            if let Some(r) = raws.iter().find(|r| r.role == 29 && r.states.has(state::SHOWING) && !r.name.is_empty()) { return r.name.clone(); }
            if let Some(r) = raws.iter().find(|r| r.role == 79 && r.states.has(state::SHOWING)) { return self.text(&r.el); }
            wave = raws.into_iter().filter(|r| r.states.has(state::VISIBLE) || matches!(r.role, 33 | 31 | 98)).flat_map(|r| r.children).collect();
            if wave.is_empty() { break; }
        }
        own
    }

    /// Everything that can be picked under an element, in order.
    fn options(&mut self, e: &El) -> Vec<(El, String)> {
        let (mut out, mut wave) = (vec![], self.children(e));
        for _ in 0..8 {
            if wave.is_empty() || !out.is_empty() { break; }
            let raws = self.look(&wave);
            for r in raws.iter().filter(|r| matches!(r.role, 35 | 32 | 8 | 45 | 56 | 91)) {
                let mut name = r.name.clone();
                if name.is_empty() { name = self.text(&r.el); }
                out.push((r.el.clone(), name));
            }
            wave = raws.into_iter().filter(|r| r.role != 34).flat_map(|r| r.children).collect();
        }
        out
    }

    /// A grid whose cells are its direct children (GTK 3, Qt): only the rows in view, or all of them for a search.
    fn grid(&mut self, t: &Raw, options: &ReadOptions, partial: &mut bool) -> Option<Node<El>> {
        let e = &t.el;
        let v = self.asks(&[e.get(TABLE, "NRows"), e.get(TABLE, "NColumns"), e.call(COMPONENT, "GetExtents", vec![Arg::U(0)])]);
        let (rows, columns) = (v[0].int() as i32, (v[1].int() as i32).clamp(0, 60));
        let mut out = Node::new(e.clone(), "Table");
        out.total_rows = rows.max(0) as usize;
        if rows <= 0 || columns == 0 { return Some(out); }
        let (mut first, mut last) = (0, rows - 1);
        if options.search.is_none() && rows > 40 {
            // Which rows are at the top and the bottom edge?
            let r = rect_of(&v[2])?;
            let mut view = r;
            if let Some(p) = self.parent(e) { if let Some(o) = self.ask(p.call(COMPONENT, "GetExtents", vec![Arg::U(0)])).and_then(|v| rect_of(&v)) { let (x, y) = (r.x.max(o.x), r.y.max(o.y)); view = Rect { x, y, w: (r.x + r.w).min(o.x + o.w) - x, h: (r.y + r.h).min(o.y + o.h) - y }; } }
            let mut edges = vec![];
            for i in 0..12 { for y in [view.y + 3.0 + i as f64 * 8.0, view.y + view.h - 3.0 - i as f64 * 8.0] { edges.push(e.call(COMPONENT, "GetAccessibleAtPoint", vec![Arg::I((view.x + 6.0) as i32), Arg::I(y as i32), Arg::U(0)])); } }
            let cells: Vec<El> = self.asks(&edges).iter().map(El::new).filter(|c| !c.none() && c.path != e.path).collect();
            let at = self.asks(&cells.iter().map(|c| c.call(ACCESSIBLE, "GetIndexInParent", vec![])).collect::<Vec<_>>());
            let seen = self.asks(&at.iter().map(|i| e.call(TABLE, "GetRowAtIndex", vec![Arg::I(i.int() as i32)])).collect::<Vec<_>>());
            let seen: Vec<i32> = seen.iter().filter(|v| **v != V::Null).map(|v| v.int() as i32).filter(|r| (0..rows).contains(r)).collect();
            match (seen.iter().min(), seen.iter().max()) { (Some(a), Some(b)) => { first = *a; last = (*b).min(first + 120); } _ => last = last.min(60) }
        }
        let heads = self.asks(&(0..columns).map(|c| e.call(TABLE, "GetColumnDescription", vec![Arg::I(c)])).collect::<Vec<_>>());
        out.columns = heads.iter().map(|h| h.str().to_string()).collect();
        let started = Instant::now();
        let mut from = first;
        while from <= last {
            if started.elapsed() > Duration::from_secs(4) { *partial = true; break; }
            let to = last.min(from + 399);
            let ask: Vec<Call> = (from..=to).flat_map(|r| (0..columns).map(move |c| (r, c))).map(|(r, c)| e.call(TABLE, "GetAccessibleAt", vec![Arg::I(r), Arg::I(c)])).collect();
            let cells: Vec<El> = self.asks(&ask).iter().map(El::new).collect();
            let said = self.look(&cells);
            for (i, chunk) in said.chunks(columns as usize).enumerate() {
                let head = &chunk[0];
                let mut row = Node::new(El { grid: Some(e.path.clone()), ..head.el.clone() }, "Row");
                row.row = (from + i as i32) as usize + 1;
                row.selected = chunk.iter().any(|c| c.states.has(state::SELECTED));
                row.focused = chunk.iter().any(|c| c.states.has(state::FOCUSED));
                if chunk.iter().any(|c| c.states.has(state::EXPANDABLE)) { row.expanded = Some(chunk.iter().any(|c| c.states.has(state::EXPANDED))); }
                if let Some(q) = &options.search { if !chunk.iter().any(|c| c.name.to_lowercase().contains(q)) { continue; } }
                for c in chunk {
                    let mut cell = Node::new(c.el.clone(), "Cell");
                    if c.states.has(state::CHECKABLE) || c.role == 7 { cell.role = "CheckBox"; cell.check = Some(if c.states.has(state::CHECKED) { Check::On } else { Check::Off }); }
                    cell.label = c.name.clone();
                    // A cell made of an icon and a text keeps them in children.
                    if cell.label.is_empty() && !c.children.is_empty() { cell.label = self.look(&c.children).into_iter().map(|r| r.name).filter(|n| !n.is_empty()).collect::<Vec<_>>().join(" "); }
                    row.children.push(cell);
                }
                out.children.push(row);
            }
            from = to + 1;
        }
        Some(out)
    }
}

fn rect_of(v: &V) -> Option<Rect> {
    let r = if v.list().len() == 1 { v.at(0) } else { v };
    if r.list().len() != 4 { return None; }
    Some(Rect { x: r.at(0).int() as f64, y: r.at(1).int() as f64, w: r.at(2).int() as f64, h: r.at(3).int() as f64 }).filter(|r| r.w > 0.0 && r.h > 0.0 && r.x > -30000.0)
}

fn path_key(e: &El) -> u64 {
    use std::hash::{Hash, Hasher};
    let mut h = std::collections::hash_map::DefaultHasher::new();
    e.hash(&mut h);
    h.finish() | 1 << 63 // never the number of an X window
}

/// Find an app the way a person names it: its program, its desktop entry's name, or part of that name.
fn command_for(name: &str, document: Option<&str>) -> Option<(String, Vec<String>)> {
    let q = name.to_lowercase();
    let on_path = |p: &str| if p.contains('/') { std::path::Path::new(p).is_file() } else { std::env::var("PATH").unwrap_or_default().split(':').any(|d| std::path::Path::new(d).join(p).is_file()) };
    if on_path(name) { return Some((name.into(), document.map(String::from).into_iter().collect())); }
    let home = std::env::var("HOME").unwrap_or_default();
    let mut dirs = vec![std::env::var("XDG_DATA_HOME").unwrap_or(format!("{home}/.local/share")), format!("{home}/.local/share/flatpak/exports/share"), "/var/lib/flatpak/exports/share".into()];
    dirs.extend(std::env::var("XDG_DATA_DIRS").unwrap_or("/usr/local/share:/usr/share".into()).split(':').map(String::from));
    let mut best: Option<(u8, Vec<String>)> = None;
    for dir in dirs {
        for f in std::fs::read_dir(format!("{dir}/applications")).into_iter().flatten().flatten() {
            let path = f.path();
            let (Some(id), Ok(body)) = (path.file_stem().map(|s| s.to_string_lossy().to_lowercase()), std::fs::read_to_string(&path)) else { continue };
            let entry = body.split("\n[").next().unwrap_or("");
            let get = |k: &str| entry.lines().find_map(|l| l.strip_prefix(k)).map(str::to_string);
            let (Some(title), Some(exec)) = (get("Name="), get("Exec=")) else { continue };
            let title = title.to_lowercase();
            let rank = if title == q || id == q { 0 } else if id.rsplit('.').next() == Some(&q) { 1 } else if title.contains(&q) { 2 } else if id.contains(&q) { 3 } else { continue };
            if best.as_ref().is_none_or(|b| rank < b.0) { best = Some((rank, words(&exec))); }
        }
    }
    let mut command = best?.1;
    if command.is_empty() { return None; }
    let mut placed = false;
    command = command.into_iter().filter_map(|a| match a.as_str() { "%f" | "%F" | "%u" | "%U" => { placed = true; document.map(String::from) } a if a.starts_with('%') && a.len() == 2 => None, _ => Some(a.replace("%%", "%")) }).collect();
    if !placed { command.extend(document.map(String::from)); }
    let program = command.remove(0);
    Some((program, command))
}

/// Chrome, Edge, Brave and every Electron app: they build their element tree only when told to at the start.
const SHOW_PAGES: &str = "--force-renderer-accessibility";
fn chromium_based(program: &str) -> bool {
    let path = if program.contains('/') { Some(program.into()) } else { std::env::var("PATH").unwrap_or_default().split(':').map(|d| std::path::Path::new(d).join(program)).find(|p| p.is_file()) };
    let Some(path) = path.and_then(|p| std::fs::canonicalize(p).ok()) else { return false };
    // The command may be a script beside the program, one folder below it, or in /usr/bin with the program in /usr/lib.
    let named = path.file_name().map(|n| std::path::Path::new("/usr/lib").join(n));
    path.ancestors().skip(1).take(2).map(|p| p.to_path_buf()).chain(named).any(|d| d.join("icudtl.dat").is_file() && (d.join("v8_context_snapshot.bin").is_file() || d.join("snapshot_blob.bin").is_file()))
}

/// Split a command line the way desktop entries are written: spaces separate, quotes group, backslash escapes.
fn words(s: &str) -> Vec<String> {
    let (mut out, mut now, mut quoted, mut any) = (vec![], String::new(), false, false);
    let mut chars = s.chars();
    while let Some(c) = chars.next() {
        match c { '"' => { quoted = !quoted; any = true; } '\\' => now.extend(chars.next()), ' ' if !quoted => { if any || !now.is_empty() { out.push(std::mem::take(&mut now)); any = false; } } c => now.push(c) }
    }
    if any || !now.is_empty() { out.push(now); }
    out
}

#[cfg(test)]
mod tests {
    #[test]
    fn desktop_entry_commands_split_like_a_shell_would() {
        assert_eq!(super::words(r#"env A=1 "/opt/My App/run" --x %U"#), ["env", "A=1", "/opt/My App/run", "--x", "%U"]);
    }
}
