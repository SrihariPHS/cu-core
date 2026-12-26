//! The X11 half: windows, pictures and input. Each agent gets its own pointer and keyboard (X calls this MPX), so its
//! clicks and keys never touch the user's, and several agents can type in different windows at the same moment.
use crate::guard::Rest;
use crate::stay::Stay;
use crate::platform::{Mods, Mouse, Picture, Point, Rect, Res};
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::io::{Read, Write};
use std::time::{Duration, Instant};
use x11rb::connection::Connection;
use x11rb::protocol::composite::{ConnectionExt as _, Redirect};
use x11rb::protocol::res::{self, ConnectionExt as _};
use x11rb::protocol::xinput::{self, ConnectionExt as _, HierarchyChange, HierarchyChangeData, HierarchyChangeDataAddMaster, HierarchyChangeDataRemoveMaster};
use x11rb::protocol::xkb::ConnectionExt as _;
use x11rb::protocol::xproto::{AtomEnum, ChangeWindowAttributesAux, ClientMessageEvent, CloseDown, ConfigureWindowAux, ConnectionExt as _, CreateWindowAux, EventMask, FocusInEvent, GetPropertyReply, ImageFormat, InputFocus, MapState, ModMask, NotifyDetail, NotifyMode, PropMode, StackMode, Window, WindowClass,
    BUTTON_PRESS_EVENT, BUTTON_RELEASE_EVENT, FOCUS_IN_EVENT, KEY_PRESS_EVENT, KEY_RELEASE_EVENT, MOTION_NOTIFY_EVENT};
use x11rb::protocol::xtest::ConnectionExt as _;
use x11rb::protocol::Event;
use x11rb::rust_connection::RustConnection;
use x11rb::wrapper::ConnectionExt as _;

x11rb::atom_manager! {
    pub Atoms: AtomsCookie { _NET_CLIENT_LIST_STACKING, _NET_CLIENT_LIST, _NET_ACTIVE_WINDOW, _NET_WM_PID, _NET_WM_NAME, _NET_CLOSE_WINDOW, _NET_WM_STATE, _NET_WM_STATE_MODAL, _NET_WM_WINDOW_TYPE, _NET_WM_WINDOW_TYPE_TOOLTIP, _NET_SUPPORTING_WM_CHECK,
        _GTK_FRAME_EXTENTS, UTF8_STRING, WM_PROTOCOLS, WM_DELETE_WINDOW, _NET_WM_PING, _CU_CORE_PARKED, _CU_CORE_POINTER, _CU_CORE_BEEN, _GTK_THEME_VARIANT, INPUTCLIENT, _CU_CORE_FRONT, _NET_SUPPORTED, _NET_REQUEST_FRAME_EXTENTS, _NET_FRAME_EXTENTS, }
}

#[derive(Clone, Debug)]
pub struct XWindow { pub id: u32, pub pid: u32, pub title: String, pub class: String, pub rect: Rect, pub popup: bool, pub active: bool, pub modal: bool }

struct Device { pointer: u16, keyboard: u16, keys: u16, own: bool, name: String }
/// A pointer and its keyboard, by number and name: numbers are used again.
pub type Pair = (u16, String);

pub struct X {
    c: RustConnection, root: Window, atoms: Atoms, user_keyboard: u16, user_pointer: u16, device: Option<Device>, rest: Window, behind: Window, adopted: Vec<Window>, pings: u32, redirected: HashSet<u32>,
    keys: HashMap<u32, (u8, bool)>, spare: Vec<u8>, borrowed: HashSet<u8>, per_key: u8, next_spare: usize,
    old: Vec<Pair>, going: Vec<Pair>, spot: Window, left: HashMap<u32, Vec<Window>>, asked: u32, rounds: u8, looked: Instant, retry: Instant, tried: Instant, seen: RefCell<HashMap<u32, Instant>>, changes: u8, helper: bool, typed: Instant, calm: (u8, Instant), still: Vec<(u16, u32)>, been: HashSet<(u16, u32)>,
}

fn x<T, E: std::fmt::Display>(r: Result<T, E>) -> Res<T> { r.map_err(|e| format!("X11: {e}")) }

// Only requests to the server while it is ours. Apps cannot answer until we let go.
struct Grab<'a>(&'a RustConnection);
impl Drop for Grab<'_> {
    fn drop(&mut self) { let _ = self.0.ungrab_server(); let _ = self.0.flush(); }
}

