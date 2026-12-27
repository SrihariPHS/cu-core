//! What an operating system has to provide. Everything an agent sees (lines, ids, steps, answers) is in engine.rs
//! and is the same everywhere; a platform only reads elements and moves them.
pub use crate::dates::Part;
use std::{fmt::Debug, hash::Hash};

pub type Res<T> = Result<T, String>;

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Rect { pub x: f64, pub y: f64, pub w: f64, pub h: f64 }
impl Rect {
    pub fn center(&self) -> Point { Point { x: self.x + self.w / 2.0, y: self.y + self.h / 2.0 } }
}
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Point { pub x: f64, pub y: f64 }

#[derive(Clone, Debug)]
pub struct AppInfo { pub name: String, pub id: String, pub pid: u32, pub front: bool }

/// `key` identifies the window for its lifetime; the platform decides what it is (an X11 or Win32 window number).
#[derive(Clone, Debug)]
pub struct Window<E> { pub el: E, pub key: u64, pub title: String, pub focused: bool, pub modal: bool, pub popup: bool }

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Check { On, Off, Mixed }

/// One element as read. Roles use one vocabulary on every system: Button, TextField, TextArea, CheckBox, RadioButton,
/// Switch, PopUpButton, MenuButton, DateField (its value from dates::said, its parts not among its children), MenuItem, Link, Tab, Slider, Stepper, Row, Cell, Text, Heading, Image, Table, List, Group, WebArea...
#[derive(Clone, Debug)]
pub struct Node<E> {
    pub el: E, pub role: &'static str, pub label: String, pub value: String,
    pub focused: bool, pub selected: bool, pub enabled: bool, pub check: Option<Check>, pub expanded: Option<bool>,
    pub range: Option<(f64, f64)>, pub selection: String, pub children: Vec<Node<E>>,
    /// Rows only: their number in the table (from 1). Tables only: how many rows there are in all.
    pub row: usize, pub total_rows: usize, pub columns: Vec<String>,
}
impl<E> Node<E> {
    pub fn new(el: E, role: &'static str) -> Self {
        Node { el, role, label: String::new(), value: String::new(), focused: false, selected: false, enabled: true, check: None, expanded: None,
               range: None, selection: String::new(), children: vec![], row: 0, total_rows: 0, columns: vec![] }
    }
}

#[derive(Default)]
pub struct ReadOptions { pub search: Option<String> }
pub struct Tree<E> { pub root: Node<E>, pub busy: bool, pub partial: bool }

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Mods { pub ctrl: bool, pub shift: bool, pub alt: bool, pub meta: bool }

#[derive(Clone, Copy, Debug)]
pub enum Mouse { Move, Click { right: bool, count: u32 }, Drag { to: Point }, Scroll { dx: i32, dy: i32 } }

/// RGB, 3 bytes per pixel. `origin` is the screen position of its first pixel.
pub struct Picture { pub w: usize, pub h: usize, pub rgb: Vec<u8>, pub origin: Point }
impl Picture {
    /// Draw another picture where it belongs on this one.
    pub fn paste(&mut self, o: &Picture) {
        let (dx, dy) = ((o.origin.x - self.origin.x) as isize, (o.origin.y - self.origin.y) as isize);
        let (from, to) = ((-dx).max(0), (o.w as isize).min(self.w as isize - dx));
        if to <= from { return; }
        for y in (-dy).max(0)..(o.h as isize).min(self.h as isize - dy) {
            let (a, b, n) = (((y * o.w as isize + from) * 3) as usize, (((y + dy) * self.w as isize + from + dx) * 3) as usize, ((to - from) * 3) as usize);
            self.rgb[b..b + n].copy_from_slice(&o.rgb[a..a + n]);
        }
    }
}

pub trait Platform {
    type El: Clone + Eq + Hash + Debug;
    type Turn;

    fn apps(&mut self) -> Res<Vec<AppInfo>>;
    /// Start an app, or open a file or url in it. Must not take the front.
    fn launch(&mut self, name: &str, document: Option<&str>) -> Res<()>;
    /// The app's windows, the one it is working in first. Open menus count as windows with `popup` set.
    fn windows(&mut self, app: &AppInfo) -> Res<Vec<Window<Self::El>>>;
    fn tree(&mut self, window: &Window<Self::El>, options: &ReadOptions) -> Res<Tree<Self::El>>;

