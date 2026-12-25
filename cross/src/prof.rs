//! Probe only: how often every platform call is made and how long it takes. Never part of a release.
use crate::platform::*;
use std::{collections::BTreeMap, sync::Mutex, time::Instant};

static SEEN: Mutex<BTreeMap<&'static str, (u32, f64)>> = Mutex::new(BTreeMap::new());
pub fn add(what: &'static str, ms: f64) { let mut s = SEEN.lock().unwrap(); let e = s.entry(what).or_default(); e.0 += 1; e.1 += ms; }
pub fn time<T>(what: &'static str, f: impl FnOnce() -> T) -> T { let t = Instant::now(); let r = f(); add(what, t.elapsed().as_secs_f64() * 1000.0); r }
pub fn say(what: &str, ms: f64) { let s = std::mem::take(&mut *SEEN.lock().unwrap()); eprintln!("PROF {what} {ms:.1} {}", s.iter().map(|(k, v)| format!("{k}={}/{:.1}", v.0, v.1)).collect::<Vec<_>>().join(" ")); }

pub struct Timed<P>(pub P);
impl<P: Platform> Platform for Timed<P> {
    type El = P::El;
    type Turn = P::Turn;
    fn apps(&mut self) -> Res<Vec<AppInfo>> { let host = &mut self.0; time("apps", || host.apps()) }
    fn launch(&mut self, name: &str, document: Option<&str>) -> Res<()> { let host = &mut self.0; time("launch", || host.launch(name, document)) }
    fn windows(&mut self, app: &AppInfo) -> Res<Vec<Window<Self::El>>> { let host = &mut self.0; time("windows", || host.windows(app)) }
    fn tree(&mut self, window: &Window<Self::El>, options: &ReadOptions) -> Res<Tree<Self::El>> { let host = &mut self.0; time("tree", || host.tree(window, options)) }
    fn alive(&mut self, e: &Self::El) -> bool { let host = &mut self.0; time("alive", || host.alive(e)) }
    fn rect(&mut self, e: &Self::El) -> Option<Rect> { let host = &mut self.0; time("rect", || host.rect(e)) }
    fn press(&mut self, e: &Self::El) -> Res<bool> { let host = &mut self.0; time("press", || host.press(e)) }
    fn menu(&mut self, w: &Window<Self::El>, path: &[&str]) -> bool { let host = &mut self.0; time("menu", || host.menu(w, path)) }
    fn show_menu(&mut self, e: &Self::El) -> bool { let host = &mut self.0; time("show_menu", || host.show_menu(e)) }
    fn focus(&mut self, w: &Window<Self::El>, e: &Self::El) -> bool { let host = &mut self.0; time("focus", || host.focus(w, e)) }
    fn choose_file(&mut self, window: u64, file: &str) -> bool { let host = &mut self.0; time("choose_file", || host.choose_file(window, file)) }
    fn select(&mut self, e: &Self::El) -> bool { let host = &mut self.0; time("select", || host.select(e)) }
    fn scroll_into_view(&mut self, e: &Self::El) -> bool { let host = &mut self.0; time("scroll_into_view", || host.scroll_into_view(e)) }
    fn far_row(&mut self, w: &Window<Self::El>, name: &str) -> Option<Self::El> { let host = &mut self.0; time("far_row", || host.far_row(w, name)) }
    fn text(&mut self, e: &Self::El) -> String { let host = &mut self.0; time("text", || host.text(e)) }
    fn set_text(&mut self, e: &Self::El, text: &str) -> bool { let host = &mut self.0; time("set_text", || host.set_text(e, text)) }
    fn insert_text(&mut self, w: &Window<Self::El>, text: &str) -> bool { let host = &mut self.0; time("insert_text", || host.insert_text(w, text)) }
    fn rename(&mut self, w: &Window<Self::El>, e: &Self::El, name: &str) -> Option<Res<String>> { let host = &mut self.0; time("rename", || host.rename(w, e, name)) }
    fn replace(&mut self, e: &Self::El, start: usize, len: usize, text: &str) -> bool { let host = &mut self.0; time("replace", || host.replace(e, start, len, text)) }
    fn select_text(&mut self, e: &Self::El, start: usize, len: usize) -> bool { let host = &mut self.0; time("select_text", || host.select_text(e, start, len)) }
    fn checked(&mut self, e: &Self::El) -> Option<bool> { let host = &mut self.0; time("checked", || host.checked(e)) }
    fn opens_to_write(&mut self, e: &Self::El) -> bool { let host = &mut self.0; time("opens_to_write", || host.opens_to_write(e)) }
    fn expand(&mut self, e: &Self::El, open: bool) -> bool { let host = &mut self.0; time("expand", || host.expand(e, open)) }
    fn number(&mut self, e: &Self::El) -> Option<(f64, f64, f64)> { let host = &mut self.0; time("number", || host.number(e)) }
    fn set_number(&mut self, e: &Self::El, v: f64) -> bool { let host = &mut self.0; time("set_number", || host.set_number(e, v)) }
    fn choose(&mut self, w: &Window<Self::El>, e: &Self::El, option: &str) -> Res<()> { let host = &mut self.0; time("choose", || host.choose(w, e, option)) }
    fn offers(&mut self, e: &Self::El) -> Vec<String> { let host = &mut self.0; time("offers", || host.offers(e)) }
    fn date(&mut self, e: &Self::El) -> Vec<Part<Self::El>> { let host = &mut self.0; time("date", || host.date(e)) }
    fn put_date(&mut self, w: &Window<Self::El>, e: &Self::El, when: &crate::dates::When) -> Option<bool> { let host = &mut self.0; time("put_date", || host.put_date(w, e, when)) }
    fn leave_box(&mut self, w: &Window<Self::El>, e: &Self::El) -> bool { let host = &mut self.0; time("leave_box", || host.leave_box(w, e)) }
    fn scroll_to(&mut self, e: &Self::El, fraction: f64) -> bool { let host = &mut self.0; time("scroll_to", || host.scroll_to(e, fraction)) }
    fn aimed(&mut self, e: Option<&Self::El>) { self.0.aimed(e) }
    fn begin_input(&mut self, w: &Window<Self::El>) -> Res<()> { let host = &mut self.0; time("begin_input", || host.begin_input(w)) }
    fn end_input(&mut self) { let host = &mut self.0; time("end_input", || host.end_input()) }
    fn mouse(&mut self, w: &Window<Self::El>, at: Point, what: Mouse, mods: Mods) -> Res<()> { let host = &mut self.0; time("mouse", || host.mouse(w, at, what, mods)) }
    fn caught_up(&mut self, w: &Window<Self::El>) -> bool { let host = &mut self.0; time("caught_up", || host.caught_up(w)) }
    fn key(&mut self, w: &Window<Self::El>, key: &str, mods: Mods) -> Res<()> { let host = &mut self.0; time("key", || host.key(w, key, mods)) }
    fn type_text(&mut self, w: &Window<Self::El>, text: &str) -> Res<()> { let host = &mut self.0; time("type_text", || host.type_text(w, text)) }
    fn turn(&self, name: &str, ms: u64) -> Option<Self::Turn> { let host = &self.0; time("turn", || host.turn(name, ms)) }
    fn front(&mut self) -> Option<u64> { let host = &mut self.0; time("front", || host.front()) }
    fn bring_to_front(&mut self, key: u64) -> bool { let host = &mut self.0; time("bring_to_front", || host.bring_to_front(key)) }
    fn belongs(&mut self, key: u64, app: &AppInfo) -> bool { let host = &mut self.0; time("belongs", || host.belongs(key, app)) }
    fn close(&mut self, w: &Window<Self::El>) -> bool { let host = &mut self.0; time("close", || host.close(w)) }
    fn place(&mut self, w: &Window<Self::El>, at: Option<Point>, size: Option<Point>) -> bool { let host = &mut self.0; time("place", || host.place(w, at, size)) }
    fn capture(&mut self, w: Option<&Window<Self::El>>) -> Res<Picture> { let host = &mut self.0; time("capture", || host.capture(w)) }
    fn origin(&mut self, key: u64) -> Option<Point> { let host = &mut self.0; time("origin", || host.origin(key)) }
    fn read_picture(&mut self, p: &Picture) -> Res<Vec<(String, Rect)>> { let host = &mut self.0; time("read_picture", || host.read_picture(p)) }
    fn hint(&mut self, app: &AppInfo) -> Option<String> { let host = &mut self.0; time("hint", || host.hint(app)) }
    fn quiet(&mut self, app: &AppInfo, ms: u64) { let host = &mut self.0; time("quiet", || host.quiet(app, ms)) }
    fn busy(&mut self, app: &AppInfo) -> bool { let host = &mut self.0; time("busy", || host.busy(app)) }
    fn enter(&mut self, app: &AppInfo, ms: u64) -> bool { let host = &mut self.0; time("enter", || host.enter(app, ms)) }
    fn leave(&mut self) { let host = &mut self.0; time("leave", || host.leave()) }
}