impl X {
    fn grab(&self) -> Option<Grab<'_>> {
        let request = self.c.grab_server().ok()?;
        let guard = Grab(&self.c);
        request.check().ok()?;
        Some(guard)
    }

    pub fn connect() -> Res<X> {
        let (c, n) = x(x11rb::connect(None))?;
        let root = c.setup().roots[n].root;
        let atoms = x(x(Atoms::new(&c))?.reply())?;
        let _ = c.composite_query_version(0, 4).map(|r| r.reply());
        let _ = c.xinput_xi_query_version(2, 3).map(|r| r.reply());
        let _ = c.res_query_version(1, 2).map(|r| r.reply());
        let devices = c.xinput_xi_query_device(xinput::Device::ALL).ok().and_then(|r| r.reply().ok()).map(|r| r.infos).unwrap_or_default();
        let user_pointer = devices.iter().find(|d| d.type_ == xinput::DeviceType::MASTER_POINTER && !d.name.starts_with(b"cu ")).map_or(2, |d| d.deviceid);
        let user_keyboard = devices.iter().find(|d| d.type_ == xinput::DeviceType::MASTER_KEYBOARD && !d.name.starts_with(b"cu ")).map_or(3, |d| d.deviceid);
        let _ = c.xkb_use_extension(1, 0).map(|r| r.reply());
        Ok(X { c, root, atoms, user_keyboard, user_pointer, device: None, rest: 0, behind: 0, adopted: vec![], pings: 0, redirected: HashSet::new(), keys: HashMap::new(), spare: vec![], borrowed: HashSet::new(), per_key: 0, next_spare: std::process::id() as usize * 7,
            old: vec![], going: vec![], spot: 0, left: HashMap::new(), asked: 0, rounds: 0, looked: Instant::now(), retry: Instant::now(), tried: Instant::now() - Duration::from_secs(1), seen: Default::default(), changes: 0, helper: false, typed: Instant::now(), calm: (0, Instant::now()), still: vec![], been: HashSet::new() })
    }

    fn words(&self, w: u32, atom: u32) -> Vec<u32> {
        self.c.get_property(false, w, atom, AtomEnum::ANY, 0, 4096).ok().and_then(|r| r.reply().ok()).and_then(|r| r.value32().map(|v| v.collect())).unwrap_or_default()
    }

    /// Exactly where the user's keyboard points (0 and 1: nowhere in particular).
    pub fn keyboard_at(&self) -> u32 { self.c.xinput_xi_get_focus(self.user_keyboard).ok().and_then(|r| r.reply().ok()).map_or(0, |r| r.focus) }

    /// Every top window there is, shown or not.
    pub fn all(&self) -> Vec<u32> { self.c.query_tree(self.root).ok().and_then(|r| r.reply().ok()).map(|r| r.children).unwrap_or_default() }

    pub fn shown(&self, w: u32) -> bool { self.c.get_window_attributes(w).ok().and_then(|r| r.reply().ok()).is_some_and(|a| a.map_state == MapState::VIEWABLE) }

    /// The process a window belongs to, asking its parents if it does not say.
    pub fn pid(&self, mut w: u32) -> u32 {
        while w > 1 && w != self.root {
            if let Some(p) = self.words(w, self.atoms._NET_WM_PID).first() { return *p; }
            w = self.c.query_tree(w).ok().and_then(|r| r.reply().ok()).map_or(0, |t| t.parent);
        }
        0
    }

    /// Hear about the user's own clicks and keys (that they happened, not what they were).
    pub fn watch_user(&self) {
        let mask = xinput::EventMask { deviceid: xinput::Device::ALL_MASTER.into(), mask: vec![xinput::XIEventMask::RAW_BUTTON_PRESS | xinput::XIEventMask::RAW_KEY_PRESS | xinput::XIEventMask::RAW_KEY_RELEASE] };
        let _ = self.c.xinput_xi_select_events(self.root, &[mask]);
        let _ = self.c.sync();
    }
    /// Is the user holding a button or a key like Alt? The window manager may be moving a window or switching between them for the user.
    pub fn user_holds(&self) -> bool {
        self.c.xinput_xi_query_pointer(self.root, self.user_pointer).ok().and_then(|r| r.reply().ok()).is_some_and(|r| r.buttons.iter().any(|b| *b != 0) || r.mods.base & u32::from(u16::from(ModMask::M1 | ModMask::M4 | ModMask::CONTROL)) != 0)
    }
    /// Has the user done anything since the last call that could move their keyboard to another window?
    pub fn user_acted(&mut self) -> bool {
        let mut acted = false;
        while let Ok(Some(e)) = self.c.poll_for_event() {
            if is_key(&e) { self.typed = Instant::now(); }
            match e {
                Event::XinputRawButtonPress(e) => acted |= e.deviceid == self.user_pointer,
                Event::XinputRawKeyPress(e) if e.deviceid == self.user_keyboard => {
                    let mods = self.c.xinput_xi_query_pointer(self.root, self.user_pointer).ok().and_then(|r| r.reply().ok()).map_or(0, |r| r.mods.effective);
                    acted |= mods & u32::from(u16::from(ModMask::M1 | ModMask::M4 | ModMask::CONTROL)) != 0;
                }
                Event::ClientMessage(m) => self.answered(&m),
                _ => {}
            }
        }
        acted
    }

    /// Return the user's keyboard to `user`. A window that just appeared is also tucked in behind theirs.
    pub fn give_back(&self, user: u32, taker: u32, new: bool) {
        let _ = self.c.xinput_xi_set_focus(user, x11rb::CURRENT_TIME, self.user_keyboard);
        self.keep_back(user, taker, new);
    }
    pub fn keep_back(&self, user: u32, taker: u32, new: bool) {
        if !new { self.remind_manager(); let _ = self.c.sync(); return; }
        let (theirs, taker) = (self.top(user), self.top(taker));
        let _ = self.c.change_window_attributes(taker, &ChangeWindowAttributesAux::new().override_redirect(1));
        let _ = self.c.configure_window(taker, &ConfigureWindowAux::new().sibling(theirs).stack_mode(StackMode::BELOW));
        let _ = self.c.change_window_attributes(taker, &ChangeWindowAttributesAux::new().override_redirect(0));
        self.remind_manager();
        let _ = self.c.sync();
    }

    /// The window with the user's keyboard. Not what the window manager says: it also counts windows agents type in.
    pub fn active(&self) -> u32 { self.window_of(self.keyboard_at()) }
    /// The app's window that has or is `w`; 0 for nothing, the desktop and the window manager's own hidden windows.
    pub fn window_of(&self, mut w: u32) -> u32 {
        let managed = self.words(self.root, self.atoms._NET_CLIENT_LIST);
        // Toolkits put the focus on a helper window inside their own.
        while w > 1 && w != self.root {
            if managed.contains(&w) { return w; }
            let Some(t) = self.c.query_tree(w).ok().and_then(|r| r.reply().ok()) else { break };
            if managed.is_empty() && t.parent == self.root { return w; }
            w = t.parent;
        }
        0
    }

    /// Every window that belongs to an app, topmost first, asked in one round trip per question.
    pub fn windows(&self) -> Vec<XWindow> {
        let tops = self.c.query_tree(self.root).ok().and_then(|r| r.reply().ok()).map(|r| r.children).unwrap_or_default();
        let mut managed = self.words(self.root, self.atoms._NET_CLIENT_LIST_STACKING);
        if managed.is_empty() { managed = self.words(self.root, self.atoms._NET_CLIENT_LIST); }
        let bare = managed.is_empty(); // no window manager: every top window with a class is an app window
        let known: HashSet<u32> = managed.iter().copied().collect();
        let all: Vec<u32> = managed.iter().copied().chain(tops.into_iter().filter(|w| !known.contains(w))).collect();
        let active = self.active();
        let a = &self.atoms;
        let asked: Vec<_> = all.iter().map(|&w| (w,
            self.c.get_window_attributes(w), self.c.get_geometry(w), self.c.translate_coordinates(w, self.root, 0, 0),
            self.c.get_property(false, w, a._NET_WM_PID, AtomEnum::CARDINAL, 0, 1), self.c.get_property(false, w, a._NET_WM_NAME, a.UTF8_STRING, 0, 256),
            self.c.get_property(false, w, AtomEnum::WM_NAME, AtomEnum::ANY, 0, 256), self.c.get_property(false, w, AtomEnum::WM_CLASS, AtomEnum::STRING, 0, 256),
            self.c.get_property(false, w, a._NET_WM_STATE, AtomEnum::ATOM, 0, 32), self.c.get_property(false, w, a._NET_WM_WINDOW_TYPE, AtomEnum::ATOM, 0, 8))).collect();
        let mut out = vec![];
        for (id, attributes, geometry, origin, pid, name, old_name, class, state, kind) in asked {
            let (Some(at), Some(g), Some(o)) = (attributes.ok().and_then(|r| r.reply().ok()), geometry.ok().and_then(|r| r.reply().ok()), origin.ok().and_then(|r| r.reply().ok())) else { continue };
            let bytes = |r: Result<x11rb::cookie::Cookie<'_, _, GetPropertyReply>, _>| r.ok().and_then(|r| r.reply().ok()).map(|r| r.value).unwrap_or_default();
            let pid = pid.ok().and_then(|r| r.reply().ok()).and_then(|r| r.value32().and_then(|mut v| v.next())).unwrap_or(0);
            let (name, old_name, class) = (bytes(name), bytes(old_name), bytes(class));
            let states: Vec<u32> = state.ok().and_then(|r| r.reply().ok()).and_then(|r| r.value32().map(|v| v.collect())).unwrap_or_default();
            let ours = known.contains(&id) || (bare && !at.override_redirect && !class.is_empty());
            if at.map_state != MapState::VIEWABLE && !ours { continue; }
            if !ours && !(at.override_redirect && pid != 0) { continue; }
            // The hint that shows up under a resting pointer is no window to work in.
            if kind.ok().and_then(|r| r.reply().ok()).and_then(|r| r.value32().map(|mut v| v.any(|k| k == a._NET_WM_WINDOW_TYPE_TOOLTIP))).unwrap_or(false) { continue; }
            if bare && ours && at.map_state != MapState::VIEWABLE { continue; }
            let title = String::from_utf8_lossy(if name.is_empty() { &old_name } else { &name }).into_owned();
            let class = class.split(|b| *b == 0).nth(1).map(|c| String::from_utf8_lossy(c).into_owned()).unwrap_or_default();
            out.push(XWindow { id, pid, title, class, rect: Rect { x: o.dst_x as f64, y: o.dst_y as f64, w: g.width as f64, h: g.height as f64 }, popup: !ours, active: id == active,
                modal: states.contains(&a._NET_WM_STATE_MODAL) });
        }
        out.reverse();
        out
    }

    /// The child of the root that holds this window (the window manager's frame, or the window itself).
    pub fn top(&self, w: u32) -> u32 {
        let mut now = w;
        while let Some(t) = self.c.query_tree(now).ok().and_then(|r| r.reply().ok()) { if t.parent == self.root || t.parent == 0 { break; } now = t.parent; }
        now
    }

    // ---- pictures

    pub fn capture(&mut self, w: Option<u32>) -> Res<Picture> {
        let Some(w) = w else {
            let g = x(x(self.c.get_geometry(self.root))?.reply())?;
            return self.pixels(self.root, g.width, g.height, g.depth, Point::default());
        };
        let top = self.top(w);
        // Redirected windows keep all their pixels, so covered ones can be read too. A compositor does this already.
        if self.redirected.insert(top) {
            x(self.c.composite_redirect_window(top, Redirect::AUTOMATIC))?;
            let _ = self.c.sync();
            std::thread::sleep(Duration::from_millis(60)); // the app redraws what was covered
        }
        let g = x(x(self.c.get_geometry(top))?.reply())?;
        let pixmap = x(self.c.generate_id())?;
        let named = self.c.composite_name_window_pixmap(top, pixmap).map(|r| r.check().is_ok()).unwrap_or(false);
        let origin = Point { x: g.x as f64 + g.border_width as f64, y: g.y as f64 + g.border_width as f64 };
        let r = self.pixels(if named { pixmap } else { top }, g.width, g.height, g.depth, origin);
        if named { let _ = self.c.free_pixmap(pixmap); }
        r.map_err(|_| "this window cannot be photographed (it may be minimized)".into())
    }

    pub fn origin(&self, w: u32) -> Option<Point> {
        let g = self.c.get_geometry(self.top(w)).ok()?.reply().ok()?;
        Some(Point { x: g.x as f64 + g.border_width as f64, y: g.y as f64 + g.border_width as f64 })
    }

    fn pixels(&self, d: u32, w: u16, h: u16, depth: u8, origin: Point) -> Res<Picture> {
        let image = x(x(self.c.get_image(ImageFormat::Z_PIXMAP, d, 0, 0, w, h, !0))?.reply())?;
        if !matches!(depth, 24 | 32) || image.data.len() < w as usize * h as usize * 4 { return Err(format!("unsupported screen depth {depth}")); }
        let rgb = image.data.chunks_exact(4).flat_map(|p| [p[2], p[1], p[0]]).collect();
        Ok(Picture { w: w as usize, h: h as usize, rgb, origin })
    }

    // ---- input

    /// Our own pointer and keyboard, made on first use. Where the server refuses, the shared ones are used.
    fn device(&mut self) -> Res<(u16, u16)> {
        if let Some(d) = &self.device { return Ok((d.pointer, d.keyboard)); }
        self.tidy_up(|pid| !std::path::Path::new(&format!("/proc/{pid}")).exists());
        let d = match self.quiet_moment(Duration::from_secs(5), false).and_then(|_grab| self.make("")) {
            Some(d) => {
                // From here on our XTEST events come from these devices.
                x(x(self.c.xinput_xi_set_client_pointer(x11rb::NONE, d.pointer))?.check())?;
                d
            }
            // The user's own keyboard and pointer would do instead, but only where there is no user.
            _ if std::env::var_os("CU_SPACE").is_none() => return Err("this screen does not let me have a keyboard and pointer of my own, and I will not take the user's: run on a private screen instead (cu --space ...). Buttons, menus and fields that can be used without them still work".into()),
            _ => {
                let infos = self.devices();
                let master = |t| infos.iter().find(|d| d.type_ == t).map(|d| d.deviceid);
                let keyboard = master(xinput::DeviceType::MASTER_KEYBOARD).unwrap_or(3);
                Device { pointer: master(xinput::DeviceType::MASTER_POINTER).unwrap_or(2), keyboard, keys: keyboard, own: false, name: String::new() }
            }
        };
        let ids = (d.pointer, d.keyboard);
        self.been.clear(); // numbers are used again
        self.device = Some(d);
        self.read_keys()?;
        Ok(ids)
    }

    fn devices(&self) -> Vec<xinput::XIDeviceInfo> { self.c.xinput_xi_query_device(xinput::Device::ALL).ok().and_then(|r| r.reply().ok()).map(|r| r.infos).unwrap_or_default() }

    /// The pointers of agents that are gone are to be taken away.
    fn tidy_up(&mut self, gone: impl Fn(u32) -> bool) {
        let left: Vec<Pair> = self.devices().iter().filter(|d| d.type_ == xinput::DeviceType::MASTER_POINTER).filter_map(|d| {
            let name = String::from_utf8_lossy(&d.name).into_owned();
            let pid = name.strip_prefix("cu ")?.split(' ').next()?.parse().ok()?;
            if !gone(pid) { return None; }
            // A name alone, even with the pid of a dead agent, does not make a pointer ours.
            let mark = self.c.xinput_xi_get_property(d.deviceid, false, self.atoms._CU_CORE_POINTER, AtomEnum::STRING.into(), 0, 32).ok()?.reply().ok()?;
            (mark.bytes_after == 0 && matches!(mark.items, xinput::XIGetPropertyItems::Data8(v) if v == d.name)).then_some((d.deviceid, name))
        }).filter(|d| !self.old.contains(d)).collect();
        // The window manager may have been left with one of them. It may also be with that of an agent at work, and stays there then.
        let uses = self.words(self.root, self.atoms._NET_SUPPORTING_WM_CHECK).first().and_then(|w| self.c.xinput_xi_get_client_pointer(*w).ok()?.reply().ok()).map(|r| r.deviceid);
        if left.iter().any(|(id, _)| Some(*id) == uses) { self.call_manager_back(); }
        self.old.extend(left);
    }

    /// GTK 4 asks which pointers there are as it starts, and only then to hear of new ones. One that is made in between it never learns
    /// of, and it ends with an error once that one comes over a window of its. Is any app at that point now, whoever started it? The
    /// server knows who has asked to hear of anything. To be called with the server grabbed, or the answer is old news.
    /// `going`: one is to be taken away. An app that has no window yet cannot be asked if it has read that, so it counts as well.
    fn starting(&self, going: bool) -> bool {
        let all = res::ClientIdSpec { client: 0, mask: res::ClientIdMask::LOCAL_CLIENT_PID };
        let ids = self.c.res_query_client_ids(&[all]).ok().and_then(|r| r.reply().ok()).map(|r| r.ids).unwrap_or_default();
        let asked: Vec<_> = ids.iter().filter_map(|i| Some((i.spec.client, *i.value.first()?, self.c.res_query_client_resources(i.spec.client).ok()?))).collect();
        let shown: HashSet<u32> = if going { self.words(self.root, self.atoms._NET_CLIENT_LIST).into_iter().map(|w| self.connection(w)).collect() } else { HashSet::new() };
        let mut seen = self.seen.borrow_mut();
        let now: HashMap<u32, Instant> = asked.into_iter().filter_map(|(client, pid, has)| {
            let hears = has.reply().ok()?.types.iter().any(|t| t.resource_type == self.atoms.INPUTCLIENT);
            if hears && (!going || shown.contains(&self.connection(client)) || crate::guard::age(pid).is_none_or(|s| s > 10.0)) { return None; }
            if let Some(since) = seen.get(&client) { return Some((client, *since)); }
            std::fs::read_to_string(format!("/proc/{pid}/maps")).is_ok_and(|m| m.contains("/libgtk-4.")).then(|| (client, Instant::now()))
        }).collect();
        *seen = now;
        // It takes milliseconds. One that is not done after seconds uses the server for something else.
        seen.values().any(|t| t.elapsed() < Duration::from_secs(3))
    }
    /// The server for ourselves, at a time when no app is at that point. None if that does not come within `wait`.
    fn quiet_moment(&self, wait: Duration, going: bool) -> Option<Grab<'_>> {
        let end = Instant::now() + wait;
        loop {
            let grab = self.grab()?;
            if !self.starting(going) { return Some(grab); }
            drop(grab);
            if Instant::now() >= end { return None; }
            std::thread::sleep(Duration::from_millis(4));
        }
    }

    /// Only in a `quiet_moment`.
    fn make(&self, kind: &str) -> Option<Device> {
        outlive();
        // Device numbers and pids both get reused. Keep this name unique until the guard has finished.
        let mut tag = [0; 16];
        std::fs::File::open("/dev/urandom").ok()?.read_exact(&mut tag).ok()?;
        let name = format!("cu {} {kind}{:032x}", std::process::id(), u128::from_ne_bytes(tag));
        let add = HierarchyChange { len: 2 + name.len().div_ceil(4) as u16, data: HierarchyChangeData::AddMaster(HierarchyChangeDataAddMaster { send_core: true, enable: true, name: name.as_bytes().to_vec() }) };
        let made = self.c.xinput_xi_change_hierarchy(&[add]).map(|r| r.check().is_ok()).unwrap_or(false);
        let find = |infos: &[xinput::XIDeviceInfo], suffix: &str| infos.iter().find(|d| d.name == format!("{name} {suffix}").into_bytes()).map(|d| d.deviceid);
        let infos = self.devices();
        let (pointer, keyboard) = (find(&infos, "pointer").filter(|_| made)?, find(&infos, "keyboard")?);
        let full = format!("{name} pointer");
        // Only an orphan collector needs the property. If the server refuses it, the creating agent can still retire its own pair.
        let mark = xinput::XIChangePropertyAux::Data8(full.as_bytes().to_vec());
        let _ = self.c.xinput_xi_change_property(pointer, PropMode::REPLACE, self.atoms._CU_CORE_POINTER, AtomEnum::STRING.into(), full.len() as u32, &mark).map(|r| r.check());
        Some(Device { pointer, keyboard, keys: find(&infos, "XTEST keyboard").unwrap_or(keyboard), own: true, name: full })
    }

    // A window manager gives "the" keyboard to a new window when its app insists, and to another one when a window closes. Which
    // keyboard that is depends on the pointer the manager is assigned. While an agent acts it is one that nobody uses, so that
    // the user's stays where it is, and ours too.
    fn manager_uses(&self, pointer: u16) {
        if let Some(w) = self.words(self.root, self.atoms._NET_SUPPORTING_WM_CHECK).first() { let _ = self.c.xinput_xi_set_client_pointer(*w, pointer).map(|r| r.check()); }
    }
    /// Give the manager the idle one, made on first use. False if there is none to be had.
    pub fn send_manager_away(&mut self) -> bool {
        if self.device.is_none() {
            // Asked for again and again until it is there.
            if self.tried.elapsed() < Duration::from_millis(15) { return false; }
            self.tried = Instant::now();
            // A new keyboard's focus is on whatever lies under its pointer. The server then takes that window for one that has the focus
            // already and does not tell it when it really gets it, and Chromium drops the keys that follow. And a window manager that hears of
            // it looks for a window to focus, with the user's keyboard as long as that is the one it uses. So nobody hears of it in between.
            let Some(rest) = self.resting() else { return false };
            let Some(grab) = self.quiet_moment(Duration::ZERO, false) else { return false };
            let Some(d) = self.make("idle ") else { return false };
            let _ = self.c.xinput_xi_set_focus(rest, x11rb::CURRENT_TIME, d.keyboard).map(|r| r.check());
            self.manager_uses(d.pointer);
            drop(grab);
            self.device = Some(d);
        }
        let Some(d) = &self.device else { return false };
        self.manager_uses(d.pointer);
        true
    }
    /// Not while it is at work: it finds nothing focused with the idle keyboard, and would focus something with the user's a moment later.
    pub fn call_manager_back(&self) { self.manager_done(); self.manager_uses(self.user_pointer); }
    /// Wait until the window manager has dealt with all it was told so far. It answers this question in the order of what it is told.
    fn manager_done(&self) {
        if !self.words(self.root, self.atoms._NET_SUPPORTED).contains(&self.atoms._NET_REQUEST_FRAME_EXTENTS) { return; }
        let Ok(w) = self.c.generate_id() else { return };
        let _ = self.c.create_window(0, w, self.root, -10, -10, 1, 1, 0, WindowClass::INPUT_ONLY, x11rb::COPY_FROM_PARENT, &CreateWindowAux::new().override_redirect(1));
        self.ask_manager(w, self.atoms._NET_REQUEST_FRAME_EXTENTS, [0; 5]);
        let end = Instant::now() + Duration::from_millis(200);
        while self.words(w, self.atoms._NET_FRAME_EXTENTS).is_empty() && Instant::now() < end { std::thread::sleep(Duration::from_micros(300)); }
        let _ = self.c.destroy_window(w);
    }
    /// The window the manager has given its idle keyboard to.
    pub fn manager_at(&self) -> u32 { self.device.as_ref().and_then(|d| self.c.xinput_xi_get_focus(d.keyboard).ok()?.reply().ok()).map_or(0, |r| r.focus) }
    pub fn give_user(&self, w: u32) { let _ = self.c.xinput_xi_set_focus(w, x11rb::CURRENT_TIME, self.user_keyboard); let _ = self.c.sync(); }

    // ---- taking pointers away
    //
    // While we have a keyboard, Chromium does not hear the user's: it listens to the one made last. So ours go soon after an act.
    // But GTK ends with an error when it reads that a pointer came or went over one of its windows and there is no such pointer any
    // more. So ours is first put where no app is, then every app is asked for a sign of life, which it gives in the order of what
    // it is told, and only when all have answered it is taken away. If one does not, because it hangs, the pointer stays that long.

    /// Our pointer, if it can be done without from now on. Nothing may have been left open with it.
    pub fn spare(&self) -> Option<Pair> { self.device.as_ref().filter(|d| d.own).map(|d| (d.pointer, d.name.clone())) }
    /// Pointers that nobody uses any more.
    pub fn old(&mut self) -> &mut Vec<Pair> { &mut self.old }
    /// It has been taken away.
    pub fn forget(&mut self) { self.device = None; }

    /// Go on with taking away `free`, the old ones and the idle one of the window manager. True when we can sleep until the next act.
    pub fn part(&mut self, free: &mut Option<Pair>) -> bool {
        if self.rounds == 0 {
            if free.is_some() || !self.old.is_empty() || self.device.is_some() {
                self.going.append(&mut self.old);
                self.going.extend(free.take());
                self.going.extend(self.spare());
                self.device = None;
                self.changes = 0;
            }
            if self.going.is_empty() { return true; }
            if Instant::now() < self.retry { return false; }
            if !self.park() { return self.try_later(); }
            self.rounds = 3;
            self.ask_all();
        }
        if self.waiting() { return false; }
        // GTK answers when it reads the question, and has yet to do what it has read before. It reads on when that is done.
        self.rounds -= 1;
        if self.rounds == 2 { self.still = self.pointed(); }
        if self.rounds > 0 { self.ask_all(); return false; }
        if !self.remove() { return self.try_later(); }
        self.old.is_empty() && free.is_none() && self.device.is_none()
    }

    /// How long the guard may sleep: a desktop that does not settle is tried again every few seconds.
    pub fn nap(&self) -> Duration { if self.rounds == 0 { self.retry.saturating_duration_since(Instant::now()).clamp(Duration::from_millis(5), Duration::from_millis(200)) } else { Duration::from_millis(5) } }
    fn try_later(&mut self) -> bool {
        self.retry = Instant::now() + Duration::from_millis(50 << self.changes);
        self.changes = (self.changes + 1).min(6);
        false
    }

    fn park(&mut self) -> bool {
        let Some(rest) = self.resting() else { return false };
        if self.spot == 0 {
            let Ok(spot) = self.c.generate_id() else { return false };
            // At the edge, but in no corner: those may do something for the user.
            let x = self.c.get_geometry(self.root).ok().and_then(|r| r.reply().ok()).map_or(0, |g| g.width / 3) as i16;
            let made = self.c.create_window(0, spot, self.root, x, 0, 1, 1, 0, WindowClass::INPUT_ONLY, x11rb::COPY_FROM_PARENT, &CreateWindowAux::new().override_redirect(1));
            if !made.is_ok_and(|r| r.check().is_ok()) { return false; }
            let _ = self.c.configure_window(spot, &ConfigureWindowAux::new().stack_mode(StackMode::ABOVE));
            let _ = self.c.map_window(spot);
            self.spot = spot;
        }
        let Some(_grab) = self.grab() else { return false };
        for d in self.devices().iter().filter(|d| self.going.iter().any(|g| is(d, g))) {
            self.say_goodbye(d.deviceid);
            let _ = self.c.xinput_xi_warp_pointer(x11rb::NONE, self.spot, 0, 0, 0, 0, 0, 0, d.deviceid);
            let _ = self.c.xinput_xi_set_focus(rest, x11rb::CURRENT_TIME, d.attachment);
        }
        true
    }

    /// When a popup of GTK 4 closes under our pointer and another app's window lies there, nobody tells GTK that the pointer has left. It goes
    /// on asking where it is after we have taken it away, and ends. One more visit to the window itself, and it hears of the end of that.
    /// Only while the server is ours.
    fn say_goodbye(&self, pointer: u16) {
        let been = self.c.xinput_xi_get_property(pointer, true, self.atoms._CU_CORE_BEEN, AtomEnum::WINDOW.into(), 0, 256).ok().and_then(|r| r.reply().ok());
        let Some(xinput::XIGetPropertyItems::Data32(windows)) = been.map(|b| b.items) else { return };
        for w in windows {
            let edge = self.words(w, self.atoms._GTK_FRAME_EXTENTS);
            let (dx, dy) = (edge.first().map_or(1, |l| l + 1) as i32, edge.get(2).map_or(1, |t| t + 1) as i32);
            // It may have been closed.
            let Some(at) = self.c.translate_coordinates(w, self.root, dx as i16, dy as i16).ok().and_then(|r| r.reply().ok()) else { continue };
            let top = self.top(w);
            let covered = self.over(&[top], Point { x: at.dst_x as f64, y: at.dst_y as f64 });
            let above = if covered { self.lift(top).ok().flatten() } else { None };
            let _ = self.c.xinput_xi_warp_pointer(x11rb::NONE, w, 0, 0, 0, 0, dx << 16, dy << 16, pointer);
            let _ = self.c.sync();
            if covered { let _ = self.lower(top, above); }
        }
    }
    /// Leave word of it with the pointer itself: whoever takes it away may be another process.
    fn been_to(&mut self, w: u32) {
        let Some(pointer) = self.device.as_ref().filter(|d| d.own).map(|d| d.pointer) else { return };
        if !self.been.insert((pointer, w)) || !self.has(w, self.atoms._GTK_THEME_VARIANT) { return; }
        let _ = self.c.xinput_xi_change_property(pointer, PropMode::APPEND, self.atoms._CU_CORE_BEEN, AtomEnum::WINDOW.into(), 1, &xinput::XIChangePropertyAux::Data32(vec![w]));
    }
    fn has(&self, w: u32, property: u32) -> bool { self.c.get_property(false, w, property, AtomEnum::ANY, 0, 0).ok().and_then(|r| r.reply().ok()).is_some_and(|r| r.type_ != 0) }

    /// Ask every app whether it has read all it was told so far (made for "not responding" checks).
    fn ask_all(&mut self) {
        static N: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(1 << 20);
        self.asked = N.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        self.left.clear();
        self.looked = Instant::now();
        let _ = self.c.change_window_attributes(self.root, &ChangeWindowAttributesAux::new().event_mask(EventMask::SUBSTRUCTURE_NOTIFY));
        let mut all = self.words(self.root, self.atoms._NET_CLIENT_LIST);
        all.extend(self.all());
        let says: Vec<_> = all.into_iter().map(|w| (w, self.c.get_property(false, w, self.atoms.WM_PROTOCOLS, AtomEnum::ANY, 0, 64).ok())).collect();
        for (w, says) in says {
            if !says.and_then(|r| r.reply().ok()).is_some_and(|r| r.value32().is_some_and(|mut v| v.any(|a| a == self.atoms._NET_WM_PING))) { continue; }
            let e = ClientMessageEvent::new(32, w, self.atoms.WM_PROTOCOLS, [self.atoms._NET_WM_PING, self.asked, w, std::process::id(), 0]);
            let _ = self.c.send_event(false, w, EventMask::NO_EVENT, e);
            self.left.entry(self.connection(w)).or_default().push(w);
        }
        let _ = self.c.flush();
    }
    /// Has every app read all the keys there were, whoever pressed them, and had the time to act on them? To be called again and again,
    /// with `user_acted`, when there is no pointer left to be taken away.
    pub fn keys_done(&mut self) -> bool {
        if self.calm.0 > 0 && self.typed >= self.calm.1 { self.calm.0 = 0; }
        else if self.waiting() { return false; }
        if self.calm.0 == 3 { return true; }
        if self.calm.0 == 0 { self.calm.1 = Instant::now(); }
        self.calm.0 += 1;
        self.ask_all();
        false
    }
    /// Do it while no key can come. False, and not done, if there was one since `keys_done`.
    pub fn without_keys(&mut self, f: impl FnOnce()) -> bool {
        self.calm.0 = 0;
        let Some(_grab) = self.grab() else { return false };
        let key = std::iter::from_fn(|| self.c.poll_for_event().ok().flatten()).any(|e| is_key(&e));
        if !key { f(); }
        !key
    }
    /// Is an app still to answer?
    fn waiting(&mut self) -> bool {
        if self.looked.elapsed() > Duration::from_millis(500) {
            // Who is gone does not answer.
            self.looked = std::time::Instant::now();
            let c = &self.c;
            self.left.retain(|_, all| { all.retain(|w| c.get_window_attributes(*w).is_ok_and(|r| r.reply().is_ok())); !all.is_empty() });
        }
        !self.left.is_empty()
    }
    /// Which connection a window was made by: what one of its windows answers goes for all of them.
    fn connection(&self, w: Window) -> u32 { w & !self.c.setup().resource_id_mask }
    fn reply_to(&self, m: &ClientMessageEvent, number: u32) -> Option<Window> {
        let d = m.data.as_data32();
        (m.window == self.root && m.type_ == self.atoms.WM_PROTOCOLS && m.format == 32 && d[0] == self.atoms._NET_WM_PING
            && d[1] == number && d[3] == std::process::id()).then_some(d[2])
    }
    fn answered(&mut self, m: &ClientMessageEvent) {
        if let Some(w) = self.reply_to(m, self.asked) { self.left.remove(&self.connection(w)); }
    }

    /// Where every keyboard points.
    fn pointed(&self) -> Vec<(u16, u32)> {
        self.devices().iter().filter(|d| d.type_ == xinput::DeviceType::MASTER_KEYBOARD).map(|d| (d.deviceid, self.c.xinput_xi_get_focus(d.deviceid).ok().and_then(|r| r.reply().ok()).map_or(0, |r| r.focus))).collect()
    }

    /// Not if any keyboard has moved since the apps were asked. A window of GTK 3 that gets one asks where each pointer is that it knows of,
    /// and ends if one of them is gone and it has not read that yet. Nobody can move one while the server is ours.
    fn remove(&mut self) -> bool {
        let Some(grab) = self.quiet_moment(Duration::ZERO, true) else { return false };
        if self.pointed() != self.still { return false; }
        // Another agent may be tidying up as well, and the number be somebody else's by now.
        let gone: Vec<_> = self.devices().iter().filter(|d| self.going.iter().any(|g| is(d, g))).map(|d| HierarchyChange { len: 3,
            data: HierarchyChangeData::RemoveMaster(HierarchyChangeDataRemoveMaster { deviceid: d.deviceid, return_mode: xinput::ChangeMode::FLOAT, return_pointer: 0, return_keyboard: 0 }) }).collect();
        if !gone.is_empty() && !self.c.xinput_xi_change_hierarchy(&gone).is_ok_and(|r| r.check().is_ok()) { return false; }
        drop(grab);
        // Now and then a manager takes our keyboard going for the user's, and thinks that no window is in front.
        self.manager_done();
        if self.words(self.root, self.atoms._NET_ACTIVE_WINDOW).first() == Some(&0) { self.remind_manager(); }
        // Only now: they would fall on whatever is under it.
        let _ = self.c.destroy_window(std::mem::take(&mut self.spot));
        // No more answers are awaited, and nobody reads along from here on.
        let _ = self.c.change_window_attributes(self.root, &ChangeWindowAttributesAux::new().event_mask(EventMask::NO_EVENT));
        let _ = self.c.sync();
        self.going.clear();
        true
    }

    fn read_keys(&mut self) -> Res<()> {
        let (lo, hi) = (self.c.setup().min_keycode, self.c.setup().max_keycode);
        let m = x(x(self.c.get_keyboard_mapping(lo, hi - lo + 1))?.reply())?;
        self.per_key = m.keysyms_per_keycode;
        self.keys.clear(); self.spare.clear();
        for (i, syms) in m.keysyms.chunks(m.keysyms_per_keycode.max(1) as usize).enumerate() {
            let code = lo + i as u8;
            if syms.iter().all(|s| *s == 0) { self.spare.push(code); continue; }
            for (shift, s) in syms.iter().take(2).enumerate() { if *s != 0 { self.keys.entry(*s).or_insert((code, shift == 1)); } }
        }
        Ok(())
    }

    /// While we act on an app, our pointer and keyboard are its main ones. Menus it opens, keyboard grabs it makes and
    /// focus it asks for then use ours, not the user's. `w` is any window of the app.
    pub fn adopt(&mut self, w: u32, on: bool) {
        if on && self.device().is_err() { return; }
        let Some(d) = self.device.as_ref().filter(|d| d.own) else { return };
        self.adopted.retain(|a| *a != w);
        if on { self.adopted.push(w); }
        self.lend(w, on.then_some(d.pointer));
    }
    /// The app of this window uses this pointer and its keyboard for what is not about any one of them, or the user's again.
    pub fn lend(&self, w: u32, pointer: Option<u16>) { let _ = self.c.xinput_xi_set_client_pointer(w, pointer.unwrap_or(self.user_pointer)).map(|r| r.check()); }
    /// They stay with our pointer, which is about to go.
    pub fn hand_over(&mut self) -> Vec<u32> { std::mem::take(&mut self.adopted) }

    /// Chromium listens to one keyboard only, the one made last. When another agent has made its own since, ours is made anew.
    pub fn be_heard(&mut self) {
        let Some(d) = self.device.as_ref().filter(|d| d.own) else { return };
        let (keyboard, old) = (d.keyboard, self.spare());
        if self.devices().iter().rfind(|d| d.type_ == xinput::DeviceType::MASTER_KEYBOARD).is_none_or(|d| d.deviceid == keyboard) { return; }
        self.old.extend(old);
        self.device = None;
        if self.device().is_ok() { for w in self.adopted.clone() { self.adopt(w, true); } }
    }

    /// Point our keyboard at a window. The user's keyboard keeps pointing at theirs.
    pub fn focus(&mut self, w: u32) -> Res<()> {
        let (_, keyboard) = self.device()?;
        let now = self.c.xinput_xi_get_focus(keyboard).ok().and_then(|r| r.reply().ok()).map_or(0, |r| r.focus);
        if now != w {
            x(x(self.c.xinput_xi_set_focus(w, x11rb::CURRENT_TIME, keyboard))?.check()).map_err(|_| "this window cannot take the keyboard (minimized?)".to_string())?;
            self.remind_manager();
            let _ = self.c.sync();
        }
        Ok(())
    }

    /// Window managers take our keyboard moving for the user changing windows, and would send the user's Alt+F4 there.
    /// Tell them where the user still is, on the frame they put around the window and on the window itself: some listen
    /// to one, some to the other.
    fn remind_manager(&self) {
        let user = self.active();
        if user == 0 { return; }
        let frame = self.top(user);
        let say = |window, detail| {
            let e = FocusInEvent { response_type: FOCUS_IN_EVENT, detail, sequence: 0, event: window, mode: NotifyMode::NORMAL };
            let _ = self.c.send_event(false, window, EventMask::FOCUS_CHANGE, e);
        };
        if frame != user { say(frame, NotifyDetail::NONLINEAR_VIRTUAL); }
        say(user, NotifyDetail::NONLINEAR);
    }

    /// Take our keyboard away from whatever it points at.
    pub fn unfocus(&mut self) {
        let Some(keyboard) = self.device.as_ref().filter(|d| d.own).map(|d| d.keyboard) else { return };
        let Some(rest) = self.resting() else { return };
        let _ = self.c.xinput_xi_set_focus(rest, x11rb::CURRENT_TIME, keyboard);
        self.remind_manager();
        let _ = self.c.sync();
    }
    /// A tiny window of our own for a keyboard that is not in use: pointing it at nothing makes window managers look for something to focus.
    fn resting(&mut self) -> Option<u32> {
        if self.rest == 0 {
            let id = self.c.generate_id().ok()?;
            let _ = self.c.create_window(0, id, self.root, -10, -10, 1, 1, 0, WindowClass::INPUT_ONLY, x11rb::COPY_FROM_PARENT, &CreateWindowAux::new().override_redirect(1));
            let _ = self.c.map_window(id);
            // It has to outlast us, for as long as our keyboard is there: without it window managers look for something to focus, which
            // is the app we were in, and give it the user's keyboard. `tidy_after` takes it away.
            if !self.helper {
                if let Some(mark) = remember(id) {
                    self.c.change_property8(PropMode::REPLACE, id, self.atoms._CU_CORE_PARKED, AtomEnum::STRING, &mark).ok()?.check().ok()?;
                    let _ = self.c.set_close_down_mode(CloseDown::RETAIN_PERMANENT);
                }
            }
            let _ = self.c.sync();
            self.rest = id;
        }
        Some(self.rest)
    }

    /// Window managers grab plain clicks to focus and raise the clicked window, for any pointer. While this unused
    /// modifier is down on our keyboard our clicks are not plain to them; apps ignore it.
    fn unplain(&self, on: bool) {
        let Some(d) = self.device.as_ref().filter(|d| d.own) else { return };
        let bit = ModMask::M3;
        for id in [d.keys, d.keyboard] { let _ = self.c.xkb_latch_lock_state(id, bit, if on { bit } else { ModMask::default() }, false, 0u8.into(), ModMask::default(), false, 0); }
    }

    fn fake(&self, kind: u8, detail: u8, at: Point) -> Res<()> {
        x(self.c.xtest_fake_input(kind, detail, x11rb::CURRENT_TIME, self.root, at.x as i16, at.y as i16, 0)).map(|_| ())
    }

    fn press_mods(&mut self, m: Mods, down: bool) -> Res<()> {
        let kind = if down { KEY_PRESS_EVENT } else { KEY_RELEASE_EVENT };
        for (on, sym) in [(m.ctrl, 0xffe3u32), (m.alt, 0xffe9), (m.shift, 0xffe1), (m.meta, 0xffeb)] {
            if on { let (code, _) = *self.keys.get(&sym).ok_or("this keyboard has no such modifier")?; self.fake(kind, code, Point::default())?; }
        }
        Ok(())
    }

    /// Press at a point of a window even if other windows cover it. If something is on top, the window is lifted and
    /// put back within the same burst of requests, so nothing is drawn in between and focus does not move.
    pub fn mouse(&mut self, w: u32, at: Point, what: Mouse, mods: Mods) -> Res<()> {
        self.device()?;
        let top = self.top(w);
        // The app's own open menu is not in the way: it is what we mean to click.
        let pid = self.pid(w);
        let own: Vec<u32> = self.windows().iter().filter(|p| p.popup && p.pid == pid).map(|p| p.id).chain([top]).collect();
        let covered = self.over(&own, at) || if let Mouse::Drag { to } = what { self.over(&own, to) } else { false };
        let above = if covered { self.lift(top)? } else { None };
        self.been_to(w);
        self.unplain(true);
        let done = self.gesture(at, what, mods);
        self.unplain(false);
        self.behind = w;
        if covered { self.lower(top, above)?; }
        x(self.c.flush())?;
        let _ = self.c.sync();
        done
    }

    /// Is a window that is not one of these at this point?
    fn over(&self, own: &[u32], at: Point) -> bool {
        self.c.translate_coordinates(self.root, self.root, at.x as i16, at.y as i16).ok().and_then(|r| r.reply().ok()).is_some_and(|r| r.child != 0 && !own.contains(&r.child))
    }

    fn lift(&self, top: u32) -> Res<Option<u32>> {
        let order = x(x(self.c.query_tree(self.root))?.reply())?.children;
        let above = order.iter().position(|w| *w == top).and_then(|i| order.get(i + 1)).copied();
        // Skips the window manager, which would also move focus.
        x(self.c.change_window_attributes(top, &ChangeWindowAttributesAux::new().override_redirect(1)))?;
        x(self.c.configure_window(top, &ConfigureWindowAux::new().stack_mode(StackMode::ABOVE)))?;
        Ok(above)
    }
    fn lower(&self, top: u32, above: Option<u32>) -> Res<()> {
        if let Some(above) = above { x(self.c.configure_window(top, &ConfigureWindowAux::new().sibling(above).stack_mode(StackMode::BELOW)))?; }
        x(self.c.change_window_attributes(top, &ChangeWindowAttributesAux::new().override_redirect(0)))?;
        Ok(())
    }

    fn gesture(&mut self, at: Point, what: Mouse, mods: Mods) -> Res<()> {
        self.fake(MOTION_NOTIFY_EVENT, 0, at)?;
        if mods != Mods::default() { self.press_mods(mods, true)?; }
        let button = |x: &X, n: u8, times: u32| -> Res<()> { for _ in 0..times { x.fake(BUTTON_PRESS_EVENT, n, at)?; x.fake(BUTTON_RELEASE_EVENT, n, at)?; } Ok(()) };
        let r = match what {
            Mouse::Move => Ok(()),
            Mouse::Click { right, count } => button(self, if right { 3 } else { 1 }, count),
            Mouse::Scroll { dx, dy } => button(self, if dy > 0 { 4 } else { 5 }, dy.unsigned_abs().min(400)).and_then(|_| button(self, if dx > 0 { 6 } else { 7 }, dx.unsigned_abs().min(400))),
            Mouse::Drag { to } => {
                self.fake(BUTTON_PRESS_EVENT, 1, at)?;
                for i in 1..=12 {
                    let t = i as f64 / 12.0;
                    self.fake(MOTION_NOTIFY_EVENT, 0, Point { x: at.x + (to.x - at.x) * t, y: at.y + (to.y - at.y) * t })?;
                    let _ = self.c.flush();
                    std::thread::sleep(Duration::from_millis(6));
                }
                self.fake(BUTTON_RELEASE_EVENT, 1, to)
            }
        };
        if mods != Mods::default() { self.press_mods(mods, false)?; }
        r
    }

    pub fn key(&mut self, w: u32, name: &str, mut mods: Mods) -> Res<()> {
        self.device()?;
        self.behind = w;
        let sym = keysym(name).ok_or_else(|| format!("unknown key {name}"))?;
        let (code, shift) = self.code(sym)?;
        mods.shift |= shift;
        self.press_mods(mods, true)?;
        self.fake(KEY_PRESS_EVENT, code, Point::default())?;
        self.fake(KEY_RELEASE_EVENT, code, Point::default())?;
        self.press_mods(mods, false)?;
        x(self.c.sync())
    }

    pub fn type_text(&mut self, w: u32, text: &str) -> Res<()> {
        self.device()?;
        self.behind = w;
        let mut shifted = false;
        for ch in text.chars() {
            let sym = match ch { '\n' => 0xff0d, '\t' => 0xff09, c => char_sym(c) };
            let (code, shift) = self.code(sym)?;
            if shift != shifted { self.press_mods(Mods { shift: true, ..Mods::default() }, shift)?; shifted = shift; }
            self.fake(KEY_PRESS_EVENT, code, Point::default())?;
            self.fake(KEY_RELEASE_EVENT, code, Point::default())?;
        }
        if shifted { self.press_mods(Mods { shift: true, ..Mods::default() }, false)?; }
        x(self.c.sync())
    }

    /// The key for a symbol. Characters this keyboard lacks (é, 中, emoji) borrow a key that has nothing on it.
    fn code(&mut self, sym: u32) -> Res<(u8, bool)> {
        if let Some(k) = self.keys.get(&sym) { return Ok(*k); }
        if self.spare.is_empty() { return Err("this keyboard has no free key for that character: use set instead of type".into()); }
        let code = self.spare[self.next_spare % self.spare.len()];
        self.next_spare += 1;
        self.keys.retain(|_, k| k.0 != code);
        x(self.c.sync())?;
        std::thread::sleep(Duration::from_millis(15)); // the app looks up earlier keys before this one changes
        self.map_key(code, sym)?;
        x(self.c.sync())?;
        std::thread::sleep(Duration::from_millis(15));
        self.keys.insert(sym, (code, false));
        self.borrowed.insert(code);
        Ok((code, false))
    }

    /// Put a symbol on a free key: of our keyboard, and of the user's, which is the one many apps look symbols up on.
    fn map_key(&self, code: u8, sym: u32) -> Res<()> {
        let own = self.device.as_ref().filter(|d| d.own).map(|d| d.pointer);
        let map = || -> Res<()> { x(x(self.c.change_keyboard_mapping(1, code, self.per_key, &vec![sym; self.per_key as usize]))?.check()) };
        map()?;
        let Some(own) = own else { return Ok(()) };
        // "The" keyboard of a connection is the one that belongs to its pointer.
        let _ = self.c.xinput_xi_set_client_pointer(x11rb::NONE, self.user_pointer);
        let done = map();
        let _ = self.c.xinput_xi_set_client_pointer(x11rb::NONE, own);
        done
    }

    /// Wait until an app has handled every key and click sent so far. Accessibility calls reach it by another road and
    /// could otherwise overtake them. Apps answer this ping (made for "not responding" checks) in the order of input.
    pub fn catch_up(&mut self) {
        let w = std::mem::take(&mut self.behind);
        if w == 0 || !self.words(w, self.atoms.WM_PROTOCOLS).contains(&self.atoms._NET_WM_PING) { return; }
        if self.pings == 0 { let _ = self.c.change_window_attributes(self.root, &ChangeWindowAttributesAux::new().event_mask(EventMask::SUBSTRUCTURE_NOTIFY)); }
        self.pings += 1;
        let e = ClientMessageEvent::new(32, w, self.atoms.WM_PROTOCOLS, [self.atoms._NET_WM_PING, self.pings, w, std::process::id(), 0]);
        let _ = self.c.send_event(false, w, EventMask::NO_EVENT, e);
        let _ = self.c.flush();
        let end = std::time::Instant::now() + Duration::from_millis(250);
        while std::time::Instant::now() < end {
            while let Ok(Some(e)) = self.c.poll_for_event() {
                if let Event::ClientMessage(m) = e { if self.reply_to(&m, self.pings) == Some(w) { return; } }
            }
            std::thread::sleep(Duration::from_micros(200));
        }
    }

    // ---- windows

    fn ask_manager(&self, w: u32, kind: u32, data: [u32; 5]) {
        let e = ClientMessageEvent::new(32, w, kind, data);
        let _ = self.c.send_event(false, self.root, EventMask::SUBSTRUCTURE_REDIRECT | EventMask::SUBSTRUCTURE_NOTIFY, e);
        let _ = self.c.sync();
    }

    /// The window that was last brought to the front because an agent was asked to.
    pub fn brought(&self) -> Option<u32> { self.words(self.root, self.atoms._CU_CORE_FRONT).first().copied() }
    pub fn bring_to_front(&self, w: u32) -> bool {
        // For everyone who watches over the user's keyboard: this was asked for.
        let _ = self.c.change_property32(PropMode::REPLACE, self.root, self.atoms._CU_CORE_FRONT, AtomEnum::WINDOW, &[w]);
        if self.active() == w { return true; }
        if self.words(self.root, self.atoms._NET_CLIENT_LIST).is_empty() {
            let _ = self.c.map_window(w);
            let _ = self.c.configure_window(self.top(w), &ConfigureWindowAux::new().stack_mode(StackMode::ABOVE));
            let _ = self.c.set_input_focus(InputFocus::PARENT, w, x11rb::CURRENT_TIME);
            let _ = self.c.sync();
        } else { self.ask_manager(w, self.atoms._NET_ACTIVE_WINDOW, [2, x11rb::CURRENT_TIME, 0, 0, 0]); }
        for _ in 0..60 { if self.active() == w { return true; } std::thread::sleep(Duration::from_millis(5)); }
        false
    }

    pub fn close(&self, w: u32) -> bool {
        let e = ClientMessageEvent::new(32, w, self.atoms.WM_PROTOCOLS, [self.atoms.WM_DELETE_WINDOW, x11rb::CURRENT_TIME, 0, 0, 0]);
        let sent = self.c.send_event(false, w, EventMask::NO_EVENT, e).is_ok();
        sent && self.c.sync().is_ok()
    }

    pub fn place(&self, w: u32, at: Option<Point>, size: Option<Point>) -> bool {
        let mut c = ConfigureWindowAux::new();
        if let Some(p) = at { c = c.x(p.x as i32).y(p.y as i32); }
        if let Some(s) = size { c = c.width(s.x.max(1.0) as u32).height(s.y.max(1.0) as u32); }
        self.c.configure_window(w, &c).is_ok() && self.c.sync().is_ok()
    }

    /// Invisible margin a GTK window draws its shadow in: left, top.
    pub fn shadow(&self, w: u32) -> Point {
        let m = self.words(w, self.atoms._GTK_FRAME_EXTENTS);
        if m.len() == 4 { Point { x: m[0] as f64, y: m[2] as f64 } } else { Point::default() }
    }
}