    fn alive(&mut self, e: &Self::El) -> bool;
    fn rect(&mut self, e: &Self::El) -> Option<Rect>;
    /// The element's own "press". False if it has none, so the caller can use the mouse.
    fn press(&mut self, e: &Self::El) -> Res<bool>;
    /// Give a menu command without opening the menu. False if it has to be opened and clicked.
    fn menu(&mut self, _w: &Window<Self::El>, _path: &[&str]) -> bool { false }
    /// Open its context menu without the mouse. False if it cannot.
    fn show_menu(&mut self, _e: &Self::El) -> bool { false }
    fn focus(&mut self, w: &Window<Self::El>, e: &Self::El) -> bool;
    /// Choose a file in a window of the file manager that shows its folder.
    fn choose_file(&mut self, _window: u64, _file: &str) -> bool { true }
    fn select(&mut self, e: &Self::El) -> bool;
    fn scroll_into_view(&mut self, e: &Self::El) -> bool;
    /// A row that its list has not made yet, because it is out of view: have it made and brought into view.
    fn far_row(&mut self, _w: &Window<Self::El>, _name: &str) -> Option<Self::El> { None }
    fn text(&mut self, e: &Self::El) -> String;
    fn set_text(&mut self, e: &Self::El, text: &str) -> bool;
    /// Put `text` at the caret of the focused element of `w`, without key events. False if not possible.
    fn insert_text(&mut self, w: &Window<Self::El>, text: &str) -> bool;
    /// Give a file shown in the system's file manager a new name. None if this is not one.
    fn rename(&mut self, _w: &Window<Self::El>, _e: &Self::El, _name: &str) -> Option<Res<String>> { None }
    fn replace(&mut self, e: &Self::El, start: usize, len: usize, text: &str) -> bool;
    /// Select part of a text, counted in characters. False if it cannot.
    fn select_text(&mut self, e: &Self::El, start: usize, len: usize) -> bool;
    fn checked(&mut self, e: &Self::El) -> Option<bool>;
    /// A cell of a table that turns into a box to write in when it is clicked once more.
    fn opens_to_write(&mut self, _e: &Self::El) -> bool { false }
    /// Open or close a branch of a tree, or anything else that says it can be. False only if no action was sent. A lost answer is no reason to press too.
    fn expand(&mut self, _e: &Self::El, _open: bool) -> bool { false }
    /// Value, lowest, highest.
    fn number(&mut self, e: &Self::El) -> Option<(f64, f64, f64)>;
    fn set_number(&mut self, e: &Self::El, v: f64) -> bool;
    fn choose(&mut self, w: &Window<Self::El>, e: &Self::El, option: &str) -> Res<()>;
    /// What a drop-down has to offer, where that is known without unfolding it. Else nothing.
    fn offers(&mut self, _e: &Self::El) -> Vec<String> { vec![] }
    /// The parts of a DateField, in the order they are shown.
    fn date(&mut self, _e: &Self::El) -> Vec<Part<Self::El>> { vec![] }
    /// Set a DateField in one go, where the system has a way that tells the app. None if its parts are to be typed.
    fn put_date(&mut self, _w: &Window<Self::El>, _e: &Self::El, _when: &crate::dates::When) -> Option<bool> { None }
    /// Take the caret out of a box on a page, which many pages wait for before they take note of what is in it. False where that
    /// is not needed. The engine puts the caret back.
    fn leave_box(&mut self, _w: &Window<Self::El>, _e: &Self::El) -> bool { false }
    /// Give a platform a bounded opportunity to deliver validation/change callbacks after a box loses focus.
    /// Most platforms deliver those callbacks synchronously. Windows Forms can queue them behind a timer, so
    /// Windows overrides this for the affected native edit controls. The default keeps existing latency.
    fn after_leave(&mut self, _app: &AppInfo, _e: &Self::El) {}
    /// Scroll the area around `e` to a fraction of its length. False if unsupported.
    fn scroll_to(&mut self, _e: &Self::El, _fraction: f64) -> bool { false }

    /// Take and give back whatever is needed for keys and mouse to reach this window only.
    fn begin_input(&mut self, w: &Window<Self::El>) -> Res<()>;
    fn end_input(&mut self);
    fn mouse(&mut self, w: &Window<Self::El>, at: Point, what: Mouse, mods: Mods) -> Res<()>;
    /// What the next click is meant for: its middle was at the place that is given, and may be elsewhere by then.
    fn aim(&mut self, _e: Option<&Self::El>) {}
    /// Let the app get done with what is waiting for it already. True if that took so long that its screen may have changed.
    fn caught_up(&mut self, _w: &Window<Self::El>) -> bool { false }
    fn key(&mut self, w: &Window<Self::El>, key: &str, mods: Mods) -> Res<()>;
    fn type_text(&mut self, w: &Window<Self::El>, text: &str) -> Res<()>;

    /// Something only one agent on this computer has at a time, until it is dropped or its process ends.
    fn turn(&self, name: &str, ms: u64) -> Option<Self::Turn>;
    fn front(&mut self) -> Option<u64>;
    /// `back`: it is the user's window, which gets the front back after an agent was asked to work in front.
    fn bring_to_front(&mut self, key: u64, back: bool) -> bool;
    /// Real input is allowed only during the act that brought a window forward.
    fn release_front(&mut self) {}
    /// Is the user in this window, while the agent's own one is still there? Then the app calling it the active one is no news.
    fn users(&mut self, _key: u64, _own: u64) -> bool { false }
    /// Is this window one of that app's, also if it is none to work in?
    fn belongs(&mut self, key: u64, app: &AppInfo) -> bool { self.windows(app).is_ok_and(|all| all.iter().any(|w| w.key == key)) }
    fn close(&mut self, w: &Window<Self::El>) -> bool;
    fn place(&mut self, w: &Window<Self::El>, at: Option<Point>, size: Option<Point>) -> bool;

    /// Picture of a window, covered or not; None is the whole screen.
    fn capture(&mut self, w: Option<&Window<Self::El>>) -> Res<Picture>;
    /// Where the first pixel of that picture would be now; None if the window is gone.
    fn origin(&mut self, key: u64) -> Option<Point>;
    fn read_picture(&mut self, _p: &Picture) -> Res<Vec<(String, Rect)>> { Err("text recognition is not available here".into()) }
    /// Why an app shows no elements, and what to do about it, if known.
    fn hint(&mut self, _app: &AppInfo) -> Option<String> { None }
    /// Wait until the app has been quiet for a moment, at most `ms`.
    fn quiet(&mut self, app: &AppInfo, ms: u64);
    /// Is the app hard at work right now, so that what it shows may be old? Waiting for it then goes on.
    fn busy(&mut self, _app: &AppInfo) -> bool { false }
    /// Block other agents out of this app's input (true = got it) until `leave`.
    fn enter(&mut self, app: &AppInfo, ms: u64) -> bool;
    fn leave(&mut self);
}