impl Drop for X {
    fn drop(&mut self) {
        for code in std::mem::take(&mut self.borrowed) { let _ = self.map_key(code, 0); }
        // What is left is taken away by `tidy_after`, which has the time to wait for the apps.
        if self.device.as_ref().is_none_or(|d| !d.own) && self.old.is_empty() && self.going.is_empty() { let _ = self.c.set_close_down_mode(CloseDown::DESTROY_ALL); }
        let _ = self.c.sync();
    }
}

fn is_key(e: &Event) -> bool { matches!(e, Event::XinputRawKeyPress(_) | Event::XinputRawKeyRelease(_)) }

fn is(d: &xinput::XIDeviceInfo, pair: &Pair) -> bool { d.deviceid == pair.0 && d.type_ == xinput::DeviceType::MASTER_POINTER && d.name == pair.1.as_bytes() }

/// An agent that is done, or killed, cannot wait to take its pointers away. A second process waits for the end of this one and does it then.
pub fn outlive() -> Option<&'static std::process::Child> {
    use std::{os::unix::process::CommandExt, process::{Child, Command, Stdio}, sync::OnceLock};
    static HELPER: OnceLock<Option<Child>> = OnceLock::new();
    HELPER.get_or_init(|| Command::new(std::env::current_exe().ok()?).args(["--tidy-after", &std::process::id().to_string()]).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).process_group(0).spawn().ok()).as_ref()
}

/// Before we go: is the helper there to stay (see `Stay`)? It says so once.
pub fn helper_stays() {
    use std::os::fd::AsRawFd;
    let Some(out) = outlive().and_then(|h| h.stdout.as_ref()) else { return };
    let mut p = libc::pollfd { fd: out.as_raw_fd(), events: libc::POLLIN, revents: 0 };
    unsafe { libc::poll(&mut p, 1, 1000); }
}

// Tell the helper exactly which window to look for, and how to tell if its number has been used again.
fn remember(id: Window) -> Option<[u8; 20]> {
    let mut mark = [0; 20];
    mark[..4].copy_from_slice(&id.to_ne_bytes());
    std::fs::File::open("/dev/urandom").ok()?.read_exact(&mut mark[4..]).ok()?;
    let mut said = vec![b'w'];
    said.extend(mark);
    outlive()?.stdin.as_ref()?.write_all(&said).ok()?;
    Some(mark)
}
/// What the helper is to go on watching when this process has ended.
pub fn hand_on(rest: &[u8; Rest::SIZE]) {
    let mut said = vec![b'k'];
    said.extend(rest);
    let _ = outlive().and_then(|h| h.stdin.as_ref()).map(|mut h| h.write_all(&said));
}
pub fn tidy_after(pid: u32) {
    let mut stay = Stay::new();
    { let mut out = std::io::stdout(); let _ = out.write_all(b".").and_then(|_| out.flush()); }
    let (mut marks, mut watch) = (vec![], None);
    let (mut kind, mut mark, mut rest) = ([0], [0; 20], [0; Rest::SIZE]);
    let mut from = std::io::stdin().lock();
    while from.read_exact(&mut kind).is_ok() { // ends with that process
        if kind == *b"k" { if from.read_exact(&mut rest).is_ok() { watch = Some(rest); } } else if from.read_exact(&mut mark).is_ok() { marks.push(mark); }
    }
    // An app that hangs for longer than this is left to the next agent.
    let end = Instant::now() + Duration::from_secs(600);
    if let Ok(mut x) = X::connect() {
        x.helper = true; // Our own windows go with the connection, even if we give up.
        x.tidy_up(|p| p == pid);
        x.watch_user();
        let mut watch = watch.map(|r| Rest::new(&r, &x));
        let mut parted = false;
        loop {
            parted = parted || x.part(&mut None);
            let acted = x.user_acted();
            if watch.as_mut().is_some_and(|r| !r.look(&mut x, acted)) { watch = None; }
            if parted && watch.is_none() && stay.as_mut().is_none_or(|s| s.leave(Some(&mut x))) || Instant::now() > end || !x.c.get_input_focus().is_ok_and(|r| r.reply().is_ok()) { break; }
            std::thread::sleep(watch.as_ref().map_or(Duration::from_millis(if parted { 2 } else { 5 }), |r| r.nap()));
        }
        for mark in marks {
            let w = Window::from_ne_bytes(mark[..4].try_into().unwrap());
            let Some(_grab) = x.grab() else { return };
            if x.c.get_property(false, w, x.atoms._CU_CORE_PARKED, AtomEnum::STRING, 0, 5).ok().and_then(|r| r.reply().ok())
                .is_some_and(|r| r.format == 8 && r.bytes_after == 0 && r.value == mark) { let _ = x.c.kill_client(w); }
        }
        let _ = x.c.sync();
    } else if let Some(mut s) = stay { while !s.leave(None) && Instant::now() < end { std::thread::sleep(Duration::from_millis(5)); } }
}

fn char_sym(c: char) -> u32 { let n = c as u32; if (0x20..0x7f).contains(&n) || (0xa0..0x100).contains(&n) { n } else { 0x0100_0000 | n } }

fn keysym(k: &str) -> Option<u32> {
    let mut chars = k.chars();
    if let (Some(c), None) = (chars.next(), chars.next()) { return Some(char_sym(c)); }
    if let Some(n) = k.strip_prefix('f').and_then(|n| n.parse::<u32>().ok()) { return Some(0xffbd + n); }
    Some(match k {
        "return" | "enter" => 0xff0d, "tab" => 0xff09, "space" => 0x20, "escape" | "esc" => 0xff1b, "delete" | "backspace" => 0xff08, "forwarddelete" | "del" => 0xffff,
        "home" => 0xff50, "left" => 0xff51, "up" => 0xff52, "right" => 0xff53, "down" => 0xff54, "pageup" => 0xff55, "pagedown" => 0xff56, "end" => 0xff57,
        "insert" => 0xff63, "menu" => 0xff67, _ => return None,
    })
}
