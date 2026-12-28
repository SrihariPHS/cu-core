//! Windows: elements come from UI Automation, asked for in one call per window. Clicks and keys are posted to the
//! window they are meant for, so the user's mouse, keyboard and front window are not involved.
use crate::dates::When;
use crate::platform::*;
use crate::tidy::{head, number, tidy};
use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::hash::{Hash, Hasher};
use std::rc::Rc;
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};
use windows::core::{Interface, BOOL, BSTR, PCWSTR, PWSTR};
use windows::Win32::Foundation::*;
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS};
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::Storage::FileSystem::{GetFileVersionInfoSizeW, GetFileVersionInfoW, VerQueryValueW};
use windows::Win32::Storage::Xps::{PrintWindow, PRINT_WINDOW_FLAGS};
use windows::Win32::System::Com::*;
use windows::Win32::System::Console::SetConsoleOutputCP;
use windows::Win32::Globalization::{GetLocaleInfoEx, LOCALE_SSHORTDATE};
use windows::Win32::System::Diagnostics::Debug::{ReadProcessMemory, WriteProcessMemory};
use windows::Win32::System::Diagnostics::ToolHelp::*;
use windows::Win32::System::Memory::*;
use windows::Win32::System::Ole::SafeArrayDestroy;
use windows::Win32::System::Threading::*;
use windows::Win32::System::Variant::{VARENUM, VARIANT, VARIANT_0_0_0, VT_BOOL, VT_BSTR, VT_I4, VT_R8};
use windows::Win32::System::SystemInformation::GetLocalTime;
use windows::Win32::System::WindowsProgramming::QueryProcessCycleTime;
use windows::Win32::UI::Accessibility::*;
use windows::Win32::UI::Controls::{EM_REPLACESEL, EM_SETSEL, TBM_GETRANGEMAX, TBM_GETRANGEMIN, TBM_SETPOS};
use windows::Win32::UI::HiDpi::{SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};
use windows::Win32::UI::Input::KeyboardAndMouse::*;
use windows::Win32::UI::Shell::*;
use windows::Win32::UI::WindowsAndMessaging::*;

/// An element, or a plain window (`e` is None and the id holds its handle). Two are the same if UI Automation gives them the same id.
#[derive(Clone)]
pub struct El { id: Rc<[i32]>, e: Option<IUIAutomationElement> }
impl PartialEq for El { fn eq(&self, o: &Self) -> bool { self.id == o.id } }
impl Eq for El {}
impl Hash for El { fn hash<H: Hasher>(&self, h: &mut H) { self.id.hash(h) } }
impl std::fmt::Debug for El { fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { write!(f, "{:?}", self.id) } }
impl El {
    fn of(e: IUIAutomationElement) -> El { let kind = unsafe { e.CurrentControlType() }.unwrap_or_default(); El::new(e, kind) }
    /// Some apps give the id of what is gone to something else soon after, so its kind belongs to it.
    fn new(e: IUIAutomationElement, kind: UIA_CONTROLTYPE_ID) -> El {
        let mut id = unsafe { e.GetRuntimeId().map(|a| numbers(a)).unwrap_or_default() };
        id.push(kind.0);
        El { id: id.into(), e: Some(e) }
    }
    /// The Win32 window its id names, which can be gone while the element still answers.
    fn home(&self) -> Option<HWND> { if self.e.is_some() && self.id.len() > 2 && self.id[0] == 42 { Some(HWND(self.id[1] as isize as *mut _)) } else { None } }
    fn pattern<T: Interface>(&self, id: UIA_PATTERN_ID) -> Option<T> { unsafe { self.e.as_ref()?.GetCurrentPatternAs(id).ok() } }
    /// The Win32 control behind it, if it is one of its own.
    fn hwnd(&self) -> Option<HWND> { match &self.e { None => self.plain(), Some(e) => unsafe { e.CurrentNativeWindowHandle().ok() }.filter(|h| !h.is_invalid()) } }
    /// A standard slider is asked itself: UI Automation gives its place in percent, whatever its scale.
    fn trackbar(&self) -> Option<HWND> { self.hwnd().filter(|h| class(*h).to_lowercase().contains("trackbar")) }
    fn window(h: HWND) -> El { El { id: [0, h.0 as isize as i32].into(), e: None } }
    fn plain(&self) -> Option<HWND> { if self.e.is_none() { self.id.get(1).map(|h| HWND(*h as isize as *mut _)) } else { None } }
    fn framework(&self) -> String { unsafe { self.e.as_ref().and_then(|e| e.CurrentFrameworkId().ok()) }.map(|s| s.to_string()).unwrap_or_default() }
}

/// The numbers in a COM array, which is freed.
unsafe fn numbers(a: *mut SAFEARRAY) -> Vec<i32> {
    if a.is_null() { return vec![]; }
    let n = (*a).rgsabound[0].cElements as usize;
    let out = if (*a).pvData.is_null() { vec![] } else { std::slice::from_raw_parts((*a).pvData as *const i32, n).to_vec() };
    let _ = SafeArrayDestroy(a);
    out
}

pub fn prepare() { unsafe { let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2); let _ = SetConsoleOutputCP(65001); } }

const TBM_GETPOS: u32 = WM_USER;
const DTM_GETSYSTEMTIME: u32 = 0x1001;
const DTM_SETSYSTEMTIME: u32 = 0x1002;
const TCM_GETCURSEL: u32 = 0x130b;
const TCM_SETCURFOCUS: u32 = 0x1330;
const ANSWER: u32 = 3000; // milliseconds a window gets to answer a message: one that is only busy is not to be given up

/// A press on a page: when, what was written there before it, and whether pressing this never shows in that.
struct Press { el: El, at: Instant, said: Option<String>, mute: bool }

pub struct Windows {
    uia: IUIAutomation,
    /// A whole window in one question: with the rows in view only, or with all rows.
    view: Option<IUIAutomationCacheRequest>, all: Option<IUIAutomationCacheRequest>,
    /// Element by element, for when that is refused.
    step: Step,
    turn: Option<Turn>, guard: Guard,
    /// Text boxes drawn by their app have no focus of their own while in the background: this is where we type, per app.
    focus: HashMap<u32, El>,
    /// What went wrong with text that was put into a box without the keyboard.
    why: Option<String>,
    /// When something was last done to a page, which may answer by drawing itself anew.
    stirred: Cell<Option<Instant>>,
    /// The button of a page that was pressed last.
    pressed: Option<Press>,
    /// What the next click is meant for.
    aim: Option<El>,
    /// The window an act with `foreground` brought up. While it is in front, real input is used.
    front: Option<isize>,
    /// Browsers build their tree when first asked.
    woken: HashSet<u32>,
    work: RefCell<Work>, awake: Awake,
}

fn e<T>(r: windows::core::Result<T>, what: &str) -> Res<T> { r.map_err(|x| format!("{what}: {}", x.message())) }
fn wide(s: &str) -> Vec<u16> { s.encode_utf16().chain([0]).collect() }
fn key_of(h: HWND) -> u64 { h.0 as usize as u64 }
fn window_of(key: u64) -> HWND { HWND(key as usize as *mut _) }

// ---- windows and processes

fn title(h: HWND) -> String { unsafe { let mut b = [0u16; 512]; let n = GetWindowTextW(h, &mut b); String::from_utf16_lossy(&b[..n.max(0) as usize]) } }
fn class(h: HWND) -> String { unsafe { let mut b = [0u16; 256]; let n = GetClassNameW(h, &mut b); String::from_utf16_lossy(&b[..n.max(0) as usize]) } }
fn style(h: HWND) -> (u32, u32) { unsafe { (GetWindowLongW(h, GWL_STYLE) as u32, GetWindowLongW(h, GWL_EXSTYLE) as u32) } }
fn thread(h: HWND) -> (u32, u32) { unsafe { let mut pid = 0; let t = GetWindowThreadProcessId(h, Some(&mut pid)); (t, pid) } }

fn each_window(parent: Option<HWND>) -> Vec<HWND> {
    unsafe extern "system" fn add(h: HWND, l: LPARAM) -> BOOL { (*(l.0 as *mut Vec<HWND>)).push(h); true.into() }
    let mut out: Vec<HWND> = vec![];
    let l = LPARAM(&mut out as *mut _ as isize);
    unsafe { match parent { Some(p) => { let _ = EnumChildWindows(Some(p), Some(add), l); } None => { let _ = EnumWindows(Some(add), l); } } }
    out
}

/// Store apps are drawn inside a frame that belongs to another process: the app is the one inside.
fn app_pid(h: HWND) -> u32 {
    let pid = thread(h).1;
    if class(h) != "ApplicationFrameWindow" { return pid; }
    each_window(Some(h)).into_iter().find(|c| class(*c) == "Windows.UI.Core.CoreWindow").map_or(pid, |c| thread(c).1)
}

#[derive(Clone)]
struct Top { h: HWND, pid: u32, host: u32, title: String, popup: bool }

/// One program hosts the frames of every Store app, so while an app is still known by that host, its title has to agree too:
/// or Settings, just opened, would be taken for the Calculator that was there already.
fn belongs_to(t: &Top, app: &AppInfo) -> bool {
    if app.id.eq_ignore_ascii_case("ApplicationFrameHost") { t.host == app.pid && t.title == app.name } else { t.pid == app.pid }
}

/// Everything a person would see as a window or an open menu, topmost first.
fn tops() -> Vec<Top> {
    each_window(None).into_iter().filter_map(|h| unsafe {
        if !IsWindowVisible(h).as_bool() { return None; }
        let (s, x) = style(h);
        let mut cloaked = 0u32;
        let _ = DwmGetWindowAttribute(h, DWMWA_CLOAKED, &mut cloaked as *mut _ as *mut _, 4);
        if cloaked != 0 { return None; }
        let kind = class(h);
        if matches!(&*kind, "Progman" | "WorkerW" | "tooltips_class32" | "Shell_TrayWnd" | "IME" | "MSCTFIME UI" | "Windows.UI.Core.CoreWindow") { return None; }
        let t = title(h);
        let popup = matches!(&*kind, "#32768" | "ComboLBox") || (s & WS_POPUP.0 != 0 && s & WS_CAPTION.0 != WS_CAPTION.0 && x & WS_EX_APPWINDOW.0 == 0 && (x & (WS_EX_TOOLWINDOW.0 | WS_EX_NOACTIVATE.0) != 0 || t.is_empty()));
        let mut r = RECT::default();
        let _ = GetWindowRect(h, &mut r);
        if r.right - r.left < 4 || r.bottom - r.top < 4 { return None; }
        if t.is_empty() && !popup && x & WS_EX_TOOLWINDOW.0 != 0 { return None; }
        // `pid` is the process that draws a Store app's CoreWindow. The top-level
        // frame itself stays owned by ApplicationFrameHost while that process can
        // be replaced during startup, so retain the frame owner as a stable key.
        Some(Top { h, pid: app_pid(h), host: thread(h).1, title: t, popup })
    }).collect()
}

struct Process(HANDLE);
impl Process {
    fn open(pid: u32) -> Option<Process> { unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok().map(Process) } }
    fn cycles(&self) -> u64 { unsafe { let mut n = 0u64; let _ = QueryProcessCycleTime(self.0, &mut n); n } }
}
impl Drop for Process { fn drop(&mut self) { unsafe { let _ = CloseHandle(self.0); } } }

fn program(pid: u32) -> String {
    unsafe {
        let Some(p) = Process::open(pid) else { return String::new() };
        let (mut b, mut n) = ([0u16; 1024], 1024u32);
        if QueryFullProcessImageNameW(p.0, PROCESS_NAME_WIN32, PWSTR(b.as_mut_ptr()), &mut n).is_err() { return String::new(); }
        String::from_utf16_lossy(&b[..n as usize])
    }
}
fn stem(path: &str) -> String { path.rsplit(['\\', '/']).next().unwrap_or("").trim_end_matches(".exe").trim_end_matches(".EXE").to_string() }

/// What the program calls itself: "Google Chrome" for chrome.exe.
fn described(path: &str) -> Option<String> {
    unsafe {
        let p = wide(path);
        let n = GetFileVersionInfoSizeW(PCWSTR(p.as_ptr()), None);
        if n == 0 { return None; }
        let mut b = vec![0u8; n as usize];
        GetFileVersionInfoW(PCWSTR(p.as_ptr()), None, n, b.as_mut_ptr() as *mut _).ok()?;
        let (mut at, mut len) = (std::ptr::null_mut(), 0u32);
        let ask = wide("\\VarFileInfo\\Translation");
        if !VerQueryValueW(b.as_ptr() as *const _, PCWSTR(ask.as_ptr()), &mut at, &mut len).as_bool() || len < 4 { return None; }
        let lang = std::slice::from_raw_parts(at as *const u16, 2);
        let ask = wide(&format!("\\StringFileInfo\\{:04x}{:04x}\\FileDescription", lang[0], lang[1]));
        if !VerQueryValueW(b.as_ptr() as *const _, PCWSTR(ask.as_ptr()), &mut at, &mut len).as_bool() || len < 2 { return None; }
        let s = String::from_utf16_lossy(std::slice::from_raw_parts(at as *const u16, len as usize - 1));
        Some(s.trim().trim_end_matches('\0').to_string()).filter(|s| !s.is_empty())
    }
}

fn gui(h: HWND) -> GUITHREADINFO { unsafe { let mut g = GUITHREADINFO { cbSize: std::mem::size_of::<GUITHREADINFO>() as u32, ..Default::default() }; let _ = GetGUIThreadInfo(thread(h).0, &mut g); g } }

fn frame(h: HWND) -> Rect {
    unsafe {
        let mut r = RECT::default();
        // Without the invisible border Windows adds for resizing.
        if DwmGetWindowAttribute(h, DWMWA_EXTENDED_FRAME_BOUNDS, &mut r as *mut _ as *mut _, 16).is_err() || r.right <= r.left { let _ = GetWindowRect(h, &mut r); }
        rect(r)
    }
}
fn rect(r: RECT) -> Rect { Rect { x: r.left as f64, y: r.top as f64, w: (r.right - r.left) as f64, h: (r.bottom - r.top) as f64 } }

/// Send a message and wait for the answer, but not for a window that hangs.
fn send(h: HWND, m: u32, w: usize, l: isize) -> Option<isize> {
    unsafe { let mut out = 0usize; if SendMessageTimeoutW(h, m, WPARAM(w), LPARAM(l), SMTO_ABORTIFHUNG, ANSWER, Some(&mut out)).0 == 0 { None } else { Some(out as isize) } }
}
fn track(h: HWND) -> Option<(f64, f64, f64)> { let n = |m| send(h, m, 0, 0).map(|v| v as f64); Some((n(TBM_GETPOS)?, n(TBM_GETRANGEMIN)?, n(TBM_GETRANGEMAX)?)).filter(|v| v.2 > v.1) }
/// Wait until `h` has worked off all that was posted to it before, at most `ms` as long as it does not get to it. What is posted waits in
/// line behind that, and it is lost without a word if the window is taken away first, as by an app that draws its screen anew. A mark that
/// no app looks at goes through the same line. False if the window is gone by then.
fn caught_up(h: HWND, ms: u64) -> bool {
    const ACTIVE: usize = 4 << 16;
    let marked = || send(h, WM_QUERYUISTATE, 0, 0).map(|s| s as usize & 4 != 0);
    let Some(was) = marked() else { return unsafe { IsWindow(Some(h)) }.as_bool() };
    if post(h, WM_UPDATEUISTATE, ACTIVE | if was { 2 } else { 1 }, 0).is_err() { return unsafe { IsWindow(Some(h)) }.as_bool(); }
    let end = Instant::now() + Duration::from_millis(ms);
    while marked() == Some(was) && Instant::now() < end { std::thread::sleep(Duration::from_millis(1)); }
    unsafe { IsWindow(Some(h)) }.as_bool()
}
fn post(h: HWND, m: u32, w: usize, l: isize) -> Res<()> { e(unsafe { PostMessageW(Some(h), m, WPARAM(w), LPARAM(l)) }, "the window does not take input (it may run as administrator)") }

/// How hard an app works, from the processor time its processes use: a browser has one for every page.
#[derive(Default)]
struct Work { of: u32, all: Vec<Process>, found: Option<Instant>, was: Vec<u64>, at: Option<(Instant, u64)>, tireless: HashMap<u32, Instant> }
impl Work {
    /// What each of them used since the last look, as a share of one processor.
    fn look(&mut self, pid: u32) -> Vec<f64> {
        if self.of != pid || self.found.is_none_or(|t| t.elapsed() > Duration::from_secs(1)) {
            self.all = family(pid).into_iter().filter_map(Process::open).collect();
            (self.of, self.found, self.at) = (pid, Some(Instant::now()), None);
            self.was = self.all.iter().map(|p| p.cycles()).collect();
        }
        let now: Vec<u64> = self.all.iter().map(|p| p.cycles()).collect();
        let clock = clock();
        let gone = self.at.map_or(0, |t| clock.wrapping_sub(t.1)) as f64;
        let used = now.iter().zip(&self.was).map(|(n, w)| if gone > 0.0 { n.saturating_sub(*w) as f64 / gone } else { 0.0 }).collect();
        (self.was, self.at) = (now, Some((Instant::now(), clock)));
        used
    }
    /// A game or a page full of moving things never rests: waiting for that is no use, so for a while nobody does.
    fn never_rests(&self, pid: u32) -> bool { self.tireless.get(&pid).is_some_and(|t| t.elapsed() < Duration::from_secs(20)) }
}
/// What processor time is counted in: a steady rate, whatever speed the processor runs at.
#[cfg(target_arch = "x86_64")]
fn clock() -> u64 { unsafe { std::arch::x86_64::_rdtsc() } }
#[cfg(not(target_arch = "x86_64"))]
fn clock() -> u64 { static START: std::sync::OnceLock<Instant> = std::sync::OnceLock::new(); START.get_or_init(Instant::now).elapsed().as_nanos() as u64 * 3 }

/// This process and those it started.
fn family(pid: u32) -> Vec<u32> {
    let mut all = vec![pid];
    unsafe {
        let Ok(list) = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) else { return all };
        let mut p = PROCESSENTRY32W { dwSize: std::mem::size_of::<PROCESSENTRY32W>() as u32, ..Default::default() };
        let mut pairs = vec![];
        let mut more = Process32FirstW(list, &mut p).is_ok();
        while more { pairs.push((p.th32ParentProcessID, p.th32ProcessID)); more = Process32NextW(list, &mut p).is_ok(); }
        let _ = CloseHandle(list);
        let mut i = 0;
        while i < all.len() && all.len() < 200 { let of = all[i]; all.extend(pairs.iter().filter(|(up, p)| *up == of && *p != of && *p != pid).map(|x| x.1)); i += 1; }
    }
    all
}
/// Does the app look at what it is sent? One that is held up uses no processor time either.
fn answers(h: HWND) -> bool { unsafe { SendMessageTimeoutW(h, WM_NULL, WPARAM(0), LPARAM(0), SMTO_ABORTIFHUNG, 25, None).0 != 0 } }

/// An app that has nothing to do uses no processor time. That holds for every toolkit, and needs nothing from the app.
fn settle(pid: u32, ms: u64) {
    let Some(p) = Process::open(pid) else { return };
    let (end, mut was, mut calm) = (Instant::now() + Duration::from_millis(ms), p.cycles(), 0);
    while calm < 3 && Instant::now() < end {
        std::thread::sleep(Duration::from_millis(5));
        let now = p.cycles();
        if now.wrapping_sub(was) < 300_000 { calm += 1 } else { calm = 0 }
        was = now;
    }
}

// ---- taking turns

/// A named mutex: it frees itself if its owner dies.
pub struct Turn(HANDLE);
impl Turn {
    fn take(name: &str, ms: u64) -> Option<Turn> {
        unsafe {
            let n = wide(&format!("Local\\cu-{name}"));
            let h = CreateMutexW(None, false, PCWSTR(n.as_ptr())).ok()?;
            let end = Instant::now() + Duration::from_millis(ms);
            // Whoever has waited longest is next, but only as long as it stays in the queue: so it waits in one go, and is woken to stop.
            loop {
                let left = end.saturating_duration_since(Instant::now()).as_millis().max(5) as u32;
                match WaitForMultipleObjects(&[h, bell()], false, left) {
                    WAIT_OBJECT_0 | WAIT_ABANDONED => return Some(Turn(h)),
                    WAIT_TIMEOUT if Instant::now() < end => {}
                    _ => { let _ = CloseHandle(h); return None; }
                }
            }
        }
    }
}
/// Set from when the agent is told to stop until it has.
fn bell() -> HANDLE {
    static BELL: std::sync::OnceLock<isize> = std::sync::OnceLock::new();
    HANDLE(*BELL.get_or_init(|| unsafe { CreateEventW(None, true, false, None) }.map_or(0, |h| h.0 as isize)) as *mut _)
}
pub fn ring(on: bool) { unsafe { let _ = if on { SetEvent(bell()) } else { ResetEvent(bell()) }; } }
/// Agents read their windows one after another. Together they slow each other down by far more than they save: a window with a list of
/// 500 files took 0.3 s for one agent and 8 to 12 s for five at once, until Windows gave up and the window seemed to have nothing in it.
/// After a while without a turn it is read all the same: an app that hangs must not stop the agents in the others.
fn reader(h: HWND) -> Option<Turn> {
    if std::env::var_os("CU_READERS").is_some_and(|n| n == "0") || !answers(h) { return None; }
    Turn::take("read", 4000)
}
impl Drop for Turn { fn drop(&mut self) { unsafe { let _ = ReleaseMutex(self.0); let _ = CloseHandle(self.0); } } }

// ---- keeping the user's window in front

#[derive(Default)]
struct Watch { until: Option<Instant>, pid: u32, name: String,
    /// The window of the user that is to stay in front. 0: an agent was asked to work there, and `front` is its window.
    user: isize, focus: isize, front: isize, known: HashSet<isize>, quit: bool }
impl Watch { fn armed(&self) -> bool { self.until.is_some_and(|t| t > Instant::now()) } }

/// While this holds, no program can put itself in front. Windows lifts it by itself when the user clicks another window or presses
/// Alt, and says no to whoever asks while it holds, also to the one who has it: so it is let go first, and taken again. Only who made
/// the last input may have it, so if need be this makes one that does nothing.
fn lock_front() -> bool {
    let mut held = HELD.lock().unwrap();
    let lock = || unsafe { LockSetForegroundWindow(LSFW_LOCK) }.is_ok();
    let ok = lock() || { let _ = unsafe { LockSetForegroundWindow(LSFW_UNLOCK) }; lock() } || { unsafe { SendInput(&[INPUT { r#type: INPUT_MOUSE, ..Default::default() }], std::mem::size_of::<INPUT>() as i32) }; lock() };
    let name = wide("Local\\cu-front-is-locked");
    // Another agent may have it: that is as good.
    if !ok { return unsafe { OpenEventW(SYNCHRONIZATION_SYNCHRONIZE, false, PCWSTR(name.as_ptr())) }.map(|h| unsafe { let _ = CloseHandle(h); }).is_ok() || { if std::env::var_os("CU_TRACE").is_some() { eprintln!("the front could not be locked"); } false }; }
    if held.is_none() { *held = unsafe { CreateEventW(None, true, false, PCWSTR(name.as_ptr())) }.ok().map(|h| h.0 as isize); }
    true
}
fn unlock_front() {
    let mut held = HELD.lock().unwrap();
    let _ = unsafe { LockSetForegroundWindow(LSFW_UNLOCK) };
    if let Some(h) = held.take() { let _ = unsafe { CloseHandle(HANDLE(h as *mut _)) }; }
}
/// For as long as this agent holds the front: a sign that others can see.
static HELD: Mutex<Option<isize>> = Mutex::new(None);

/// Some apps bring themselves to the front when an agent's step opens a window. While armed, this gives the front back
/// to the user within a few milliseconds, unless the user did it: a click, or a key with Alt, Ctrl or Windows.
struct Guard(Arc<(Mutex<Watch>, Condvar)>);
impl Guard {
    fn new() -> Guard {
        let shared = Arc::new((Mutex::new(Watch::default()), Condvar::new()));
        let theirs = shared.clone();
        std::thread::spawn(move || {
            let (mut acted, mut told) = (Instant::now(), 0);
            let trace = std::env::var_os("CU_TRACE").is_some();
            loop {
                {
                    let mut s = theirs.0.lock().unwrap();
                    if !s.armed() || s.quit { unlock_front(); }
                    while !s.armed() && !s.quit { s = theirs.1.wait(s).unwrap(); }
                    if s.quit { return; }
                    if [VK_LBUTTON, VK_RBUTTON, VK_MENU, VK_CONTROL, VK_LWIN, VK_RWIN].iter().any(|k| unsafe { GetAsyncKeyState(k.0 as i32) } as u16 & 0x8000 != 0) { acted = Instant::now(); }
                    let now = unsafe { GetForegroundWindow() };
                    if now.0 as isize != s.user {
                        let pid = (!now.is_invalid()).then(|| app_pid(now)).unwrap_or(0);
                        let agents = now.is_invalid() || (s.pid != 0 && pid == s.pid) || (!s.name.is_empty() && !s.known.contains(&(now.0 as isize)) && {
                            // Store apps often expose ApplicationFrameHost as
                            // the window process, so its executable name does
                            // not identify the app. The new frame's title does.
                            let n = stem(&program(pid)).to_lowercase();
                            let t = title(now).to_lowercase();
                            (!n.is_empty() && (n.contains(&s.name) || s.name.contains(&n))) || (!t.is_empty() && (t.contains(&s.name) || s.name.contains(&t)))
                        });
                        let user = HWND(s.user as *mut _);
                        if trace && told != now.0 as isize { told = now.0 as isize; eprintln!("{} front went to {} \"{}\" ({})", tick(), class(now), said(now), if agents { "an agent's app" } else { "not an agent's" }); }
                        if agents && s.user != 0 && acted.elapsed() > Duration::from_millis(15) && unsafe { IsWindowVisible(user).as_bool() } {
                            // Unless another agent was asked to work in front just now: it gives the front back itself.
                            if Turn::take("front", 0).is_some() {
                                unlock_front();
                                let ok = restore_user(user, HWND(s.focus as *mut _));
                                if trace { eprintln!("{} the guard gives the front and focus back{}", tick(), if ok { "" } else { ", which did not work" }); }
                                lock_front();
                                if !now.is_invalid() { unsafe { let _ = SetWindowPos(now, Some(user), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS); } }
                            }
                        } else if !(agents && s.user == 0) { s.user = now.0 as isize; s.focus = (!now.is_invalid()).then(|| gui(now).hwndFocus.0 as isize).unwrap_or(0); }
                    } else {
                        told = 0;
                        // The front can be the user's window with the keyboard in none of its controls, after an app took it for a
                        // moment: then it goes back to the control that had it. When another control has it, somebody put it there,
                        // the user or an agent that works in front, and that is the one to remember.
                        let (user, wanted) = (HWND(s.user as *mut _), HWND(s.focus as *mut _));
                        let actual = gui(user).hwndFocus;
                        if s.user != 0 && actual != wanted {
                            if !actual.is_invalid() && (actual != user || wanted.is_invalid()) { s.focus = actual.0 as isize; }
                            else if acted.elapsed() > Duration::from_millis(15) && Turn::take("front", 0).is_some() && restore_focus(user, wanted) && trace {
                                eprintln!("{} the guard restores the user's keyboard focus", tick());
                            }
                        }
                    }
                }
                std::thread::sleep(Duration::from_millis(3));
            }
        });
        Guard(shared)
    }
    fn arm(&self, pid: u32, name: &str, time: Duration) {
        let mut s = self.0 .0.lock().unwrap();
        let armed = s.armed();
        // Nobody has it for a moment while it goes from one to another: then it is still the one from before.
        if !armed {
            let now = unsafe { GetForegroundWindow() };
            if !now.is_invalid() { s.user = now.0 as isize; s.focus = gui(now).hwndFocus.0 as isize; }
            if s.user == s.front { s.user = 0; s.focus = 0; }
            s.known = each_window(None).iter().map(|h| h.0 as isize).collect();
            s.name.clear();
        }
        if pid != 0 || !armed { s.pid = pid; }
        if !name.is_empty() { s.name = name.to_lowercase(); }
        s.until = Some(Instant::now() + time);
        lock_front();
        self.0 .1.notify_one();
    }
    /// From now on `key` is in front: for an agent, or given `back` to the user. Which of the two cannot be told from the window: an agent
    /// can have been asked to bring up the one that the user is in now.
    /// Returns the window that the front was taken back from.
    fn stand_down(&self, key: isize, back: bool) -> Option<HWND> {
        let mut s = self.0 .0.lock().unwrap();
        s.until = None;
        let was = std::mem::replace(&mut s.front, if back { 0 } else { key });
        Some(HWND(was as *mut _)).filter(|h| back && !h.is_invalid())
    }
}
impl Drop for Guard { fn drop(&mut self) { self.0 .0.lock().unwrap().quit = true; self.0 .1.notify_one(); } }

// ---- keeping covered pages alive

/// A browser puts the page of a window that is covered completely to sleep: it is not drawn, its clocks stand still and it is not
/// described. It does not while the taskbar shows its small pictures of windows, and hears of those from the system. So a window
/// that is never shown, of the same kind as those pictures, is announced while an agent is at work, and taken back when it is not.
struct Awake(Arc<Mutex<Option<Instant>>>, isize);
impl Awake {
    fn new() -> Awake {
        unsafe extern "system" fn plain(h: HWND, m: u32, a: WPARAM, b: LPARAM) -> LRESULT { DefWindowProcW(h, m, a, b) }
        let h = unsafe {
            let name = wide("TaskListThumbnailWnd");
            RegisterClassW(&WNDCLASSW { lpfnWndProc: Some(plain), lpszClassName: PCWSTR(name.as_ptr()), ..Default::default() });
            CreateWindowExW(WINDOW_EX_STYLE(0), PCWSTR(name.as_ptr()), None, WS_POPUP, 0, 0, 0, 0, Some(HWND_MESSAGE), None, None, None).unwrap_or_default().0 as isize
        };
        let last: Arc<Mutex<Option<Instant>>> = Arc::default();
        let theirs = Arc::downgrade(&last);
        std::thread::spawn(move || while let Some(last) = theirs.upgrade() {
            { let mut t = last.lock().unwrap(); if t.is_some_and(|t| t.elapsed() > Duration::from_secs(60)) { *t = None; Awake::say(h, EVENT_OBJECT_HIDE); } }
            drop(last);
            std::thread::sleep(Duration::from_secs(5));
        });
        Awake(last, h)
    }
    fn say(h: isize, what: u32) { unsafe { NotifyWinEvent(what, HWND(h as *mut _), OBJID_WINDOW.0, 0) } }
    /// True if pages may have been asleep until now.
    fn call(&self) -> bool { Awake::say(self.1, EVENT_OBJECT_SHOW); self.0.lock().unwrap().replace(Instant::now()).is_none() }
}
impl Drop for Awake { fn drop(&mut self) { if self.0.lock().unwrap().take().is_some() { Awake::say(self.1, EVENT_OBJECT_HIDE); } } }

/// The app whose window the real mouse would touch at this place, if it is not `ours`.
fn covered(ours: HWND, at: Point) -> Option<String> {
    let hit = unsafe { GetAncestor(WindowFromPoint(POINT { x: at.x.round() as i32, y: at.y.round() as i32 }), GA_ROOT) };
    let pid = app_pid(hit);
    let r = frame(ours);
    // The mouse would stop at the edge of the screen and press what is there.
    if hit.is_invalid() || hit != ours && pid != app_pid(ours) && !(at.x >= r.x && at.y >= r.y && at.x < r.x + r.w && at.y < r.y + r.h) { return Some("it is out of view: something else".into()); }
    if hit == ours || pid == app_pid(ours) { return None; }
    let path = program(pid);
    Some(described(&path).unwrap_or_else(|| stem(&path))).filter(|n| !n.is_empty()).or(Some("another window".into()))
}

/// For the trace.
fn tick() -> u32 { unsafe { windows::Win32::System::SystemInformation::GetTickCount() } }
/// Bring an app to the front together with it. Otherwise it only hears later that it is there, and one that is just drawing itself anew
/// loses the front again, so that the user's window has it for a blink in between. Not one that hangs, which would hold us up.
fn join_front(h: HWND) -> bool {
    unsafe {
        if IsIconic(h).as_bool() || send(h, WM_NULL, 0, 0).is_none() { return false; }
        let (me, there) = (GetCurrentThreadId(), thread(h).0);
        if there == me || !AttachThreadInput(me, there, true).as_bool() { return false; }
        let ok = SetForegroundWindow(h).as_bool() && GetForegroundWindow() == h;
        let _ = AttachThreadInput(me, there, false);
        if !ok && std::env::var_os("CU_TRACE").is_some() { eprintln!("{} the front was not taken at once", tick()); }
        ok
    }
}
fn to_front(h: HWND) -> bool {
    unsafe {
        if IsIconic(h).as_bool() { let _ = ShowWindow(h, SW_RESTORE); }
        let before = GetForegroundWindow();
        if SetForegroundWindow(h).as_bool() {
            // Granted, but nobody has the front until an app that is busy gets to it. To insist meanwhile gives it back to the window before.
            // And if a third one is there now, somebody has chosen that.
            for i in 0..140 { let now = GetForegroundWindow(); if now == h { return true; } if now != before && !now.is_invalid() && thread(now).1 != thread(h).1 { return false; } if i >= 20 && !now.is_invalid() { break; } std::thread::sleep(Duration::from_millis(5)); }
        }
        // Windows lets a process choose the front window if it has the input of the one that is there, or made the last input.
        let (me, there) = (GetCurrentThreadId(), thread(GetForegroundWindow()).0);
        let joined = there != 0 && there != me && AttachThreadInput(me, there, true).as_bool();
        let _ = BringWindowToTop(h);
        let mut done = SetForegroundWindow(h).as_bool() && GetForegroundWindow() == h;
        if joined { let _ = AttachThreadInput(me, there, false); }
        if !done { SendInput(&[INPUT { r#type: INPUT_MOUSE, ..Default::default() }], std::mem::size_of::<INPUT>() as i32); let _ = SetForegroundWindow(h); }
        let there = || (0..40).any(|_| GetForegroundWindow() == h || { std::thread::sleep(Duration::from_millis(5)); false });
        done = there();
        // Giving the front back can be refused where taking it was not. A tap of Alt is the way Windows accepts from anyone.
        if !done { strike(VK_MENU.0, false, true); let _ = SetForegroundWindow(h); strike(VK_MENU.0, false, false); done = there(); }
        done
    }
}

/// Restore the exact foreground window and control captured before a
/// background launch. SetForegroundWindow alone leaves many apps with their
/// keyboard on the frame or nowhere at all, so restore the child focus through
/// a temporary input-thread attachment as well.
fn restore_user(user: HWND, focus: HWND) -> bool {
    unsafe {
        if user.is_invalid() || !IsWindow(Some(user)).as_bool() { return false; }
        if !join_front(user) && !to_front(user) { return false; }
        if !focus.is_invalid() && IsWindow(Some(focus)).as_bool() && (focus == user || IsChild(user, focus).as_bool()) {
            let (me, there) = (GetCurrentThreadId(), thread(focus).0);
            let joined = me != there && AttachThreadInput(me, there, true).as_bool();
            let _ = SetFocus(Some(focus));
            if joined { let _ = AttachThreadInput(me, there, false); }
        }
        GetForegroundWindow() == user
    }
}

fn restore_focus(user: HWND, focus: HWND) -> bool {
    unsafe {
        if user.is_invalid() || focus.is_invalid() || !IsWindow(Some(user)).as_bool() || !IsWindow(Some(focus)).as_bool() || !(focus == user || IsChild(user, focus).as_bool()) { return false; }
        let (me, there) = (GetCurrentThreadId(), thread(focus).0);
        let joined = me != there && AttachThreadInput(me, there, true).as_bool();
        let _ = SetFocus(Some(focus));
        if joined { let _ = AttachThreadInput(me, there, false); }
        gui(user).hwndFocus == focus
    }
}

// ---- reading

#[rustfmt::skip]
const PROPERTIES: [UIA_PROPERTY_ID; 34] = [UIA_RuntimeIdPropertyId, UIA_NamePropertyId, UIA_ControlTypePropertyId, UIA_IsEnabledPropertyId, UIA_IsOffscreenPropertyId, UIA_HasKeyboardFocusPropertyId, UIA_HelpTextPropertyId,
    UIA_ClassNamePropertyId, UIA_NativeWindowHandlePropertyId, UIA_IsPasswordPropertyId, UIA_FrameworkIdPropertyId, UIA_IsKeyboardFocusablePropertyId, UIA_BoundingRectanglePropertyId, UIA_AriaRolePropertyId,
    UIA_IsValuePatternAvailablePropertyId, UIA_ValueValuePropertyId, UIA_ValueIsReadOnlyPropertyId, UIA_IsTogglePatternAvailablePropertyId, UIA_ToggleToggleStatePropertyId, UIA_IsSelectionItemPatternAvailablePropertyId, UIA_SelectionItemIsSelectedPropertyId,
    UIA_IsExpandCollapsePatternAvailablePropertyId, UIA_ExpandCollapseExpandCollapseStatePropertyId, UIA_IsRangeValuePatternAvailablePropertyId, UIA_RangeValueValuePropertyId, UIA_RangeValueMinimumPropertyId, UIA_RangeValueMaximumPropertyId,
    UIA_IsTextPatternAvailablePropertyId, UIA_GridRowCountPropertyId, UIA_IsInvokePatternAvailablePropertyId, UIA_IsGridItemPatternAvailablePropertyId, UIA_GridItemColumnPropertyId, UIA_AriaPropertiesPropertyId, UIA_IsSelectionPatternAvailablePropertyId];

/// An element with what it said when asked, and how to get to its children if they did not come along with it.
struct Seen<'a>(IUIAutomationElement, Option<&'a Step>);
struct Step { walk: IUIAutomationTreeWalker, ask: IUIAutomationCacheRequest }
impl<'a> Seen<'a> {
    fn get(&self, p: UIA_PROPERTY_ID) -> VARIANT { unsafe { self.0.GetCachedPropertyValue(p).unwrap_or_default() } }
    /// The value itself, if it has this type.
    fn raw<T>(&self, p: UIA_PROPERTY_ID, t: VARENUM, f: impl Fn(&VARIANT_0_0_0) -> T) -> Option<T> { let v = self.get(p); unsafe { let v = &v.Anonymous.Anonymous; (v.vt == t).then(|| f(&v.Anonymous)) } }
    fn text(&self, p: UIA_PROPERTY_ID) -> String { self.raw(p, VT_BSTR, |v| unsafe { v.bstrVal.to_string() }).unwrap_or_default() }
    fn yes(&self, p: UIA_PROPERTY_ID) -> bool { self.raw(p, VT_BOOL, |v| unsafe { v.boolVal.as_bool() }).unwrap_or(false) }
    fn int(&self, p: UIA_PROPERTY_ID) -> i32 { self.raw(p, VT_I4, |v| unsafe { v.lVal }).unwrap_or(0) }
    fn num(&self, p: UIA_PROPERTY_ID) -> f64 { self.raw(p, VT_R8, |v| unsafe { v.dblVal }).unwrap_or(0.0) }
    fn kind(&self) -> UIA_CONTROLTYPE_ID { UIA_CONTROLTYPE_ID(self.int(UIA_ControlTypePropertyId)) }
    fn children(&self) -> Vec<Seen<'a>> {
        unsafe {
            let Some(by) = self.1 else { return self.0.GetCachedChildren().and_then(|a| Ok((0..a.Length()?).filter_map(|i| a.GetElement(i).ok().map(|x| Seen(x, None))).collect())).unwrap_or_default() };
            let mut out = vec![];
            let mut next = by.walk.GetFirstChildElementBuildCache(&self.0, &by.ask);
            while let (Ok(x), true) = (next, out.len() < 2000) { next = by.walk.GetNextSiblingElementBuildCache(&x, &by.ask); out.push(Seen(x, self.1)); }
            out
        }
    }
}

#[allow(non_upper_case_globals)]
fn role(s: &Seen, web: bool) -> &'static str {
    let can = |p| s.yes(p);
    match s.kind() {
        UIA_ButtonControlTypeId if can(UIA_IsTogglePatternAvailablePropertyId) => "CheckBox",
        UIA_ButtonControlTypeId | UIA_HeaderItemControlTypeId => "Button",
        UIA_SplitButtonControlTypeId => "MenuButton", UIA_CheckBoxControlTypeId => "CheckBox", UIA_RadioButtonControlTypeId => "RadioButton", UIA_ComboBoxControlTypeId => "PopUpButton",
        // Some words of a page are given out as a box: one that is not to be written in, nor takes the caret.
        UIA_EditControlTypeId if matches!(&*s.text(UIA_FrameworkIdPropertyId), "Chrome" | "Gecko") && can(UIA_IsEnabledPropertyId) && !can(UIA_IsKeyboardFocusablePropertyId) && (can(UIA_ValueIsReadOnlyPropertyId) || !can(UIA_IsValuePatternAvailablePropertyId)) => "Text",
        UIA_EditControlTypeId => if can(UIA_IsValuePatternAvailablePropertyId) || can(UIA_IsTextPatternAvailablePropertyId) { if multiline(s) { "TextArea" } else { "TextField" } } else { "Text" },
        UIA_DocumentControlTypeId => if web || matches!(&*s.text(UIA_FrameworkIdPropertyId), "Chrome" | "Gecko") { "WebArea" } else { "TextArea" },
        UIA_HyperlinkControlTypeId => "Link", UIA_ImageControlTypeId => "Image", UIA_ListControlTypeId | UIA_TreeControlTypeId => "List", UIA_DataGridControlTypeId | UIA_TableControlTypeId => "Table",
        // Browsers call the cells of a table what they call its rows.
        UIA_DataItemControlTypeId if can(UIA_IsGridItemPatternAvailablePropertyId) && matches!(&*s.text(UIA_FrameworkIdPropertyId), "Chrome" | "Gecko") => "Cell",
        UIA_CustomControlTypeId if can(UIA_IsGridItemPatternAvailablePropertyId) => "Cell",
        UIA_ListItemControlTypeId | UIA_DataItemControlTypeId | UIA_TreeItemControlTypeId => "Row", UIA_MenuControlTypeId => "Menu", UIA_MenuBarControlTypeId => "MenuBar", UIA_MenuItemControlTypeId => "MenuItem",
        UIA_ProgressBarControlTypeId => "Progress", UIA_SliderControlTypeId => "Slider", UIA_SpinnerControlTypeId => "Stepper", UIA_TabControlTypeId => "TabGroup", UIA_TabItemControlTypeId => "Tab",
        UIA_TextControlTypeId => if s.text(UIA_AriaRolePropertyId) == "heading" { "Heading" } else { "Text" }, UIA_WindowControlTypeId => "Window",
        _ if matches!(&*s.text(UIA_AriaRolePropertyId), "dialog" | "alertdialog") => "Window",
        _ => "Group",
    }
}
fn multiline(s: &Seen) -> bool { s.text(UIA_AriaPropertiesPropertyId).contains("multiline=true") || { let h = HWND(s.int(UIA_NativeWindowHandlePropertyId) as isize as *mut _); !h.is_invalid() && style(h).0 & 4 != 0 } }

/// Asks for more than an app of 20,000 elements would have.
struct Limit { left: usize, end: Instant, partial: bool,
    /// Names that UI Automation got wrong, and what they are.
    names: HashMap<String, String> }

#[allow(non_upper_case_globals)]
impl Windows {
    pub fn new() -> Res<Self> {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
            let uia: IUIAutomation = e(CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER).or_else(|_| CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)), "UI Automation is not available")?;
            // An app that hangs must not hang us.
            if let Ok(a) = uia.cast::<IUIAutomation2>() { let _ = a.SetConnectionTimeout(2000); let _ = a.SetTransactionTimeout(3000); }
            // Left on, every press and every value set also gives that control the focus, and its window the front.
            if let Ok(a) = uia.cast::<IUIAutomation2>() { let _ = a.SetAutoSetFocus(false); }
            let control = || uia.CreatePropertyCondition(UIA_IsControlElementPropertyId, &VARIANT::from(true));
            let ask = || -> windows::core::Result<IUIAutomationCacheRequest> { let r = uia.CreateCacheRequest()?; for p in PROPERTIES { let _ = r.AddProperty(p); } Ok(r) };
            let request = |everything: bool| -> windows::core::Result<IUIAutomationCacheRequest> {
                let r = ask()?;
                r.SetTreeScope(TreeScope_Subtree)?;
                let control = control()?;
                if everything { r.SetTreeFilter(&control)?; return Ok(r); }
                // Rows out of view are left out by the app itself: a list of 10,000 files costs no more than one of 30.
                let of = |t: UIA_CONTROLTYPE_ID| uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(t.0));
                let rows = uia.CreateOrCondition(&uia.CreateOrCondition(&of(UIA_ListItemControlTypeId)?, &of(UIA_DataItemControlTypeId)?)?, &of(UIA_TreeItemControlTypeId)?)?;
                let hidden = uia.CreateAndCondition(&rows, &uia.CreatePropertyCondition(UIA_IsOffscreenPropertyId, &VARIANT::from(true))?)?;
                // Not in WPF, which makes only the rows it shows, nor the items of a list on a page, which are as much a part of it as
                // all else below the fold.
                let made = |by: &str| uia.CreatePropertyCondition(UIA_FrameworkIdPropertyId, &VARIANT::from(BSTR::from(by)));
                let shown = uia.CreateOrCondition(&made("WPF")?, &uia.CreateAndCondition(&of(UIA_ListItemControlTypeId)?, &uia.CreateOrCondition(&made("Chrome")?, &made("Gecko")?)?)?)?;
                let hidden = uia.CreateAndCondition(&hidden, &uia.CreateNotCondition(&shown)?)?;
                r.SetTreeFilter(&uia.CreateAndCondition(&control, &uia.CreateNotCondition(&hidden)?)?)?;
                Ok(r)
            };
            let step = Step { walk: e(control().and_then(|c| uia.CreateTreeWalker(&c)), "UI Automation")?, ask: e(ask(), "UI Automation")? };
            let all = request(true).ok();
            let view = request(false).ok().or_else(|| all.clone());
            Ok(Windows { uia, view, all, step, turn: None, guard: Guard::new(), focus: HashMap::new(), why: None, stirred: Cell::new(None), pressed: None, aim: None, front: None, woken: HashSet::new(), work: RefCell::default(), awake: Awake::new() })
        }
    }

    /// Text typed into the box of a drop-down that has one. None if it can only be picked from.
    /// Its text can be set in other ways, but then its window is not told: a Save dialog shows the name and saves under the old one.
    fn type_into_combo(&mut self, w: &Window<El>, el: &El, text: &str) -> Option<Res<()>> {
        let inside = |h: HWND| each_window(Some(h)).into_iter().find(|c| edits(*c));
        let h = el.hwnd().and_then(inside).or_else(|| unsafe {
            let of = self.uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(UIA_EditControlTypeId.0)).ok()?;
            let h = el.e.as_ref()?.FindFirst(TreeScope_Descendants, &of).ok()?.CurrentNativeWindowHandle().ok()?;
            (!h.is_invalid() && edits(h)).then_some(h)
        })?;
        if style(h).0 & ES_READONLY as u32 != 0 { return None; }
        let field = self.element(h)?;
        self.focus(w, &field);
        self.set_text(&field, text);
        if !self.wait(h, 400, &|| said(h) == text) { return Some(Err(format!("typed, but it reads \"{}\"", said(h)))); }
        Some(Ok(()))
    }

    /// A drop-down of a page says what it offers only while its list is open, and that closes at once if the page does not have the
    /// keyboard. False if there is no list to be had.
    fn choose_on_page(&mut self, w: &Window<El>, el: &El, x: &IUIAutomationElement, q: &str) -> Res<bool> {
        let Some(value) = el.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId) else { return Ok(false) };
        let reads = || unsafe { value.CurrentValue() }.map(|v| v.to_string().trim().to_lowercase()).unwrap_or_default();
        let wait = |ms: u64, ok: &dyn Fn() -> bool| self.wait(window_of(w.key), ms, ok);
        // Pressed once more, the option that is chosen would be taken back.
        if reads() == q { return Ok(true); }
        if self.shared(window_of(w.key)) { return Err(SHARED.into()); }
        let trace = |what: &str| if std::env::var_os("CU_TRACE").is_some() { eprintln!("{} drop-down: {what}", tick()) };
        trace("caret");
        let list = el.pattern::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId);
        let open = || list.as_ref().is_some_and(|p| unsafe { p.CurrentExpandCollapseState() }.is_ok_and(|s| s == ExpandCollapseState_Expanded));
        let shut = || if let Some(p) = list.as_ref().filter(|_| open()) { let _ = unsafe { p.Collapse() }; wait(400, &|| !open()); };
        // While its list is open that has the caret.
        if !open() { self.keyboard(window_of(w.key), el); }
        trace("open");
        if let Some(p) = list.as_ref().filter(|_| !open()) { let _ = unsafe { p.Expand() }; }
        wait(1500, &|| !self.options(x).is_empty());
        let all = self.options(x);
        trace(&format!("{} options, still there: {}", all.len(), unsafe { x.CurrentControlType() }.is_ok()));
        if all.is_empty() { shut(); return Ok(false); }
        let names: Vec<String> = all.iter().map(|(_, n)| n.trim().to_lowercase()).collect();
        let Some(at) = names.iter().position(|n| n == q).or_else(|| names.iter().position(|n| n.contains(q))) else { shut(); return Err(format!("no option \"{q}\"; have: {}", all.iter().map(|(_, n)| n.as_str()).collect::<Vec<_>>().join(", "))) };
        // Drawn anew: it was taken. The caller looks at what stands there now.
        let took = || unsafe { x.CurrentControlType() }.is_err() || reads() == names[at];
        // Chromium answers a press on an option with a click at the place of its list, which reaches whatever is on the page there.
        let done = took() || &*el.framework() != "Chrome" && act_on(&all[at].0) && wait(1500, &took);
        trace(&format!("chosen: {done}"));
        shut();
        trace("shut");
        if done || !self.keyboard(window_of(w.key), el) { return Ok(done); }
        let first = reads();
        // One by one, as with the arrow keys. All at once: the page may put another box there after the first, which gets the rest.
        if let Some(now) = names.iter().position(|n| *n == reads()) { for _ in 0..at.abs_diff(now) { self.key(w, if at > now { "down" } else { "up" }, Mods::default())?; } }
        if self.wait(window_of(w.key), 600, &took) { return Ok(true); }
        // It listens to the keys, so it is one of the browser's own, and there a press on an option goes astray.
        if &*el.framework() == "Chrome" && reads() != first { return Err(format!("it did not take \"{}\": it reads \"{}\"", all[at].1, reads())); }
        Ok(false)
    }

    fn element(&self, h: HWND) -> Option<El> { unsafe { self.uia.ElementFromHandle(h).ok().map(El::of) } }

    fn node(&self, s: &Seen, web: bool, top: bool, minimized: bool, focus: HWND, typed: Option<&El>, limit: &mut Limit) -> Option<Node<El>> {
        if limit.left == 0 || Instant::now() > limit.end { limit.partial = true; return None; }
        limit.left -= 1;
        let kind = s.kind();
        if !top && matches!(kind, UIA_ScrollBarControlTypeId | UIA_SeparatorControlTypeId | UIA_ThumbControlTypeId | UIA_TitleBarControlTypeId | UIA_ToolTipControlTypeId) { return None; }
        // On a web page things below the fold count too: scrolling to them is automatic.
        if !top && !web && !minimized && s.yes(UIA_IsOffscreenPropertyId) {
            // WPF says so of what is only scrolled out of view, too, and Windows Forms of the items of an open menu.
            let r = if kind == UIA_MenuItemControlTypeId || s.text(UIA_FrameworkIdPropertyId) == "WPF" { unsafe { s.0.CachedBoundingRectangle() }.unwrap_or_default() } else { RECT::default() };
            if r.right <= r.left || r.bottom <= r.top { return None; }
        }
        let role = if top { "Window" } else { role(s, false) };
        let mut n = Node::new(El::new(s.0.clone(), kind), role);
        n.label = s.text(UIA_NamePropertyId);
        if n.label.is_empty() && !top { n.label = s.text(UIA_HelpTextPropertyId); }
        n.enabled = s.yes(UIA_IsEnabledPropertyId);
        let own = s.int(UIA_NativeWindowHandlePropertyId) as isize;
        let kind_of = s.text(UIA_ClassNamePropertyId);
        // A box on a page that is no text, and has number boxes in it.
        let page_date = web && kind == UIA_EditControlTypeId && !s.yes(UIA_IsTextPatternAvailablePropertyId) && s.children().iter().any(|c| c.kind() == UIA_SpinnerControlTypeId);
        if page_date || own != 0 && kind_of.to_lowercase().contains("sysdatetimepick32") || kind_of == "DatePicker" {
            n.role = "DateField";
            n.focused = s.yes(UIA_HasKeyboardFocusPropertyId) || own != 0 && own == focus.0 as isize;
            n.value = crate::dates::said(&self.date_parts(&n.el));
            // It is called what it shows if nobody gave it a name.
            if own != 0 && n.label == said(HWND(own as *mut _)) { n.label.clear(); }
            return Some(n);
        }
        n.focused = !top && !matches!(role, "Group" | "List" | "Table") && (s.yes(UIA_HasKeyboardFocusPropertyId) || (own != 0 && own == focus.0 as isize) || typed == Some(&n.el));
        if s.yes(UIA_IsSelectionItemPatternAvailablePropertyId) {
            let on = s.yes(UIA_SelectionItemIsSelectedPropertyId);
            if role == "RadioButton" { n.check = Some(if on { Check::On } else { Check::Off }); } else { n.selected = on; }
        }
        if s.yes(UIA_IsTogglePatternAvailablePropertyId) { n.check = Some(match s.int(UIA_ToggleToggleStatePropertyId) { 0 => Check::Off, 1 => Check::On, _ => Check::Mixed }); }
        else if role == "CheckBox" && n.check.is_none() { n.check = Some(Check::Off); }
        if s.yes(UIA_IsExpandCollapsePatternAvailablePropertyId) { n.expanded = match s.int(UIA_ExpandCollapseExpandCollapseStatePropertyId) { 0 => Some(false), 1 | 2 => Some(true), _ => None }; }
        if s.yes(UIA_IsRangeValuePatternAvailablePropertyId) && matches!(role, "Slider" | "Stepper" | "Progress") {
            let (v, lo, hi) = (s.num(UIA_RangeValueValuePropertyId), s.num(UIA_RangeValueMinimumPropertyId), s.num(UIA_RangeValueMaximumPropertyId));
            n.value = format!("{}", (v * 1000.0).round() / 1000.0);
            if role != "Progress" && hi > lo && hi < 1e9 { n.range = Some((lo, hi)); }
        } else if matches!(role, "TextField" | "TextArea" | "PopUpButton" | "Text" | "Stepper") || (role == "Row" && n.label.is_empty()) {
            n.value = s.text(UIA_ValueValuePropertyId);
            if role == "TextArea" && n.value.is_empty() || role == "Text" && n.label.is_empty() { if let Some(t) = n.el.pattern::<IUIAutomationTextPattern>(UIA_TextPatternId) { n.value = whole(&t, 2000).unwrap_or_default(); } }
            if s.yes(UIA_IsPasswordPropertyId) { n.value = "•".repeat(n.value.chars().count()); }
            if n.value == n.label { n.value.clear(); }
            n.value = n.value.replace("\r\n", "\n").replace('\r', "\n");
        }
        if own != 0 && role == "Slider" { if let Some((v, lo, hi)) = n.el.trackbar().and_then(track) { n.value = v.to_string(); n.range = Some((lo, hi)); } }
        if role == "PopUpButton" && n.value.is_empty() && s.yes(UIA_IsSelectionPatternAvailablePropertyId) { n.value = chosen(&n.el).unwrap_or_default(); }
        // In a rich box the end of the last line counts as text, and is none.
        if own != 0 && n.value.ends_with('\n') && kind_of.to_lowercase().contains("richedit") { n.value.pop(); }
        // An "&" in a name marks the key for it, unless a space comes after it: then it was meant as one, and is lost to UI Automation.
        if own != 0 && (n.label.contains("  ") || n.label.ends_with(' ')) {
            let whole = said(HWND(own as *mut _));
            if whole.replace('&', "") == n.label { let real = plain_name(&whole); limit.names.insert(std::mem::replace(&mut n.label, real.clone()), real); }
        }
        if role == "Table" || role == "List" { n.total_rows = s.int(UIA_GridRowCountPropertyId).max(0) as usize; }
        // A box with buttons for more and less beside it calls itself a drop-down, and offers nothing: it is a box to write in.
        if role == "PopUpButton" && !s.yes(UIA_IsExpandCollapsePatternAvailablePropertyId) && !kind_of.to_lowercase().contains("combobox") {
            if let Some(b) = s.children().iter().find(|c| c.kind() == UIA_EditControlTypeId).and_then(|c| self.node(c, web, false, minimized, focus, typed, limit)) { return Some(Node { label: if n.label.is_empty() { b.label.clone() } else { n.label }, ..b }); }
        }
        // What a closed drop-down could offer is not on the screen, and a text field has nothing inside.
        if matches!(role, "TextField" | "Stepper" | "Slider") || role == "PopUpButton" && n.expanded != Some(true) || role == "MenuItem" && n.expanded == Some(false) { return Some(n); }
        if role == "TextArea" { return Some(n); }
        let web = web || role == "WebArea";
        let mut inside = s.children();
        // Rows out of view were left out. Of a small table on a page they are wanted, as everything below the fold is.
        let whole = if web && role == "Table" && (1..=60).contains(&n.total_rows) && inside.iter().filter(|c| c.kind() == UIA_DataItemControlTypeId).count() < n.total_rows { self.all.as_ref().and_then(|r| unsafe { s.0.BuildUpdatedCache(r) }.ok()) } else { None };
        if let Some(t) = whole { inside = Seen(t, None).children(); }
        // What stood in the rows that were left out says nothing without them.
        else if web && role == "Table" { inside.retain(|c| !c.yes(UIA_IsOffscreenPropertyId)); }
        for c in inside {
            // The heading of a row says nothing that its first cell does not.
            if role == "Row" && c.kind() == UIA_HeaderItemControlTypeId && c.text(UIA_NamePropertyId).trim().is_empty() { continue; }
            // Some tables (Windows Forms) have rows and cells of no kind that says so.
            if role == "Table" && c.kind() == UIA_CustomControlTypeId {
                let kids = c.children();
                let head = |k: &Seen| matches!(k.kind(), UIA_HeaderControlTypeId | UIA_HeaderItemControlTypeId);
                if !kids.is_empty() && kids.iter().all(head) { n.columns = kids.iter().map(|k| k.text(UIA_NamePropertyId).trim().to_string()).collect(); continue; }
                let cells: Vec<_> = kids.iter().filter(|k| !head(k)).collect();
                if !cells.is_empty() && cells.iter().all(|k| k.kind() == UIA_DataItemControlTypeId) {
                    let el = |s: &Seen| El::new(s.0.clone(), s.kind());
                    let mut row = Node::new(el(&c), "Row");
                    row.children = cells.iter().map(|k| { let mut x = Node::new(el(k), "Cell"); x.label = k.text(UIA_ValueValuePropertyId); x }).collect();
                    n.children.push(row);
                    continue;
                }
            }
            if c.kind() == UIA_HeaderControlTypeId && matches!(role, "Table" | "List") { n.columns = c.children().iter().map(|h| h.text(UIA_NamePropertyId)).collect(); continue; }
            if let Some(mut k) = self.node(&c, web, false, minimized, focus, typed, limit) {
                // Cells of a table say their content as text or as value.
                if k.role == "Cell" && c.kind() == UIA_CustomControlTypeId && c.yes(UIA_IsValuePatternAvailablePropertyId) { k.label = c.text(UIA_ValueValuePropertyId); }
                if role == "Row" && matches!(k.role, "Text" | "TextField" | "Group") && k.children.is_empty() { if k.label.is_empty() || (!k.value.is_empty() && k.role == "TextField") { k.label = std::mem::take(&mut k.value); } k.role = "Cell"; }
                // An empty cell is not mentioned: it is missed by the number of the next one.
                if web && role == "Row" && k.role == "Cell" { while n.children.len() < c.int(UIA_GridItemColumnPropertyId).clamp(0, 200) as usize { n.children.push(Node::new(k.el.clone(), "Cell")); } }
                n.children.push(k);
            }
        }
        if role == "Row" {
            // The first cell repeats the row's name.
            if n.children.iter().any(|c| c.label == n.label) { n.label.clear(); }
            else if !n.children.iter().any(|c| c.role == "Cell") && !n.label.is_empty() { let mut c = Node::new(n.el.clone(), "Cell"); c.label = std::mem::take(&mut n.label); n.children.insert(0, c); }
        }
        let rows = n.children.iter().filter(|c| c.role == "Row").count();
        if role == "Table" && rows > 0 { head(&mut n); }
        let mut k = 0;
        // Each table and list counts its own rows.
        if matches!(role, "Table" | "List") || n.children.iter().any(|c| c.role == "Row" && c.row == 0) { number(&mut n.children, &mut k); }
        if role == "Table" && n.total_rows == 0 { n.total_rows = rows.max(k); }
        // Windows Forms makes its rows anew each time somebody asks: they are known by their list and by what they are called.
        if own != 0 && kind_of.to_lowercase().contains("windowsforms10") && matches!(role, "Table" | "List") && kind != UIA_TreeControlTypeId {
            let mut names: HashMap<String, i32> = HashMap::new();
            for r in n.children.iter_mut().filter(|r| r.role == "Row") {
                let name = r.children.first().map_or(&r.label, |c| &c.label).clone();
                let mut h = std::collections::hash_map::DefaultHasher::new();
                name.hash(&mut h);
                let nth = names.entry(name).and_modify(|k| *k += 1).or_default();
                r.el.id = n.el.id.iter().copied().chain([h.finish() as i32, *nth]).collect();
                let id = r.el.id.clone();
                for (i, c) in r.children.iter_mut().enumerate().filter(|(_, c)| c.role == "Cell") { c.el.id = id.iter().copied().chain([i as i32]).collect(); }
            }
        }
        if n.role == "Text" && crate::screen::holds_control(&n.children) { n.role = "Group"; n.label.clear(); }
        tidy(&mut n);
        Some(n)
    }

    /// The control a posted mouse message has to go to, and the point in its own coordinates.
    fn under(&self, w: HWND, at: Point) -> (HWND, POINT) {
        unsafe {
            let screen = POINT { x: at.x.round() as i32, y: at.y.round() as i32 };
            let mut h = w;
            loop {
                let mut p = screen;
                let _ = ScreenToClient(h, &mut p);
                let c = ChildWindowFromPointEx(h, p, CWP_SKIPINVISIBLE | CWP_SKIPTRANSPARENT | CWP_SKIPDISABLED);
                if c.is_invalid() || c == h { return (h, p); }
                h = c;
            }
        }
    }

    fn real(&self, w: &Window<El>) -> bool {
        if self.front != Some(w.key as isize) { return false; }
        let h = window_of(w.key);
        // It is still the one a person sees in front, but the keys would go astray.
        if self.hidden_front() == Some(h) { to_front(h); }
        unsafe { GetForegroundWindow() == h }
    }
    /// Windows Forms keeps controls it has taken off a window in a hidden one. If one of them had the keyboard, that window is in front
    /// for Windows, and nobody sees it. Gives the window that was brought to the front, if this has happened to it.
    fn hidden_front(&self) -> Option<HWND> {
        let (ours, now) = (HWND(self.front? as *mut _), unsafe { GetForegroundWindow() });
        (now != ours && !now.is_invalid() && thread(now).1 == thread(ours).1 && !unsafe { IsWindowVisible(now) }.as_bool()).then_some(ours)
    }

    /// `aim`: what is meant, if it is a thing and not a place.
    fn real_mouse(&mut self, top: HWND, mut at: Point, what: Mouse, aim: Option<&El>) -> Res<()> {
        unsafe {
            let mut was = POINT::default();
            let _ = GetCursorPos(&mut was);
            let go = |p: Point| { let _ = SetCursorPos(p.x.round() as i32, p.y.round() as i32); };
            let one = |flags, data: i32| INPUT { r#type: INPUT_MOUSE, Anonymous: INPUT_0 { mi: MOUSEINPUT { dwFlags: flags, mouseData: data as u32, ..Default::default() } } };
            let input = |flags, data: i32| { SendInput(&[one(flags, data)], std::mem::size_of::<INPUT>() as i32); };
            let pause = |ms| std::thread::sleep(Duration::from_millis(ms));
            go(at);
            pause(8);
            // The page can have moved in that time.
            if let (Mouse::Click { .. }, Some(e)) = (&what, aim) {
                for i in 0.. {
                    let now = self.rect(e).map(|r| r.center());
                    if now.is_some_and(|n| (n.x - at.x).abs() < 1.0 && (n.y - at.y).abs() < 1.0) { break; }
                    let why = match now { None => Some("the app has just put something else there; nothing was pressed".into()), Some(_) if i == 5 => Some("it does not stay in one place; nothing was pressed".into()), Some(p) => covered(top, p).map(|who| format!("{who} covers that place; nothing was pressed")) };
                    if let Some(why) = why { let _ = SetCursorPos(was.x, was.y); return Err(why); }
                    at = now.unwrap_or(at);
                    go(at);
                    pause(8);
                }
            }
            match what {
                Mouse::Move => { pause(60); return Ok(()); }
                Mouse::Click { right, count } => {
                    let (down, up) = if right { (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) } else { (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP) };
                    // All at once, so that nothing comes between the clicks.
                    let all: Vec<INPUT> = (0..count).flat_map(|_| [one(down, 0), one(up, 0)]).collect();
                    SendInput(&all, std::mem::size_of::<INPUT>() as i32);
                }
                Mouse::Scroll { dx, dy } => { if dy != 0 { input(MOUSEEVENTF_WHEEL, 120 * dy); } if dx != 0 { input(MOUSEEVENTF_HWHEEL, -120 * dx); } }
                Mouse::Drag { to } => {
                    input(MOUSEEVENTF_LEFTDOWN, 0);
                    for i in 1..=12 { let t = i as f64 / 12.0; go(Point { x: at.x + (to.x - at.x) * t, y: at.y + (to.y - at.y) * t }); pause(8); }
                    input(MOUSEEVENTF_LEFTUP, 0);
                }
            }
            pause(15);
            let _ = SetCursorPos(was.x, was.y);
            Ok(())
        }
    }

    /// Does the user work in another window of the same thread, such as another one of the same browser? These have one keyboard focus
    /// between them. If an agent took it, its window would come to the front, the user's letters would go there and the agent's to the
    /// user's window. So nothing here may touch it then.
    fn shared(&self, top: HWND) -> bool {
        let user = Some(unsafe { GetForegroundWindow() }).filter(|h| !h.is_invalid()).unwrap_or_else(|| HWND(self.guard.0 .0.lock().unwrap().user as *mut _));
        let family = |h: HWND| unsafe { GetAncestor(h, GA_ROOTOWNER) };
        !user.is_invalid() && thread(user).0 == thread(top).0 && family(user) != family(top) && unsafe { IsWindowVisible(user) }.as_bool()
    }
    /// A box that can be written into without the keyboard. Not one of several lines on a page: see `set_text`.
    fn writable(&self, top: HWND, el: &El) -> bool {
        let yes = |r: windows::core::Result<BOOL>| r.is_ok_and(|b| b.as_bool());
        let Some(x) = &el.e else { return false };
        if self.holder(el).map(|h| unsafe { GetAncestor(h, GA_ROOT) }) != Some(unsafe { GetAncestor(top, GA_ROOT) }) || !yes(unsafe { x.CurrentIsEnabled() }) { return false; }
        if let Some(h) = el.hwnd().filter(|h| edits(*h)) { return style(h).0 & ES_READONLY as u32 == 0; }
        matches!(x_kind(el), UIA_EditControlTypeId | UIA_ComboBoxControlTypeId) && el.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId).is_some_and(|p| unsafe { p.CurrentIsReadOnly() }.is_ok_and(|r| !r.as_bool()))
            && !(on_page(el) && several_lines(el))
    }
    /// The user has gone elsewhere: a box on a page that was written into meanwhile gets the keyboard now.
    fn regain(&mut self, top: HWND) {
        if let Some(el) = self.focus.get(&app_pid(top)).filter(|el| on_page(el)).cloned() { self.focus.remove(&app_pid(top)); self.keyboard(top, &el); }
    }
    /// Type into such a box: after what is in it, for where its caret stands cannot be told while it has none.
    fn append(&mut self, top: HWND, el: &El, text: &str) -> bool {
        if text.contains('\n') || text.contains('\t') || !self.writable(top, el) { return false; }
        if let Some(h) = el.hwnd().filter(|h| edits(*h)) { return write_over(h, &wide(text)); }
        let Some(value) = el.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId) else { return false };
        let reads = || unsafe { value.CurrentValue() }.map(|v| v.to_string()).unwrap_or_default();
        let was = reads();
        // What is in a password box cannot be read, only how long it is: nothing can be put after it.
        let secret = el.e.as_ref().is_some_and(|x| unsafe { x.CurrentIsPassword() }.is_ok_and(|b| b.as_bool()));
        if secret && !was.is_empty() { return false; }
        let new = format!("{was}{text}");
        self.stirred.set(Some(Instant::now()));
        if unsafe { value.SetValue(&BSTR::from(new.as_str())) }.is_err() { return false; }
        if self.wait(top, 400, &|| if secret { reads().chars().count() == new.chars().count() } else { reads() == new }) { return true; }
        self.why = Some(format!("typed, but the box now reads \"{}\"", reads().chars().take(60).collect::<String>()));
        false
    }

    /// A browser takes its shortcuts only in the window that has the keyboard among its own: not in one that has just come up behind the
    /// user's, nor in the one an agent works in while that of another agent has it.
    fn wake(&self, top: HWND) {
        if self.front == Some(top.0 as isize) || !(class(top).starts_with("Chrome_WidgetWin") || class(top).starts_with("Mozilla")) { return; }
        let f = gui(top).hwndFocus;
        if (f.is_invalid() || !unsafe { f == top || IsChild(top, f).as_bool() }) && lock_front() { self.give_keys(top, top); }
    }
    /// The control that has the keyboard in this window, as the app sees it.
    fn keys_go_to(&self, w: HWND) -> HWND {
        let f = gui(w).hwndFocus;
        // A window in the background may have lost its focus: then the window itself passes keys on.
        if !f.is_invalid() && unsafe { f == w || IsChild(w, f).as_bool() } { return f; }
        if class(w) == "ApplicationFrameWindow" { if let Some(c) = each_window(Some(w)).into_iter().find(|c| class(*c) == "Windows.UI.Core.CoreWindow") { return c; } }
        w
    }

    /// A place in a text as the box counts it: in UTF-16, with two for a line end in a plain box and one in a rich one.
    fn units(&mut self, el: &El, h: HWND, start: usize, len: usize) -> (usize, usize) {
        let rich = class(h).to_lowercase().contains("richedit");
        let units = |s: String| s.chars().map(|c| if c == '\n' && !rich { 2 } else { c.len_utf16() }).sum::<usize>();
        let now = self.text(el);
        let a = units(now.chars().take(start).collect());
        (a, a + units(now.chars().skip(start).take(len).collect()))
    }

    /// The text of a field that is drawn by its app (WPF, WinUI, store apps), and where the selection in it starts and how long it is.
    fn caret(&self, el: &El) -> Option<(Vec<u16>, usize, usize)> {
        unsafe {
            let value: IUIAutomationValuePattern = el.pattern(UIA_ValuePatternId)?;
            if value.CurrentIsReadOnly().ok()?.as_bool() { return None; }
            let units: Vec<u16> = value.CurrentValue().ok()?.to_string().encode_utf16().collect();
            let words: IUIAutomationTextPattern = el.pattern(UIA_TextPatternId)?;
            let doc = words.DocumentRange().ok()?;
            let picked = words.GetSelection().ok()?.GetElement(0).ok()?;
            let before = doc.Clone().ok()?;
            before.MoveEndpointByRange(TextPatternRangeEndpoint_End, &picked, TextPatternRangeEndpoint_Start).ok()?;
            let (a, n) = (before.GetText(-1).ok()?.len(), picked.GetText(-1).ok()?.len());
            (a + n <= units.len()).then_some((units, a, n))
        }
    }

    fn pick(&self, el: &El, start: usize, len: usize) -> Option<()> {
        unsafe {
            let r = el.pattern::<IUIAutomationTextPattern>(UIA_TextPatternId)?.DocumentRange().ok()?;
            r.MoveEndpointByRange(TextPatternRangeEndpoint_End, &r, TextPatternRangeEndpoint_Start).ok()?;
            if start > 0 { r.Move(TextUnit_Character, start as i32).ok()?; }
            r.MoveEndpointByRange(TextPatternRangeEndpoint_End, &r, TextPatternRangeEndpoint_Start).ok()?;
            if len > 0 { r.MoveEndpointByUnit(TextPatternRangeEndpoint_End, TextUnit_Character, len as i32).ok()?; }
            r.Select().ok()
        }
    }

    /// Put `text` where `n` characters from `a` on were, and leave the caret after it.
    fn put(&self, el: &El, units: &[u16], a: usize, n: usize, text: &str) -> Option<bool> {
        unsafe {
            let value: IUIAutomationValuePattern = el.pattern(UIA_ValuePatternId)?;
            let new = format!("{}{}{}", String::from_utf16_lossy(&units[..a]), text, String::from_utf16_lossy(&units[a + n..]));
            value.SetValue(&BSTR::from(new.as_str())).ok()?;
            self.pick(el, a + text.encode_utf16().count(), 0);
            Some(value.CurrentValue().ok()?.to_string().replace("\r\n", "\n").replace('\r', "\n") == new.replace("\r\n", "\n").replace('\r', "\n"))
        }
    }
    fn splice(&self, el: &El, text: &str) -> Option<bool> { let (units, a, n) = self.caret(el)?; self.put(el, &units, a, n, text) }

    /// Such a field takes no keys while its window is behind, so what an editing key does is done to its text. False for any other key.
    fn edit(&self, el: &El, key: &str, m: Mods) -> bool {
        let Some((units, a, n)) = self.caret(el) else { return false };
        let (end, len, line) = (a + n, units.len(), |c: &u16| *c == 10 || *c == 13);
        // A sign can be two units long, and so is the end of a line.
        let back = |p: usize| if p == 0 { 0 } else if p > 1 && ((0xdc00..0xe000).contains(&units[p - 1]) || units[p - 1] == 10 && units[p - 2] == 13) { p - 2 } else { p - 1 };
        let on = |p: usize| if p >= len { len } else if p + 1 < len && ((0xd800..0xdc00).contains(&units[p]) || units[p] == 13 && units[p + 1] == 10) { p + 2 } else { p + 1 };
        let start_of = |p: usize| if m.ctrl { 0 } else { units[..p].iter().rposition(line).map_or(0, |i| i + 1) };
        let end_of = |p: usize| if m.ctrl { len } else { units[p..].iter().position(line).map_or(len, |i| p + i) };
        if m.alt || m.meta || m.ctrl && !matches!(key, "home" | "end" | "a") { return false; }
        let go = |p: usize| self.pick(el, p, 0).is_some();
        match key {
            "a" if m.ctrl && !m.shift => self.pick(el, 0, len).is_some(),
            "delete" | "backspace" => { let from = if n > 0 { a } else { back(a) }; self.put(el, &units, from, end - from, "") == Some(true) }
            "forwarddelete" | "del" => { let to = if n > 0 { end } else { on(a) }; self.put(el, &units, a, to - a, "") == Some(true) }
            "home" if m.shift => { let s = start_of(a); self.pick(el, s, end - s).is_some() }
            "end" if m.shift => self.pick(el, a, end_of(end) - a).is_some(),
            "left" if m.shift => { let s = back(a); self.pick(el, s, end - s).is_some() }
            "right" if m.shift => self.pick(el, a, on(end) - a).is_some(),
            "home" => go(start_of(a)), "end" => go(end_of(end)),
            "left" => go(if n > 0 { a } else { back(a) }), "right" => go(if n > 0 { end } else { on(a) }),
            _ => false,
        }
    }

    /// The same for what is drawn by its app or on a page: it takes the keyboard within a window that stays behind.
    fn keyboard(&self, top: HWND, el: &El) -> bool {
        let Some(x) = &el.e else { return false };
        let top = unsafe { GetAncestor(top, GA_ROOT) };
        let has = || unsafe { x.CurrentHasKeyboardFocus() }.is_ok_and(|b| b.as_bool());
        let mine = || { let f = gui(top).hwndFocus; !f.is_invalid() && unsafe { f == top || IsChild(top, f).as_bool() } };
        if self.shared(top) { return false; }
        if has() && mine() { return true; }
        if !self.take_keys(top, x) { return false; }
        self.wait(top, 400, &|| has() && mine())
    }

    /// Wait up to `ms` for something. Time in which the app did not answer is no time it had for it.
    fn wait(&self, h: HWND, ms: u64, ok: &dyn Fn() -> bool) -> bool {
        let (mut end, last) = (Instant::now() + Duration::from_millis(ms), Instant::now() + Duration::from_millis(ms + 3000));
        loop {
            if ok() { return true; }
            if Instant::now() >= last || crate::engine::STOP.load(std::sync::atomic::Ordering::Relaxed) { return false; }
            if Instant::now() >= end { if !self.held_up(h) { return ok(); } end = Instant::now() + Duration::from_millis(ms.min(200)); }
            std::thread::sleep(Duration::from_millis(5));
        }
    }
    /// It does not look at what it is sent, or is hard at work.
    fn held_up(&self, h: HWND) -> bool {
        let (pid, mut work) = (app_pid(h), self.work.borrow_mut());
        if work.never_rests(pid) { return false; }
        if !answers(h) { return true; }
        work.look(pid);
        std::thread::sleep(Duration::from_millis(20));
        work.look(pid).into_iter().any(|u| u > 0.5)
    }

    /// False if the page does not have it any more. True also if that cannot be found out.
    fn still_there(&self, el: &El) -> bool {
        let (Some(x), Some(top)) = (&el.e, self.holder(el).map(|h| unsafe { GetAncestor(h, GA_ROOT) })) else { return true };
        let yes = |r: windows::core::Result<BOOL>| r.is_ok_and(|b| b.as_bool());
        let Ok(able) = (unsafe { x.CurrentIsKeyboardFocusable() }) else { return false };
        // What opens may close when it loses the caret.
        if !able.as_bool() || opens(el) { return true; }
        // The browser's own buttons, such as OK in a question of the page.
        let Some(up) = self.page_of(x) else { return unsafe { x.CurrentControlType() }.is_ok() };
        if yes(unsafe { x.CurrentHasKeyboardFocus() }) {
            if !self.take_keys(top, &up) || !self.wait(top, 400, &|| !yes(unsafe { x.CurrentHasKeyboardFocus() })) { return true; }
        }
        // If it is there after all that time, it only does not want the caret.
        self.keyboard(top, el) || unsafe { x.CurrentControlType() }.is_ok()
    }

    /// Where a press on a page went cannot be told from its answer: one on what the page has just taken away is lost without a word, and
    /// what it does otherwise may show late. But a press also brings the caret along. So the caret is put on a button beside it first,
    /// and is still there only if the press was lost. Not on the one that was pressed `last`: a page may well put the caret back on what
    /// opened a question. None if there is no such button.
    fn step_aside(&self, el: &El, last: Option<&El>) -> Option<(HWND, IUIAutomationElement)> {
        let (x, top) = (el.e.as_ref()?, unsafe { GetAncestor(self.holder(el)?, GA_ROOT) });
        let yes = |r: windows::core::Result<BOOL>| r.is_ok_and(|b| b.as_bool());
        // What opens may close when it loses the caret.
        if self.shared(top) || !yes(unsafe { x.CurrentIsKeyboardFocusable() }) || opens(el) { return None; }
        let page = self.page_of(x)?;
        let same = |a: &IUIAutomationElement, b: &IUIAutomationElement| yes(unsafe { self.uia.CompareElements(a, b) });
        let name = |x: &IUIAutomationElement| unsafe { x.CurrentName() }.map(|n| n.to_string()).unwrap_or_default();
        let is = |p: UIA_PROPERTY_ID, v: VARIANT| unsafe { self.uia.CreatePropertyCondition(p, &v) };
        let walk = unsafe {
            let kinds = self.uia.CreateOrCondition(&self.uia.CreateOrCondition(&is(UIA_ControlTypePropertyId, VARIANT::from(UIA_ButtonControlTypeId.0)).ok()?, &is(UIA_ControlTypePropertyId, VARIANT::from(UIA_CheckBoxControlTypeId.0)).ok()?).ok()?, &is(UIA_ControlTypePropertyId, VARIANT::from(UIA_HyperlinkControlTypeId.0)).ok()?).ok()?;
            let able = self.uia.CreateAndCondition(&is(UIA_IsKeyboardFocusablePropertyId, VARIANT::from(true)).ok()?, &is(UIA_IsOffscreenPropertyId, VARIANT::from(false)).ok()?).ok()?;
            self.uia.CreateTreeWalker(&self.uia.CreateAndCondition(&kinds, &able).ok()?).ok()?
        };
        for on in [true, false] {
            let mut at = x.clone();
            for _ in 0..6 {
                let Ok(next) = (unsafe { if on { walk.GetNextSiblingElement(&at) } else { walk.GetPreviousSiblingElement(&at) } }) else { break };
                at = next;
                if !self.page_of(&at).is_some_and(|p| same(&p, &page)) { break; }
                if last.and_then(|l| l.e.as_ref()).is_some_and(|l| same(l, &at)) || same(x, &at) || opens(&El::of(at.clone())) { continue; }
                // After one of a list is removed, a page may put the caret on the button for the next: that has the same name.
                if name(&at) == name(x) { continue; }
                if !self.take_keys(top, &at) { return None; }
                return self.wait(top, 400, &|| yes(unsafe { at.CurrentHasKeyboardFocus() })).then_some((top, at));
            }
        }
        None
    }
    /// Where the caret of its page is.
    fn caret_beside(&self, el: &El) -> Caret {
        let yes = |r: windows::core::Result<BOOL>| r.is_ok_and(|b| b.as_bool());
        let Some(x) = &el.e else { return Caret::Here };
        // What cannot have it, or has it already, shows nothing by it.
        if !yes(unsafe { x.CurrentIsKeyboardFocusable() }) || yes(unsafe { x.CurrentHasKeyboardFocus() }) { return Caret::Here; }
        let (Some(top), Some(page)) = (self.holder(el).map(|h| unsafe { GetAncestor(h, GA_ROOT) }), self.page_of(x)) else { return Caret::Here };
        let found = unsafe { self.uia.CreatePropertyCondition(UIA_HasKeyboardFocusPropertyId, &VARIANT::from(true)).and_then(|c| page.FindFirst(TreeScope_Descendants, &c)) };
        found.map_or(Caret::Nobody, |x| Caret::Beside(top, x))
    }
    /// How many things on its page are called the same and are of the same kind.
    fn alike(&self, page: &IUIAutomationElement, name: &BSTR, kind: UIA_CONTROLTYPE_ID) -> Option<i32> {
        unsafe {
            let is = |p: UIA_PROPERTY_ID, v: VARIANT| self.uia.CreatePropertyCondition(p, &v);
            page.FindAll(TreeScope_Descendants, &self.uia.CreateAndCondition(&is(UIA_NamePropertyId, VARIANT::from(name.clone())).ok()?, &is(UIA_ControlTypePropertyId, VARIANT::from(kind.0)).ok()?).ok()?).ok()?.Length().ok()
        }
    }
    /// Has a press reached it, with the caret put aside before?
    fn arrived(&self, el: &El, (top, aside): &(HWND, IUIAutomationElement)) -> bool {
        let Some(x) = &el.e else { return true };
        let has = |x: &IUIAutomationElement| unsafe { x.CurrentHasKeyboardFocus() }.is_ok_and(|b| b.as_bool());
        let lost = Cell::new(false);
        let seen = || {
            if has(x) { return true; }
            // In this order: the page tells of both at once.
            let gone = unsafe { x.CurrentControlType() }.is_err();
            let still = has(aside);
            lost.set(gone && still);
            gone || !still && unsafe { aside.CurrentControlType() }.is_ok()
        };
        // A page that hangs has not taken note of the press yet, and may first put another in its place. A radio button shows if it has.
        if !self.wait(*top, 600, &seen) && x_kind(el) == UIA_RadioButtonControlTypeId && mark(el) == Some(false) {
            self.wait(*top, 1500, &|| seen() || mark(el) == Some(true));
        }
        if std::env::var_os("CU_TRACE").is_some() { eprintln!("{} pressed: caret on it {}, it is there {}, caret still aside {}, lost {}", tick(), has(x), unsafe { x.CurrentControlType() }.is_ok(), has(aside), lost.get()); }
        !lost.get()
    }
    /// The page something is on. None for the browser's own buttons, which are drawn the same way.
    fn page_of(&self, x: &IUIAutomationElement) -> Option<IUIAutomationElement> {
        let mut up = x.clone();
        for _ in 0..200 { up = unsafe { self.step.walk.GetParentElement(&up) }.ok()?; if unsafe { up.CurrentControlType() }.is_ok_and(|k| k == UIA_DocumentControlTypeId) { return Some(up); } }
        None
    }

    /// Its window would come to the front with it, if it could. UI Automation's own SetFocus brings it there even so.
    fn take_keys(&self, top: HWND, x: &IUIAutomationElement) -> bool {
        if self.shared(top) { return false; }
        if self.front != Some(top.0 as isize) && !lock_front() { return false; }
        let f = gui(top).hwndFocus;
        if f.is_invalid() || !unsafe { f == top || IsChild(top, f).as_bool() } { self.give_keys(top, top); }
        unsafe { x.GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId).and_then(|p| p.Select(1)) }.is_ok()
    }

    /// Give a control the keyboard within its own window, which stays where it is.
    fn give_keys(&self, top: HWND, h: HWND) -> bool {
        if gui(top).hwndFocus == h { return true; }
        if self.shared(top) { return false; }
        // One that hangs would hold us up for as long.
        if send(h, WM_NULL, 0, 0).is_none() { return false; }
        unsafe {
            let (me, there) = (GetCurrentThreadId(), thread(h).0);
            let joined = me != there && AttachThreadInput(me, there, true).as_bool();
            let _ = SetFocus(Some(h));
            if joined { let _ = AttachThreadInput(me, there, false); }
        }
        gui(top).hwndFocus == h
    }

    /// A window that was never in front can have nothing that takes the keys, and lets them go to waste. If it has one text box, that
    /// is what they are for. False if there are several, and nobody said which.
    fn someone_listens(&self, top: HWND) -> bool {
        let f = gui(top).hwndFocus;
        if !f.is_invalid() && unsafe { f == top || IsChild(top, f).as_bool() } && !(f == top && class(top) != "Edit") { return true; }
        let boxes: Vec<HWND> = each_window(Some(top)).into_iter().filter(|h| edits(*h) && style(*h).0 & ES_READONLY as u32 == 0 && unsafe { IsWindowVisible(*h).as_bool() && IsWindowEnabled(*h).as_bool() }).collect();
        match boxes.len() { 0 => true, 1 => self.give_keys(top, boxes[0]), _ => false }
    }

    /// The window an element is drawn in.
    fn holder(&self, el: &El) -> Option<HWND> {
        let mut x = el.e.clone()?;
        for _ in 0..60 { if let Some(h) = unsafe { x.CurrentNativeWindowHandle() }.ok().filter(|h| !h.is_invalid()) { return Some(h); } x = unsafe { self.step.walk.GetParentElement(&x) }.ok()?; }
        None
    }

    /// A standard list or row of tabs marks what is chosen through UI Automation, and does not tell its window. So it is asked in a
    /// way that does. None if this is not in one.
    fn choose_in_standard(&self, el: &El) -> Option<bool> {
        if el.hwnd().is_some() { return None; }
        let h = self.holder(el)?;
        let (kind, s) = (class(h).to_lowercase(), style(h).0);
        let (list, tabs) = (kind.contains("listbox") && !kind.contains("combolbox"), kind.contains("systabcontrol32"));
        if !list && !tabs { return None; }
        if !caught_up(h, 1000) { return Some(false); }
        let x = el.e.as_ref()?;
        let kind = unsafe { x.CurrentControlType() }.ok()?;
        let (mut i, mut next) = (0, unsafe { self.step.walk.GetFirstChildElement(&self.uia.ElementFromHandle(h).ok()?) });
        loop {
            let c = next.ok()?;
            if unsafe { self.uia.CompareElements(&c, x) }.is_ok_and(|b| b.as_bool()) { break; }
            if unsafe { c.CurrentControlType() }.is_ok_and(|k| k == kind) { i += 1; }
            next = unsafe { self.step.walk.GetNextSiblingElement(&c) };
        }
        if tabs { return Some(send(h, TCM_GETCURSEL, 0, 0)? == i || { send(h, TCM_SETCURFOCUS, i as usize, 0); send(h, TCM_GETCURSEL, 0, 0)? == i }); }
        if s & (LBS_MULTIPLESEL | LBS_EXTENDEDSEL) as u32 != 0 { send(h, LB_SETSEL, 0, -1)?; send(h, LB_SETSEL, 1, i)?; } else { send(h, LB_SETCURSEL, i as usize, 0)?; }
        let id = unsafe { GetDlgCtrlID(h) } as usize & 0xffff;
        Some(unsafe { GetParent(h) }.is_ok_and(|p| post(p, WM_COMMAND, id | (LBN_SELCHANGE as usize) << 16, h.0 as isize).is_ok()))
    }

    /// WPF does not say what is out of view, and moves only few things there. So what scrolls around it is moved until it is in view.
    fn scroll_around(&self, x: &IUIAutomationElement) -> bool {
        let place = |x: &IUIAutomationElement| unsafe { x.CurrentBoundingRectangle() }.ok().map(rect).filter(|r| r.w > 0.0 && r.h > 0.0);
        let mut up = x.clone();
        for _ in 0..30 {
            let Ok(p) = (unsafe { self.step.walk.GetParentElement(&up) }) else { return true };
            up = p;
            let Some(pattern) = unsafe { up.GetCurrentPatternAs::<IUIAutomationScrollPattern>(UIA_ScrollPatternId) }.ok().filter(|p| unsafe { p.CurrentVerticallyScrollable() }.is_ok_and(|b| b.as_bool())) else { continue };
            let (Some(at), Some(view)) = (place(x), place(&up)) else { return false };
            let (middle, top, bottom) = (at.center().y, view.y, view.y + view.h);
            if middle > top + 4.0 && middle < bottom - 20.0 { continue; }
            let (Ok(size), Ok(now)) = (unsafe { pattern.CurrentVerticalViewSize() }, unsafe { pattern.CurrentVerticalScrollPercent() }) else { return false };
            let hidden = view.h * 100.0 / size.max(1.0) - view.h;
            if hidden <= 0.0 { continue; }
            let to = (now + (middle - view.center().y) / hidden * 100.0).clamp(0.0, 100.0);
            if unsafe { pattern.SetScrollPercent(UIA_ScrollPatternNoScroll, to) }.is_err() { return false; }
            std::thread::sleep(Duration::from_millis(40));
        }
        true
    }

    /// A window with a scroll bar of its own is moved line by line, as with the arrows of that bar, until this is in view.
    fn scroll_window(&self, el: &El) {
        let middle = || unsafe { el.e.as_ref()?.CurrentBoundingRectangle() }.ok().map(rect).filter(|r| r.w > 0.0 && r.h > 0.0).map(|r| r.center().y);
        let mut up = self.holder(el).filter(|h| style(*h).0 & WS_CHILD.0 != 0);
        for _ in 0..30 {
            up = up.and_then(|h| unsafe { GetParent(h) }.ok()).filter(|h| !h.is_invalid());
            let Some(h) = up else { return };
            let mut r = RECT::default();
            if style(h).0 & WS_VSCROLL.0 == 0 || unsafe { GetWindowRect(h, &mut r) }.is_err() { if style(h).0 & WS_CHILD.0 == 0 { return; } continue; }
            let view = rect(r);
            // How far one line goes is only seen by going one.
            let mut line = 0.0;
            for _ in 0..12 {
                let Some(at) = middle() else { return };
                if at > view.y + (view.h / 4.0).min(40.0) && at < view.y + view.h - (view.h / 4.0).min(25.0) { break; }
                let away = at - view.center().y;
                let n = if line > 0.0 { ((away.abs() / line) as usize).clamp(1, 1000) } else { 1 };
                for _ in 0..n { if send(h, WM_VSCROLL, if away > 0.0 { SB_LINEDOWN } else { SB_LINEUP }.0 as usize, 0).is_none() { return; } }
                let gone = middle().map_or(0.0, |now| (now - at).abs());
                if gone < 0.5 { break; }
                line = gone / n as f64;
            }
            if style(h).0 & WS_CHILD.0 == 0 { return; }
        }
    }

    /// The parts of a date box, if this is one.
    fn date_parts(&self, el: &El) -> Vec<Part<El>> {
        let parts = |all: &[(&str, u32)]| all.iter().map(|(n, v)| Part { el: el.clone(), name: n.to_string(), text: v.to_string(), range: None }).collect::<Vec<_>>();
        if let Some(h) = el.hwnd() {
            if !date_picker(h) { return vec![]; }
            let Some(t) = picked_date(h) else { return vec![] };
            let clock = [("Hour", t.wHour as u32), ("Minute", t.wMinute as u32), ("Second", t.wSecond as u32)];
            // Its style says if it shows a time.
            return if style(h).0 & 0xc == 8 { parts(&clock) } else { parts(&[("Year", t.wYear as u32), ("Month", t.wMonth as u32), ("Day", t.wDay as u32)]) };
        }
        let Some(x) = &el.e else { return vec![] };
        // On a page each part is a small number box of its own.
        if on_page(el) {
            let Ok(found) = (unsafe { self.uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(UIA_SpinnerControlTypeId.0)).and_then(|c| x.FindAll(TreeScope_Descendants, &c)) }) else { return vec![] };
            return (0..unsafe { found.Length() }.unwrap_or(0)).filter_map(|i| unsafe { found.GetElement(i) }.ok()).map(|x| {
                let (el, name) = (El::of(x.clone()), unsafe { x.CurrentName() }.map(|n| n.to_string()).unwrap_or_default());
                let range = el.pattern::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId).and_then(|p| unsafe { Some((p.CurrentMinimum().ok()?, p.CurrentMaximum().ok()?)) }).filter(|r| r.1 > r.0);
                Part { text: self.said_in(&el), el, name, range }
            }).collect();
        }
        let of = |t: UIA_CONTROLTYPE_ID| unsafe { self.uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(t.0)).and_then(|c| x.FindFirst(TreeScope_Descendants, &c)) }.ok();
        let shown = of(UIA_EditControlTypeId).map(|b| self.said_in(&El::of(b))).unwrap_or_default();
        local_date(&shown).map(|(y, m, d)| parts(&[("Year", y), ("Month", m), ("Day", d)])).unwrap_or_default()
    }
    fn said_in(&self, el: &El) -> String { el.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId).and_then(|p| unsafe { p.CurrentValue() }.ok()).map(|v| v.to_string()).unwrap_or_default() }

    /// Everything that can be picked under an element.
    fn options(&self, from: &IUIAutomationElement) -> Vec<(El, String)> {
        unsafe {
            let of = |t: UIA_CONTROLTYPE_ID| self.uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(t.0));
            let Ok(found) = of(UIA_ListItemControlTypeId).and_then(|a| self.uia.CreateOrCondition(&a, &of(UIA_MenuItemControlTypeId)?)).and_then(|c| from.FindAll(TreeScope_Descendants, &c)) else { return vec![] };
            (0..found.Length().unwrap_or(0)).filter_map(|i| found.GetElement(i).ok()).map(|x| { let n = x.CurrentName().map(|s| s.to_string()).unwrap_or_default(); (El::of(x), n) }).collect()
        }
    }

    /// `late`: UI Automation gave up waiting for the answer.
    fn send_press(&mut self, el: &El, late: &Cell<bool>) -> Res<bool> {
        // A dialog that opens because of this may keep the answer back until it closes: that is a press too.
        let done = |r: windows::core::Result<()>| match r { Ok(()) => Some(true), Err(x) if x.code().0 as u32 == UIA_E_TIMEOUT => { late.set(true); Some(true) }, Err(x) if x.code().0 as u32 == UIA_E_ELEMENTNOTENABLED => Some(false), Err(_) => None };
        unsafe {
            if let Some(h) = el.hwnd().filter(|h| { let c = class(*h).to_lowercase(); c == "button" || c.contains(".button.") }) {
                // Standard buttons: posted, so nothing can block.
                if !IsWindowEnabled(h).as_bool() { return Err("it is disabled".into()); }
                // A dialog that is not in front ignores a click on its button, so it is told the outcome instead.
                if let (Ok(p), id @ 1..) = (GetParent(h), GetDlgCtrlID(h)) { if class(p) == "#32770" && matches!(style(h).0 & 0xf, 0 | 1) { return post(p, WM_COMMAND, id as usize & 0xffff, h.0 as isize).map(|_| true); } }
                if !caught_up(h, 1000) { return Err("the app has just put another in its place; nothing was pressed".into()); }
                return post(h, BM_CLICK, 0, 0).map(|_| true);
            }
            if let Some(done) = self.choose_in_standard(el) { return Ok(done); }
            // In WPF a press is more than a changed mark: only a key or the mouse makes the app do what it does when it is pressed.
            if el.framework() == "WPF" && el.pattern::<IUIAutomationInvokePattern>(UIA_InvokePatternId).is_none() && matches!(x_kind(el), UIA_CheckBoxControlTypeId | UIA_RadioButtonControlTypeId | UIA_ButtonControlTypeId) {
                if !el.e.as_ref().is_some_and(|x| x.CurrentIsEnabled().is_ok_and(|b| b.as_bool())) { return Err("it is disabled".into()); }
                let was = mark(el);
                if let Some(top) = self.holder(el).filter(|h| self.keyboard(*h, el)) { let scan = 0x39 << 16; post(top, WM_KEYDOWN, VK_SPACE.0 as usize, 1 | scan)?; post(top, WM_KEYUP, VK_SPACE.0 as usize, 1 | scan | 1 << 30 | 1 << 31)?;
                    // The next press could overtake the key.
                    if was != Some(true) || x_kind(el) != UIA_RadioButtonControlTypeId { self.wait(top, 500, &|| mark(el) != was); }
                    return Ok(true); }
                return Err("it did not take the keyboard while its window is behind, so it could not be pressed: use foreground".into());
            }
            // A page that draws itself anew says so a moment later, and a press on what is gone already is lost without a word. Only the page
            // itself can give something the caret, so what gets it is there.
            const REPLACED: &str = "the page has just put another in its place; nothing was pressed";
            let (mut aside, mut alike) = (None, None);
            let kind = x_kind(el);
            // A row, a tab or a radio button takes the caret along as well, if it can have it.
            let choice = matches!(kind, UIA_ListItemControlTypeId | UIA_DataItemControlTypeId | UIA_TabItemControlTypeId | UIA_TreeItemControlTypeId | UIA_RadioButtonControlTypeId);
            if on_page(el) && (choice || matches!(kind, UIA_ButtonControlTypeId | UIA_CheckBoxControlTypeId)) {
                let last = self.pressed.take();
                let (mut answered, mut mute) = (false, false);
                // The same button again: what the last press set off can put another in its place while this one is on its way, which is lost
                // then. So the page answers that one first, if its presses show at all.
                if let (Some(l), Some(x), true) = (last.as_ref().filter(|l| l.el == *el && l.at.elapsed() < Duration::from_secs(1)), &el.e, kind == UIA_ButtonControlTypeId) {
                    let page = self.page_of(x);
                    mute = l.mute;
                    while let (false, Some(page), Some(said)) = (mute || answered, &page, &l.said) {
                        if crate::engine::STOP.load(std::sync::atomic::Ordering::Relaxed) { return Err("stopped".into()); }
                        if x.CurrentControlType().is_err() { self.pressed = last; return Err(REPLACED.into()); }
                        answered = page_says(page).is_some_and(|now| now != *said);
                        mute = !answered && l.at.elapsed() > Duration::from_millis(650);
                        if !mute && !answered { std::thread::sleep(Duration::from_millis(8)); }
                    }
                }
                let said = if kind == UIA_ButtonControlTypeId && !mute { el.e.as_ref().and_then(|x| self.page_of(x)).and_then(|p| page_says(&p)) } else { None };
                if self.stirred.replace(Some(Instant::now())).is_some_and(|t| t.elapsed() < Duration::from_secs(2)) {
                    // A list can be there only as long as the caret stays where it is. So nothing is moved for a choice, unless nobody has the caret.
                    aside = if choice { match self.caret_beside(el) { Caret::Beside(top, x) => Some((top, x)), Caret::Nobody => self.step_aside(el, last.as_ref().map(|l| &l.el)), Caret::Here => None } }
                        else { self.step_aside(el, last.as_ref().map(|l| &l.el)) };
                    if let (Some(_), Some(x)) = (&aside, &el.e) { alike = self.page_of(x).zip(x.CurrentName().ok()).and_then(|(page, name)| { let n = self.alike(&page, &name, kind)?; let says = page_says(&page); Some((page, name, kind, n, says)) }); }
                    if std::env::var_os("CU_TRACE").is_some() { eprintln!("{} press on a page that was just used: caret {}", tick(), aside.as_ref().map_or("not put aside".into(), |a| format!("on \"{}\"", a.1.CurrentName().unwrap_or_default()))); }
                    // Nothing can show where this press goes, nor did the last one: it gets the time to do what it will.
                    if let (None, false, Some(l), Some(x)) = (&aside, answered, &last, &el.e) {
                        while l.el == *el && kind == UIA_ButtonControlTypeId && l.at.elapsed() < Duration::from_secs(1) {
                            if crate::engine::STOP.load(std::sync::atomic::Ordering::Relaxed) { return Err("stopped".into()); }
                            if x.CurrentControlType().is_err() { return Err(REPLACED.into()); }
                            std::thread::sleep(Duration::from_millis(16));
                        }
                    }
                    if !(if choice || aside.is_some() { el.e.as_ref().is_some_and(|x| x.CurrentControlType().is_ok()) } else { self.still_there(el) }) { return Err(REPLACED.into()); }
                }
                self.pressed = Some(Press { el: el.clone(), at: Instant::now(), said, mute });
            }
            // It is only pressed again if it was put in place anew and nothing else came of it: the page says the same as before, and as many
            // things are called the same. If one is missing, that one can be what was pressed, and another has taken its place.
            const DOUBT: &str = "the page has drawn itself anew while this was pressed, and it cannot be told if the press counted: look before you press it again";
            let sent = |x: &Self| {
                if aside.as_ref().is_none_or(|a| x.arrived(el, a)) { return Ok(true); }
                let now = alike.as_ref().and_then(|(page, name, kind, ..)| x.alike(page, name, *kind));
                // A list that closes with the choice, and leaves the caret in its box, has done what it was asked.
                if choice && now == Some(0) { return Ok(true); }
                Err(if alike.as_ref().is_some_and(|(page, _, _, n, says)| now == Some(*n) && says.is_some() && page_says(page) == *says) { REPLACED.to_string() } else { DOUBT.to_string() })
            };
            // To choose a branch of a tree is not to open it.
            if choice && on_page(el) { if let Some(p) = el.pattern::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) { if let Some(true) = done(p.Select()) { return sent(self); } } }
            // The list of a drop-down closes at once if the page does not have the keyboard.
            if x_kind(el) == UIA_ComboBoxControlTypeId && on_page(el) { if let Some(top) = self.holder(el) { if self.shared(top) { return Err(SHARED.into()); } self.keyboard(top, el); } }
            if let Some(p) = el.pattern::<IUIAutomationInvokePattern>(UIA_InvokePatternId) { match done(p.Invoke()) { Some(true) => return sent(self), Some(false) => return Err("it is disabled".into()), None => {} } }
            if let Some(p) = el.pattern::<IUIAutomationTogglePattern>(UIA_TogglePatternId) { if let Some(true) = done(p.Toggle()) { return sent(self); } }
            if let Some(p) = el.pattern::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId) {
                let r = match p.CurrentExpandCollapseState() { Ok(ExpandCollapseState_Expanded) => Some(p.Collapse()), Ok(ExpandCollapseState_Collapsed) => Some(p.Expand()), _ => None };
                if let Some(Some(true)) = r.map(done) { return Ok(true); }
            }
            if let Some(p) = el.pattern::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) { if let Some(true) = done(p.Select()) { return sent(self); } }
            Ok(false)
        }
    }
}

/// What a control says, also one of another process (which GetWindowText refuses).
fn said(h: HWND) -> String {
    let n = send(h, WM_GETTEXTLENGTH, 0, 0).unwrap_or(0).clamp(0, 1 << 20) as usize;
    let mut b = vec![0u16; n + 1];
    let n = send(h, WM_GETTEXT, b.len(), b.as_mut_ptr() as isize).unwrap_or(0).max(0) as usize;
    String::from_utf16_lossy(&b[..n.min(b.len())])
}

/// The standard controls of a window, for when UI Automation has nothing to say about it (it can be switched off or
/// broken, and Wine has little of it).
fn plain_controls(parent: HWND, focus: HWND) -> Vec<Node<El>> {
    let mut out = vec![];
    let mut next = unsafe { GetWindow(parent, GW_CHILD) };
    while let Ok(h) = next {
        if h.is_invalid() { break; }
        next = unsafe { GetWindow(h, GW_HWNDNEXT) };
        let s = style(h).0;
        if s & WS_VISIBLE.0 == 0 { continue; }
        let kind = class(h).to_lowercase();
        let role = match &*kind {
            "button" => match s & 0xf { 2 | 3 | 5 | 6 => "CheckBox", 4 | 9 => "RadioButton", 7 => "Group", _ => "Button" },
            "static" => "Text", "msctls_trackbar32" => "Slider", k if k.contains("combobox") => "PopUpButton",
            _ if edits(h) => if s & ES_MULTILINE as u32 != 0 { "TextArea" } else { "TextField" }, _ => "Group",
        };
        let mut n = Node::new(El::window(h), role);
        let text = if kind == "static" || kind == "button" || edits(h) || role == "PopUpButton" { said(h).replace("\r\n", "\n") } else { String::new() };
        if matches!(role, "TextField" | "TextArea" | "PopUpButton") { n.value = if s & ES_PASSWORD as u32 != 0 && edits(h) { "•".repeat(text.chars().count()) } else { text }; } else { n.label = text.replace('&', ""); }
        n.enabled = unsafe { IsWindowEnabled(h).as_bool() };
        n.focused = h == focus;
        if matches!(role, "CheckBox" | "RadioButton") { n.check = Some(match send(h, BM_GETCHECK, 0, 0) { Some(1) => Check::On, Some(2) => Check::Mixed, _ => Check::Off }); }
        if role == "Slider" { let v = |m| send(h, m, 0, 0).unwrap_or(0) as f64; n.value = v(TBM_GETPOS).to_string(); n.range = Some((v(TBM_GETRANGEMIN), v(TBM_GETRANGEMAX))); }
        if role == "Group" { n.children = plain_controls(h, focus); }
        out.push(n);
    }
    out
}

/// All text, or the first `most` characters.
fn whole(t: &IUIAutomationTextPattern, most: i32) -> Option<String> { unsafe { Some(t.DocumentRange().ok()?.GetText(most).ok()?.to_string()) } }
fn combo_items(h: HWND) -> Vec<String> {
    let n = send(h, CB_GETCOUNT, 0, 0).unwrap_or(0).clamp(0, 5000);
    (0..n).map(|i| { let len = send(h, CB_GETLBTEXTLEN, i as usize, 0).unwrap_or(0).max(0) as usize; let mut b = vec![0u16; len + 2]; send(h, CB_GETLBTEXT, i as usize, b.as_mut_ptr() as isize); String::from_utf16_lossy(&b[..len]) }).collect()
}

/// A piece of another process's memory, for messages that point to what they say.
struct Lent { p: HANDLE, at: *mut core::ffi::c_void }
impl Lent {
    fn new(h: HWND) -> Option<Lent> { unsafe {
        let p = OpenProcess(PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE, false, thread(h).1).ok()?;
        let at = VirtualAllocEx(p, None, 128, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
        if at.is_null() { let _ = CloseHandle(p); return None; }
        Some(Lent { p, at })
    } }
}
impl Drop for Lent { fn drop(&mut self) { unsafe { let _ = VirtualFreeEx(self.p, self.at, 0, MEM_RELEASE); let _ = CloseHandle(self.p); } } }

fn date_picker(h: HWND) -> bool { class(h).to_lowercase().contains("sysdatetimepick32") }
/// What a standard date box holds. None if it is switched off, or does not say.
fn picked_date(h: HWND) -> Option<SYSTEMTIME> { unsafe {
    let m = Lent::new(h)?;
    if send(h, DTM_GETSYSTEMTIME, 0, m.at as isize)? != 0 { return None; }
    let mut t = SYSTEMTIME::default();
    ReadProcessMemory(m.p, m.at, &mut t as *mut _ as *mut _, std::mem::size_of::<SYSTEMTIME>(), None).ok()?;
    Some(t)
} }
fn pick_date(h: HWND, t: &SYSTEMTIME) -> bool { unsafe {
    let Some(m) = Lent::new(h) else { return false };
    WriteProcessMemory(m.p, m.at, t as *const _ as *const _, std::mem::size_of::<SYSTEMTIME>(), None).is_ok() && send(h, DTM_SETSYSTEMTIME, 0, m.at as isize).is_some_and(|r| r != 0)
} }

/// A date written the way this computer writes them: 5/4/2026 is in May where the month comes first.
fn local_date(text: &str) -> Option<(u32, u32, u32)> {
    let mut b = [0u16; 80];
    let n = unsafe { GetLocaleInfoEx(PCWSTR::null(), LOCALE_SSHORTDATE, Some(&mut b)) }.max(1) as usize - 1;
    let mut order: Vec<char> = String::from_utf16_lossy(&b[..n]).chars().filter(|c| matches!(c, 'y' | 'M' | 'd')).collect();
    order.dedup();
    let parts: Vec<u32> = text.split(|c: char| !c.is_ascii_digit()).filter(|p| !p.is_empty()).take(3).filter_map(|p| p.parse().ok()).collect();
    if parts.len() < 3 || order.len() != 3 { return None; }
    let get = |c: char| order.iter().position(|o| *o == c).map(|i| parts[i]);
    Some((get('y')?, get('M')?, get('d')?)).filter(|d| (1..=12).contains(&d.1) && (1..=31).contains(&d.2))
}

/// What a standard control shows of its text: "&Save" is Save with a line under the S, "&&" is one "&".
fn plain_name(s: &str) -> String {
    let mut out = String::new();
    let mut all = s.chars().peekable();
    while let Some(c) = all.next() { if c != '&' || matches!(all.peek(), None | Some(' ')) { out.push(c); } else if all.peek() == Some(&'&') { out.push('&'); all.next(); } }
    out
}
/// What is chosen in a drop-down that says it no other way.
fn chosen(el: &El) -> Option<String> { unsafe { el.pattern::<IUIAutomationSelectionPattern>(UIA_SelectionPatternId)?.GetCurrentSelection().ok()?.GetElement(0).ok()?.CurrentName().ok().map(|n| n.to_string()) } }

/// Put this in the place of what is selected in a standard text box. In a rich one it would look like what it replaces, a link too, and
/// a link that is none any more makes UI Automation go round in circles within the app, for good. So that is taken off first.
fn write_over(h: HWND, text: &[u16]) -> bool {
    if class(h).to_lowercase().contains("richedit") {
        if let Some(m) = Lent::new(h) {
            let (get, set, picked, link) = (WM_USER + 58, WM_USER + 68, 1, 0x20); // EM_GETCHARFORMAT, EM_SETCHARFORMAT, SCF_SELECTION, CFM_LINK
            // CHARFORMATW: its size, which parts of it count, what is on.
            let mut look = [0u32; 23];
            look[0] = 92;
            let put = |look: &[u32; 23]| unsafe { WriteProcessMemory(m.p, m.at, look.as_ptr() as *const _, 92, None) }.is_ok();
            if put(&look) && send(h, get, picked, m.at as isize).is_some() && unsafe { ReadProcessMemory(m.p, m.at, look.as_mut_ptr() as *mut _, 92, None) }.is_ok() && (look[1] & link == 0 || look[2] & link != 0) {
                look = [0; 23];
                (look[0], look[1]) = (92, link);
                if put(&look) { send(h, set, picked, m.at as isize); }
            }
        }
    }
    send(h, EM_REPLACESEL, 1, text.as_ptr() as isize).is_some()
}

/// A standard text box: takes text messages.
fn edits(h: HWND) -> bool { let c = class(h).to_lowercase(); c == "edit" || c.contains(".edit.") || c.contains("richedit") }

#[allow(non_upper_case_globals)]
impl Platform for Windows {
    type El = El;
    type Turn = Turn;

    fn apps(&mut self) -> Res<Vec<AppInfo>> {
        let front = app_pid(unsafe { GetForegroundWindow() });
        let mut out: Vec<AppInfo> = vec![];
        for t in tops().into_iter().filter(|t| !t.popup && !t.title.is_empty() && t.pid != 0) {
            if out.iter().any(|a| a.pid == t.pid) { continue; }
            let path = program(t.pid);
            let id = stem(&path);
            // Store apps share helper programs: their window says who they are.
            let name = if id == "ApplicationFrameHost" || id.is_empty() { t.title.clone() } else { described(&path).unwrap_or_else(|| id.clone()) };
            out.push(AppInfo { name, id, pid: t.pid, front: t.pid == front });
        }
        Ok(out)
    }

    /// A page in a browser that is running: in a new window, so that it is this agent's own, and in the profile of that very browser.
    /// Left to itself it would add a tab to whichever window was used last, be it another agent's or the user's.
    fn launch_in(&mut self, app: &AppInfo, page: &str) -> bool {
        let path = program(app.pid);
        let name = stem(&path).to_lowercase();
        if !["msedge", "chrome", "brave", "vivaldi", "chromium"].contains(&name.as_str()) || !(page.contains("://") || page.starts_with("about:")) { return false; }
        self.guard.arm(0, &name, Duration::from_secs(8));
        let profile: String = words_of(app.pid).into_iter().filter(|a| a.starts_with("--user-data-dir=")).map(|a| format!("\"{}\" ", a.trim_end_matches('\\'))).collect();
        start(&path, &format!("{profile}--new-window \"{}\"", page.replace('"', "%22")))
    }

    fn launch(&mut self, name: &str, document: Option<&str>) -> Res<()> {
        let running = name.parse().map(program).unwrap_or_default();
        let name = if running.is_empty() { name } else { running.as_str() };
        self.guard.arm(0, &stem(name), Duration::from_secs(8));
        // A file "opened" in File Explorer is shown in its folder: Explorer would hand it to the app it belongs to.
        let show = if stem(name).eq_ignore_ascii_case("explorer") && document.is_some_and(|d| std::path::Path::new(d).is_file()) { "/select," } else { "" };
        let args = document.map(|d| format!("{show}\"{}\"", d.replace('"', ""))).unwrap_or_default();
        if start(name, &args) { return Ok(()); }
        // Its name in the Start menu.
        let hit = start_menu().into_iter().filter_map(|(n, id)| { let (n, q) = (n.to_lowercase(), name.to_lowercase()); let rank = if n == q { 0 } else if n.starts_with(&q) { 1 } else if n.contains(&q) { 2 } else { return None }; Some((rank, n.len(), id)) }).min();
        let Some((_, _, id)) = hit else { return Err(format!("no app called \"{name}\"")) };
        if start(&format!("shell:AppsFolder\\{id}"), &args) { Ok(()) } else { Err(format!("could not start {name}")) }
    }

    fn windows(&mut self, app: &AppInfo) -> Res<Vec<Window<El>>> {
        let front = unsafe { GetForegroundWindow() };
        // A Store app starts in an ApplicationFrameHost window. Windows then
        // replaces its CoreWindow and the drawing process gets a new PID while
        // the frame owner remains the same. Match that owner and
        // the title, so a startup handle can be followed.
        let mine: Vec<Top> = tops().into_iter().filter(|t| belongs_to(t, app)).collect();
        let mut out = vec![];
        for t in &mine {
            let g = gui(t.h);
            // A dialog switches its owner off while it is open.
            let owner = unsafe { GetWindow(t.h, GW_OWNER) }.ok().filter(|o| !o.is_invalid());
            let modal = !t.popup && owner.is_some_and(|o| unsafe { IsWindowVisible(o).as_bool() && !IsWindowEnabled(o).as_bool() });
            if !t.popup && t.title.is_empty() && !modal && mine.iter().any(|o| !o.popup && !o.title.is_empty()) { continue; }
            out.push(Window { el: El::window(t.h), key: key_of(t.h), title: t.title.clone(), focused: !t.popup && (t.h == front || g.hwndActive == t.h), modal, popup: t.popup });
        }
        // The topmost dialog first, then the window the app is working in.
        out.sort_by_key(|w| (!w.modal, !w.focused));
        Ok(out)
    }

    fn tree(&mut self, window: &Window<El>, options: &ReadOptions) -> Res<Tree<El>> {
        let h = window_of(window.key);
        let bare = |partial| Tree { root: Node::new(window.el.clone(), "Window"), busy: false, partial };
        let browser = class(h).starts_with("Chrome_WidgetWin") || class(h).starts_with("Mozilla");
        let slept = browser && self.awake.call();
        let Ok(top) = (unsafe { self.uia.ElementFromHandle(h) }) else { let mut t = bare(false); t.root.children = plain_controls(h, gui(h).hwndFocus); return Ok(t) };
        let pid = app_pid(h);
        let read = |x: &Self| -> Option<(Node<El>, bool)> {
            let _turn = reader(h);
            let request = if options.search.is_some() { &x.all } else { &x.view };
            let s = match request.as_ref().and_then(|r| unsafe { top.BuildUpdatedCache(r) }.ok()) { Some(t) => Seen(t, None), None => Seen(unsafe { top.BuildUpdatedCache(&x.step.ask) }.ok()?, Some(&x.step)) };
            let mut limit = Limit { left: 20000, end: Instant::now() + Duration::from_secs(5), partial: false, names: HashMap::new() };
            let mut n = x.node(&s, false, true, unsafe { IsIconic(h).as_bool() }, gui(h).hwndFocus, x.focus.get(&pid), &mut limit)?;
            // A box is called what the words beside it say.
            fn rename(n: &mut Node<El>, names: &HashMap<String, String>) { if let Some(real) = names.get(&n.label) { n.label = real.clone(); } for c in &mut n.children { rename(c, names); } }
            if !limit.names.is_empty() { rename(&mut n, &limit.names); }
            // Some controls give several of their parts one id: then their names tell them apart.
            fn apart(n: &mut Node<El>, seen: &mut HashSet<Rc<[i32]>>) {
                if n.role != "Cell" && !seen.insert(n.el.id.clone()) {
                    let mut h = std::collections::hash_map::DefaultHasher::new();
                    n.label.hash(&mut h);
                    let mut id = n.el.id.to_vec();
                    id.push(h.finish() as i32);
                    n.el.id = id.into();
                    seen.insert(n.el.id.clone());
                }
                for c in &mut n.children { apart(c, seen); }
            }
            apart(&mut n, &mut HashSet::new());
            Some((n, limit.partial))
        };
        let Some((mut root, mut partial)) = read(self) else { return Ok(bare(true)) };
        // Browsers and Electron apps start describing their pages when they are asked for the first time.
        if browser && (self.woken.insert(pid) || slept) {
            fn count(n: &Node<El>) -> usize { 1 + n.children.iter().map(count).sum::<usize>() }
            fn page(n: &Node<El>) -> bool { n.role == "WebArea" && !n.children.is_empty() || n.children.iter().any(page) }
            let mut was = count(&root);
            for _ in 0..15 {
                std::thread::sleep(Duration::from_millis(100));
                if let Some((n, p)) = read(self) { let now = count(&n); (root, partial) = (n, p); if now == was && page(&root) { break; } was = now; }
            }
        }
        if root.children.is_empty() { root.children = plain_controls(h, gui(h).hwndFocus); }
        root.el = window.el.clone();
        Ok(Tree { root, busy: false, partial })
    }

    fn alive(&mut self, el: &El) -> bool { match &el.e { None => el.plain().is_some_and(|h| unsafe { IsWindow(Some(h)).as_bool() }), Some(x) => el.home().is_none_or(|h| unsafe { IsWindow(Some(h)).as_bool() }) && unsafe { x.CurrentControlType().is_ok() }
        // What WPF has taken off the window goes on answering, but has no place any more. Nor has a row that is only out of view.
        && (matches!(x_kind(el), UIA_DataItemControlTypeId | UIA_ListItemControlTypeId) || el.framework() != "WPF" || unsafe { x.CurrentBoundingRectangle() }.is_ok_and(|r| r.right > r.left)) } }

    fn rect(&mut self, el: &El) -> Option<Rect> {
        let Some(x) = &el.e else { return el.plain().map(frame) };
        unsafe { x.CurrentBoundingRectangle().ok().map(rect).filter(|r| r.w > 0.0 && r.h > 0.0) }
    }

    fn press(&mut self, el: &El) -> Res<bool> {
        let late = Cell::new(false);
        let pressed = self.send_press(el, &late)?;
        // A dialog that opened answers meanwhile, and so does an app that was only slow, in the end. One that hangs may never see the press.
        if let Some(h) = el.home().filter(|_| pressed && late.get()) {
            let end = Instant::now() + Duration::from_secs(5);
            while !answers(h) { if Instant::now() >= end { return Err("the app stopped answering, and it cannot be told if the press counted: look before you press it again".into()); } std::thread::sleep(Duration::from_millis(50)); }
        }
        Ok(pressed)
    }

    /// Commands of a standard menu bar are sent straight to the window.
    fn menu(&mut self, w: &Window<El>, path: &[&str]) -> bool {
        unsafe {
            let h = window_of(w.key);
            let mut m = GetMenu(h);
            if m.is_invalid() { return false; }
            let clean = |s: &str| s.replace('&', "").split('\t').next().unwrap_or("").to_lowercase().trim_end_matches(['…', '.', ' ']).to_string();
            for (i, part) in path.iter().enumerate() {
                // Apps fill in and enable the items of a menu when it is about to open.
                if i > 0 { send(h, WM_INITMENUPOPUP, m.0 as usize, 0); }
                let mut found = None;
                for n in 0..GetMenuItemCount(Some(m)).max(0) {
                    let mut b = [0u16; 256];
                    let len = GetMenuStringW(m, n as u32, Some(&mut b), MF_BYPOSITION);
                    if len > 0 && clean(&String::from_utf16_lossy(&b[..len as usize])) == clean(part) { found = Some(n); break; }
                }
                let Some(n) = found else { return false };
                if GetMenuState(m, n as u32, MF_BYPOSITION) & (MF_GRAYED | MF_DISABLED).0 != 0 { return false; }
                let sub = GetSubMenu(m, n);
                if i + 1 == path.len() { return sub.is_invalid() && post(h, WM_COMMAND, GetMenuItemID(m, n) as usize, 0).is_ok(); }
                if sub.is_invalid() { return false; }
                m = sub;
            }
            false
        }
    }

    fn expand(&mut self, el: &El, open: bool) -> bool {
        // A standard tree does not tell its app of a branch that was opened in any other way than by mouse or keyboard.
        if let Some(h) = self.holder(el).filter(|h| x_kind(el) == UIA_TreeItemControlTypeId && class(*h).to_lowercase().contains("systreeview32")) {
            let Some(p) = el.pattern::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) else { return false };
            if unsafe { p.Select() }.is_ok() { send(h, WM_KEYDOWN, if open { VK_ADD } else { VK_SUBTRACT }.0 as usize, 1); }
            return true;
        }
        let Some(p) = el.pattern::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId) else { return false };
        let _ = unsafe { if open { p.Expand() } else { p.Collapse() } };
        true
    }

    fn focus(&mut self, w: &Window<El>, el: &El) -> bool {
        let top = window_of(w.key);
        if self.shared(top) {
            self.focus.remove(&app_pid(top));
            let ok = self.writable(top, el);
            if ok { self.focus.insert(app_pid(top), el.clone()); }
            return ok;
        }
        if let Some(h) = el.hwnd().filter(|h| *h != top) {
            if gui(top).hwndFocus == h { return true; }
            let kind = class(h);
            // Browsers put their whole page in one window: that one having the keyboard says nothing about the field.
            if !kind.starts_with("Chrome_") && !kind.starts_with("Mozilla") {
                return self.give_keys(top, h);
            }
        }
        if self.keyboard(top, el) { self.focus.remove(&app_pid(top)); return true; }
        if matches!(&*el.framework(), "XAML" | "WPF") && el.pattern::<IUIAutomationTextPattern>(UIA_TextPatternId).is_some() { self.focus.insert(app_pid(top), el.clone()); return true; }
        self.focus.remove(&app_pid(top));
        false
    }

    fn leave_box(&mut self, w: &Window<El>, el: &El) -> bool {
        let top = window_of(w.key);
        // A box with a window of its own is left for the next thing that takes the keyboard.
        if let Some(h) = el.hwnd().filter(|h| *h != top && edits(*h)) {
            let f = gui(top).hwndFocus;
            // An app that draws itself anew can leave the keyboard with nobody. If somebody else has it, the box has been left already.
            let nobody = f.is_invalid() || f == top || !unsafe { IsWindowVisible(f) }.as_bool();
            if f != h && std::env::var_os("CU_TRACE").is_some() { eprintln!("{} the box to be left does not have the keyboard, {} does", tick(), if nobody { "nobody".into() } else { class(f) }); }
            if f != h && !(nobody && self.give_keys(top, h)) { return false; }
            // The next that takes the keyboard, after it if there is one. (GetNextDlgTabItem never returns from some windows.) What the
            // box is a part of gives the keyboard back to it, and a radio button that gets it is chosen by that.
            let all = each_window(Some(top));
            let at = all.iter().position(|x| *x == h).map_or(0, |i| i + 1);
            let able = |x: &HWND| *x != h && style(*x).0 & (WS_TABSTOP.0 | WS_VISIBLE.0 | WS_DISABLED.0) == WS_TABSTOP.0 | WS_VISIBLE.0 && unsafe { IsWindowVisible(*x).as_bool() && IsWindowEnabled(*x).as_bool() && !IsChild(*x, h).as_bool() }
                && !(class(*x).to_lowercase().contains("button") && matches!(style(*x).0 & 0xf, 4 | 9));
            return all[at..].iter().chain(&all[..at]).filter(|x| able(x)).take(8).any(|n| { self.give_keys(top, *n); gui(top).hwndFocus != h });
        }
        let has = |x: &IUIAutomationElement| unsafe { x.CurrentHasKeyboardFocus() }.is_ok_and(|b| b.as_bool());
        let Some(x) = el.e.clone().filter(|x| has(x)) else { return false };
        // The page takes the keyboard. In a window drawn by its app another control does, for the window itself would come to the front.
        let next = if on_page(el) {
            let mut up = x.clone();
            loop {
                let Ok(p) = (unsafe { self.step.walk.GetParentElement(&up) }) else { return false };
                up = p;
                if unsafe { up.CurrentControlType() }.is_ok_and(|k| k == UIA_DocumentControlTypeId) { break Some(up); }
            }
        } else {
            let able = |x: &IUIAutomationElement| unsafe { x.CurrentIsEnabled() }.is_ok_and(|b| b.as_bool()) && matches!(unsafe { x.CurrentControlType() }.unwrap_or_default(), UIA_ButtonControlTypeId | UIA_CheckBoxControlTypeId | UIA_EditControlTypeId | UIA_RadioButtonControlTypeId | UIA_ComboBoxControlTypeId | UIA_SliderControlTypeId | UIA_ListControlTypeId);
            let all = unsafe { self.uia.ElementFromHandle(top).and_then(|t| t.FindAll(TreeScope_Descendants, &self.uia.CreatePropertyCondition(UIA_IsKeyboardFocusablePropertyId, &VARIANT::from(true))?)) };
            all.ok().and_then(|a| (0..unsafe { a.Length() }.unwrap_or(0)).filter_map(|i| unsafe { a.GetElement(i) }.ok()).find(|o| able(o) && !unsafe { self.uia.CompareElements(o, &x) }.is_ok_and(|b| b.as_bool())))
        };
        let Some(up) = next else { return false };
        self.stirred.set(Some(Instant::now()));
        if !self.take_keys(top, &up) { return false; }
        self.wait(top, 400, &|| !has(&x))
    }

    fn far_row(&mut self, w: &Window<El>, name: &str) -> Option<El> {
        unsafe {
            let top = self.uia.ElementFromHandle(window_of(w.key)).ok()?;
            let lists = top.FindAll(TreeScope_Descendants, &self.uia.CreatePropertyCondition(UIA_IsItemContainerPatternAvailablePropertyId, &VARIANT::from(true)).ok()?).ok()?;
            for i in 0..lists.Length().ok()? {
                let Ok(list) = lists.GetElement(i).and_then(|l| l.GetCurrentPatternAs::<IUIAutomationItemContainerPattern>(UIA_ItemContainerPatternId)) else { continue };
                let Ok(row) = list.FindItemByProperty(None, UIA_NamePropertyId, &VARIANT::from(BSTR::from(name))) else { continue };
                if let Ok(p) = row.GetCurrentPatternAs::<IUIAutomationVirtualizedItemPattern>(UIA_VirtualizedItemPatternId) { let _ = p.Realize(); }
                let el = El::of(row);
                self.scroll_into_view(&el);
                return Some(el);
            }
            None
        }
    }

    /// Explorer often opens the folder of a file without choosing the file.
    fn choose_file(&mut self, key: u64, file: &str) -> bool {
        let whole = file.rsplit(['/', '\\']).next().unwrap_or(file).to_lowercase();
        let short = whole.rsplit_once('.').map_or(whole.as_str(), |s| s.0).to_string();
        let end = Instant::now() + Duration::from_millis(2000);
        while Instant::now() < end {
            let all = self.element(window_of(key)).and_then(|t| t.e).map(|t| self.options(&t)).unwrap_or_default();
            // Explorer may leave the ending of a name out.
            if let Some((row, _)) = all.iter().find(|(_, n)| n.to_lowercase() == whole).or_else(|| all.iter().find(|(_, n)| n.to_lowercase() == short)) { if self.select(row) { return true; } }
            std::thread::sleep(Duration::from_millis(60));
        }
        false
    }

    fn select(&mut self, el: &El) -> bool {
        if let Some(done) = self.choose_in_standard(el) { return done; }
        // On a page this is a press, which can be lost: see `press`.
        if on_page(el) { return false; }
        let Some(p) = el.pattern::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) else { return false };
        unsafe { p.Select().is_ok() && p.CurrentIsSelected().is_ok_and(|b| b.as_bool()) }
    }

    fn scroll_into_view(&mut self, el: &El) -> bool {
        unsafe {
            let Some(x) = &el.e else { return false };
            if el.framework() == "WPF" { return self.scroll_around(x); }
            // What is in a control of its own can be in view there, and that control not in its window.
            if !on_page(el) { self.scroll_window(el); }
            if !x.CurrentIsOffscreen().is_ok_and(|b| b.as_bool()) { return true; }
            if !el.pattern::<IUIAutomationScrollItemPattern>(UIA_ScrollItemPatternId).is_some_and(|p| p.ScrollIntoView().is_ok()) { return false; }
        }
        // Wait until it has arrived.
        if let (Some(h), Some(x)) = (self.holder(el), &el.e) { self.wait(h, 400, &|| !unsafe { x.CurrentIsOffscreen() }.is_ok_and(|b| b.as_bool())); }
        let mut was = self.rect(el);
        for _ in 0..30 { std::thread::sleep(Duration::from_millis(15)); let now = self.rect(el); if now == was && now.is_some() { break; } was = now; }
        true
    }

    fn text(&mut self, el: &El) -> String {
        let clean = |s: String| s.replace("\r\n", "\n").replace('\r', "\n");
        unsafe {
            let Some(x) = &el.e else {
                let Some(h) = el.plain() else { return String::new() };
                return if style(h).0 & WS_CHILD.0 != 0 { clean(said(h)) } else { self.element(h).map(|x| self.text(&x)).unwrap_or_default() };
            };
            if let Some(h) = el.hwnd().filter(|h| class(*h).to_lowercase().contains("richedit")) { return clean(said(h)); }
            let kind = x_kind(el);
            // An empty box on a page gives its name for its text, if one asks further.
            if let Some(p) = el.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId) { if let Ok(v) = p.CurrentValue() { if !v.is_empty() || kind == UIA_EditControlTypeId && on_page(el) { return clean(v.to_string()); } } }
            if kind == UIA_ComboBoxControlTypeId { if let Some(v) = chosen(el) { return v; } }
            if let Some(t) = el.pattern::<IUIAutomationTextPattern>(UIA_TextPatternId).and_then(|p| whole(&p, -1)) { return clean(t); }
            // One that is just being taken away still has a name, which is no text.
            if kind == UIA_EditControlTypeId { return String::new(); }
            // A container: the text of everything in it.
            let mut out: Vec<String> = vec![];
            if let Ok(found) = self.uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(UIA_TextControlTypeId.0)).and_then(|c| x.FindAll(TreeScope_Descendants, &c)) {
                for i in 0..found.Length().unwrap_or(0).min(5000) { if let Ok(s) = found.GetElement(i).and_then(|t| t.CurrentName()) { if !s.is_empty() { out.push(s.to_string()); } } }
            }
            if out.is_empty() { x.CurrentName().map(|s| s.to_string()).unwrap_or_default() } else { out.join("\n") }
        }
    }

    fn set_text(&mut self, el: &El, text: &str) -> bool {
        if let Some(h) = el.hwnd().filter(|h| edits(*h)) {
            if style(h).0 & ES_READONLY as u32 != 0 { return false; }
            // As if typed: it can be undone, and the app hears of the change.
            let t = wide(&text.replace("\r\n", "\n").replace('\n', "\r\n"));
            return send(h, EM_SETSEL, 0, -1).is_some() && write_over(h, &t);
        }
        // An editor on a page changes its text when it is told to, and does not tell the page. It cannot be told from a plain box of
        // several lines, so those are written in with keys.
        if on_page(el) && several_lines(el) { return false; }
        self.stirred.set(Some(Instant::now()));
        let done = el.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId).is_some_and(|p| unsafe { !p.CurrentIsReadOnly().is_ok_and(|r| r.as_bool()) && p.SetValue(&BSTR::from(text)).is_ok() });
        // A table of WPF hands a changed row on to its app when it is done with the row, which it is told by pressing it.
        if done && el.framework() == "WPF" && el.pattern::<IUIAutomationGridItemPattern>(UIA_GridItemPatternId).is_some() {
            let row = el.e.as_ref().and_then(|x| unsafe { self.step.walk.GetParentElement(x) }.ok()).map(El::of).filter(|r| x_kind(r) == UIA_DataItemControlTypeId);
            if let Some(p) = row.and_then(|r| r.pattern::<IUIAutomationInvokePattern>(UIA_InvokePatternId)) { let _ = unsafe { p.Invoke() }; }
        }
        done
    }

    fn rename(&mut self, w: &Window<El>, el: &El, name: &str) -> Option<Res<String>> {
        let h = window_of(w.key);
        if class(h) != "CabinetWClass" { return None; }
        // In a list with columns the name is a cell of the file's row.
        let mut x = el.e.clone()?;
        for _ in 0..3 { unsafe { if x.CurrentControlType().ok()? == UIA_ListItemControlTypeId { return Some(crate::files::rename(h, &said(h), &x.CurrentName().ok()?.to_string(), name)); } x = self.step.walk.GetParentElement(&x).ok()?; } }
        None
    }

    fn insert_text(&mut self, w: &Window<El>, text: &str) -> bool {
        let h = window_of(w.key);
        self.why = None;
        if self.shared(h) { return self.focus.get(&app_pid(h)).cloned().is_some_and(|el| self.append(h, &el, text)); }
        self.regain(h);
        if !self.real(w) && !self.focus.contains_key(&app_pid(h)) { self.someone_listens(h); }
        let to = gui(h).hwndFocus;
        if !to.is_invalid() && edits(to) && style(to).0 & ES_READONLY as u32 == 0 {
            // A single line ends the typing with a key press the app may be waiting for.
            if text.contains('\n') && style(to).0 & ES_MULTILINE as u32 == 0 { return false; }
            let t = wide(&text.replace("\r\n", "\n").replace('\n', "\r\n"));
            return write_over(to, &t);
        }
        let Some(el) = self.focus.get(&app_pid(h)).cloned() else { return false };
        self.splice(&el, text) == Some(true)
    }

    fn select_text(&mut self, el: &El, start: usize, len: usize) -> bool {
        if let Some(h) = el.hwnd().filter(|h| edits(*h)) {
            let (a, b) = self.units(el, h, start, len);
            return send(h, EM_SETSEL, a, b as isize).is_some();
        }
        self.pick(el, start, len).is_some()
    }

    fn replace(&mut self, el: &El, start: usize, len: usize, text: &str) -> bool {
        let Some(h) = el.hwnd().filter(|h| edits(*h) && style(*h).0 & ES_READONLY as u32 == 0) else { return false };
        let (a, b) = self.units(el, h, start, len);
        let t = wide(&text.replace("\r\n", "\n").replace('\n', "\r\n"));
        send(h, EM_SETSEL, a, b as isize).is_some() && write_over(h, &t)
    }

    fn checked(&mut self, el: &El) -> Option<bool> { if let Some(h) = el.plain() { return send(h, BM_GETCHECK, 0, 0).map(|v| v == 1); } mark(el) }

    fn number(&mut self, el: &El) -> Option<(f64, f64, f64)> {
        if let Some(h) = el.trackbar() { return track(h); }
        let p = el.pattern::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId)?;
        unsafe { Some((p.CurrentValue().ok()?, p.CurrentMinimum().ok()?, p.CurrentMaximum().ok()?)).filter(|v| v.2 > v.1) }
    }
    fn set_number(&mut self, el: &El, v: f64) -> bool {
        if let Some(h) = el.trackbar() {
            let across = if style(h).0 & 2 != 0 { WM_VSCROLL } else { WM_HSCROLL };
            let n = v.round() as i32 as usize;
            // Moved, then its window is told as if the user had let go of the knob there.
            return send(h, TBM_SETPOS, 1, n as isize).is_some() && unsafe { GetParent(h) }.is_ok_and(|p| send(p, across, 4 | (n & 0xffff) << 16, h.0 as isize).is_some() && send(p, across, 8, h.0 as isize).is_some());
        }
        el.pattern::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId).is_some_and(|p| unsafe { p.SetValue(v).is_ok() })
    }

    fn choose(&mut self, w: &Window<El>, el: &El, option: &str) -> Res<()> {
        let q = option.to_lowercase();
        if let Some(h) = el.hwnd().filter(|h| class(*h).to_lowercase().contains("combobox")) {
            // A standard drop-down is set directly, then its window is told as if the user had picked.
            let all = combo_items(h);
            let exact = all.iter().position(|o| o.to_lowercase() == q);
            // One that can be typed in takes any text: "red" is not "dark red" there.
            if exact.is_none() { if let Some(done) = self.type_into_combo(w, el, option) { return done; } }
            if !all.is_empty() {
                let i = exact.or_else(|| all.iter().position(|o| o.to_lowercase().contains(&q))).ok_or_else(|| format!("no option \"{option}\"; have: {}", all.join(", ")))?;
                send(h, CB_SETCURSEL, i, 0);
                unsafe { if let Ok(parent) = GetParent(h) { let id = GetDlgCtrlID(h) as usize & 0xffff; for what in [CBN_SELENDOK, CBN_SELCHANGE] { post(parent, WM_COMMAND, id | (what as usize) << 16, h.0 as isize)?; } } }
                return Ok(());
            }
        } else if let Some(done) = self.type_into_combo(w, el, option) { return done; }
        let x = el.e.clone().ok_or("this drop-down has no list")?;
        if matches!(&*el.framework(), "Chrome" | "Gecko") && self.choose_on_page(w, el, &x, &q)? { return Ok(()); }
        let list = el.pattern::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId);
        let opened = list.as_ref().is_some_and(|p| unsafe { p.Expand().is_ok() }) || self.press(el)?;
        if !opened { let at = self.rect(el).ok_or("it has no place on screen")?.center(); self.mouse(w, at, Mouse::Click { right: false, count: 1 }, Mods::default())?; }
        let app = AppInfo { name: String::new(), id: String::new(), pid: app_pid(window_of(w.key)), front: false };
        let end = Instant::now() + Duration::from_millis(1500);
        loop {
            let mut all = self.options(&x);
            for p in self.windows(&app)?.iter().filter(|p| p.popup) { if let Some(e) = self.element(window_of(p.key)).and_then(|e| e.e) { all.extend(self.options(&e)); } }
            if let Some(i) = all.iter().position(|(_, n)| n.to_lowercase() == q).or_else(|| all.iter().position(|(_, n)| n.to_lowercase().contains(&q))) {
                let done = self.select(&all[i].0) || self.press(&all[i].0)?;
                if let Some(p) = &list { unsafe { let _ = p.Collapse(); } }
                if done { return Ok(()); }
                let at = self.rect(&all[i].0).ok_or("the option has no place on screen")?.center();
                return self.mouse(w, at, Mouse::Click { right: false, count: 1 }, Mods::default());
            }
            if Instant::now() > end { if let Some(p) = &list { unsafe { let _ = p.Collapse(); } } return Err(format!("no option \"{option}\"; have: {}", all.iter().map(|(_, n)| n.as_str()).collect::<Vec<_>>().join(", "))); }
            std::thread::sleep(Duration::from_millis(30));
        }
    }

    fn offers(&mut self, el: &El) -> Vec<String> {
        let names = match el.hwnd().filter(|h| class(*h).to_lowercase().contains("combobox")) {
            Some(h) => combo_items(h),
            None => el.e.as_ref().map(|x| self.options(x)).unwrap_or_default().into_iter().map(|o| o.1).collect(),
        };
        names.into_iter().filter(|n| !n.is_empty()).collect()
    }

    fn date(&mut self, el: &El) -> Vec<Part<El>> { self.date_parts(el) }

    fn put_date(&mut self, w: &Window<El>, el: &El, when: &When) -> Option<bool> {
        if let Some(h) = el.hwnd().filter(|h| date_picker(*h)) {
            let old = picked_date(h).unwrap_or_else(|| unsafe { GetLocalTime() });
            let (d, t) = (when.date, when.time);
            let want = SYSTEMTIME { wYear: d.map_or(old.wYear, |d| d.0 as u16), wMonth: d.map_or(old.wMonth, |d| d.1 as u16), wDay: d.map_or(old.wDay, |d| d.2 as u16), wHour: t.map_or(old.wHour, |t| t.0 as u16), wMinute: t.map_or(old.wMinute, |t| t.1 as u16), wSecond: t.map_or(old.wSecond, |t| t.2 as u16), ..old };
            let same = |a: &SYSTEMTIME| (a.wYear, a.wMonth, a.wDay, a.wHour, a.wMinute, a.wSecond) == (want.wYear, want.wMonth, want.wDay, want.wHour, want.wMinute, want.wSecond);
            if same(&old) { return Some(true); }
            // It tells its window only of what the keyboard does to it, so the last step to the date is a key: there and back. In
            // the days of a month that is not always the way back, but it is in another part of the date.
            self.give_keys(window_of(w.key), h);
            let press = |h: HWND, k: VIRTUAL_KEY| send(h, WM_KEYDOWN, k.0 as usize, 1 | 1 << 24).is_some() && send(h, WM_KEYUP, k.0 as usize, 1 | 1 << 24 | 3 << 30).is_some();
            for _ in 0..4 {
                for (there, back) in [(VK_UP, VK_DOWN), (VK_DOWN, VK_UP)] {
                    if !pick_date(h, &want) { return Some(false); }
                    if !press(h, there) || !press(h, back) { return Some(false); }
                    if picked_date(h).is_some_and(|t| same(&t)) { return Some(true); }
                }
                press(h, VK_RIGHT);
            }
            return Some(false);
        }
        if on_page(el) { return None; }
        // Drawn by the app: it reads the unmistakable form.
        let (y, m, d) = when.date?;
        let value = el.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId)?;
        self.keyboard(window_of(w.key), el);
        Some(unsafe { value.SetValue(&BSTR::from(format!("{y:04}-{m:02}-{d:02}"))) }.is_ok())
    }

    fn scroll_to(&mut self, el: &El, fraction: f64) -> bool {
        unsafe {
            // The thing itself, or the nearest thing around it that scrolls, or the first one in it.
            let Some(mut x) = el.e.clone().or_else(|| self.element(el.plain()?).and_then(|e| e.e)) else { return false };
            let scroll = |x: &IUIAutomationElement| x.GetCurrentPatternAs::<IUIAutomationScrollPattern>(UIA_ScrollPatternId).ok().filter(|p| p.CurrentVerticallyScrollable().is_ok_and(|b| b.as_bool()));
            let set = |p: IUIAutomationScrollPattern| p.SetScrollPercent(UIA_ScrollPatternNoScroll, fraction * 100.0).is_ok();
            if let Some(p) = scroll(&x) { return set(p); }
            if el.e.is_none() {
                let inside = self.uia.CreatePropertyCondition(UIA_ScrollVerticallyScrollablePropertyId, &VARIANT::from(true)).and_then(|c| x.FindFirst(TreeScope_Descendants, &c));
                return inside.ok().and_then(|x| scroll(&x)).is_some_and(set);
            }
            let Ok(walk) = self.uia.ControlViewWalker() else { return false };
            for _ in 0..30 { let Ok(p) = walk.GetParentElement(&x) else { return false }; if let Some(p) = scroll(&p) { return set(p); } x = p; }
            false
        }
    }

    fn begin_input(&mut self, w: &Window<El>) -> Res<()> {
        let h = window_of(w.key);
        unsafe {
            if !IsWindow(Some(h)).as_bool() { return Err("that window is gone".into()); }
            // A minimized window draws nothing and takes no clicks: open it behind all others.
            if IsIconic(h).as_bool() { let _ = ShowWindow(h, SW_SHOWNOACTIVATE); let _ = SetWindowPos(h, Some(HWND_BOTTOM), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE); std::thread::sleep(Duration::from_millis(80)); }
        }
        Ok(())
    }
    fn end_input(&mut self) {}

    fn caught_up(&mut self, w: &Window<El>) -> bool {
        let (h, start) = (window_of(w.key), Instant::now());
        if ["WindowsForms", "HwndWrapper"].iter().any(|c| class(h).starts_with(c)) { caught_up(h, 1000); }
        start.elapsed() > Duration::from_millis(15)
    }
    fn aim(&mut self, e: Option<&El>) { self.aim = e.cloned(); }
    fn mouse(&mut self, w: &Window<El>, mut at: Point, what: Mouse, mods: Mods) -> Res<()> {
        let top = window_of(w.key);
        // Where the thing is by now, if this is about one. None: it is gone.
        let aim = self.aim.take();
        let place = |x: &mut Self, at: Point| aim.as_ref().map_or(Some(at), |e| x.rect(e).map(|r| r.center()));
        const GONE: &str = "the app has just put something else there; nothing was pressed";
        // What is clicked takes the keyboard.
        if self.shared(top) && (mods != Mods::default() || matches!(what, Mouse::Click { .. } | Mouse::Drag { .. })) { return Err(SHARED.into()); }
        self.focus.remove(&app_pid(top));
        // What gets the keyboard is scrolled into view by Windows Forms, and with the first of two clicks the second would go elsewhere.
        let mut control = false;
        if let (Mouse::Click { right: false, count: 2.. }, Some(_)) = (&what, &aim) {
            let h = self.under(top, at).0;
            control = h != top && class(h).starts_with("WindowsForms");
            if control && gui(top).hwndFocus != h && self.give_keys(top, h) && !caught_up(h, 1000) { return Err(GONE.into()); }
        }
        // The real mouse goes to a place on the screen, and a window that moves just then slips away under it. What is told to a control
        // of its own moves along with that.
        if self.real(w) && !(control && mods == Mods::default()) {
            at = place(self, at).ok_or(GONE)?;
            // The real mouse touches whatever lies on top there.
            let ends = if let Mouse::Drag { to } = &what { vec![at, *to] } else { vec![at] };
            for p in ends { if let Some(who) = covered(top, p) { return Err(format!("{who} covers that place; nothing was pressed")); } }
            return with_real_keys(mods, || self.real_mouse(top, at, what, aim.as_ref()));
        }
        // An open menu takes the mouse only where it is, and a click beside the window would reach nobody.
        let inside = |at: Point, h: HWND| { let r = frame(h); at.x >= r.x && at.y >= r.y && at.x < r.x + r.w && at.y < r.y + r.h };
        let top = if w.popup && !inside(at, top) { let pid = app_pid(top); tops().into_iter().find(|t| t.pid == pid && inside(at, t.h)).map_or(top, |t| t.h) } else { top };
        if matches!(what, Mouse::Click { .. }) && !inside(at, top) { return Err("it is out of view; nothing was pressed".into()); }
        let (mut h, mut p) = self.under(top, at);
        let pack = |p: POINT| ((p.y as u16 as isize) << 16) | p.x as u16 as isize;
        let held = (if mods.ctrl { 8 } else { 0 }) | (if mods.shift { 4 } else { 0 });
        for i in 0.. {
            if class(h).starts_with("WindowsForms") && !caught_up(h, 1000) { return Err(GONE.into()); }
            // It may have moved since it was looked up. A place in a control of its own moves along with that, once it is known.
            let now = place(self, at).ok_or(GONE)?;
            if (now.x - at.x).abs() < 1.0 && (now.y - at.y).abs() < 1.0 { break; }
            if i == 5 { return Err("it does not stay in one place; nothing was pressed".into()); }
            at = now;
            if matches!(what, Mouse::Click { .. }) && !inside(at, top) { return Err("it is out of view; nothing was pressed".into()); }
            (h, p) = self.under(top, at);
        }
        with_keys(h, mods, || {
            // Apps look at where the mouse came from.
            post(h, WM_MOUSEMOVE, held, pack(p))?;
            match what {
                Mouse::Move => {}
                Mouse::Click { right, count } => {
                    let (down, up, again, bit) = if right { (WM_RBUTTONDOWN, WM_RBUTTONUP, WM_RBUTTONDBLCLK, 2) } else { (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK, 1) };
                    let doubles = unsafe { GetClassLongW(h, GCL_STYLE) } & CS_DBLCLKS.0 != 0;
                    for i in 0..count { post(h, if i % 2 == 1 && doubles { again } else { down }, held | bit, pack(p))?; post(h, up, held, pack(p))?; }
                }
                Mouse::Scroll { dx, dy } => {
                    let screen = pack(POINT { x: at.x.round() as i32, y: at.y.round() as i32 });
                    // The amount is 16 bits: long ways go in several turns.
                    for (m, mut n) in [(WM_MOUSEWHEEL, dy), (WM_MOUSEHWHEEL, -dx)] { while n != 0 { let now = n.clamp(-200, 200); n -= now; post(h, m, held | ((now * 120) as i16 as u16 as usize) << 16, screen)?; } }
                }
                Mouse::Drag { to } => {
                    post(h, WM_LBUTTONDOWN, held | 1, pack(p))?;
                    for i in 1..=12 {
                        std::thread::sleep(Duration::from_millis(8));
                        let t = i as f64 / 12.0;
                        // What has caught the mouse gets the rest of the movement.
                        let c = gui(top).hwndCapture;
                        let to_h = if c.is_invalid() { h } else { c };
                        let mut q = POINT { x: (at.x + (to.x - at.x) * t).round() as i32, y: (at.y + (to.y - at.y) * t).round() as i32 };
                        unsafe { let _ = ScreenToClient(to_h, &mut q); }
                        post(to_h, WM_MOUSEMOVE, held | 1, pack(q))?;
                        if i == 12 { post(to_h, WM_LBUTTONUP, held, pack(q))?; }
                    }
                }
            }
            Ok(())
        })
    }

    fn key(&mut self, w: &Window<El>, key: &str, mut mods: Mods) -> Res<()> {
        let (vk, shift, extended) = virtual_key(key).ok_or_else(|| format!("unknown key {key}"))?;
        mods.shift |= shift;
        let top = window_of(w.key);
        if self.shared(top) { return Err(SHARED.into()); }
        self.regain(top);
        self.wake(top);
        if self.real(w) { return with_real_keys(mods, || { strike(vk, extended, true); strike(vk, extended, false); Ok(()) }); }
        if mods.meta { return Err("keys with Windows go to the system, not to an app: use foreground".into()); }
        if let Some(el) = self.focus.get(&app_pid(window_of(w.key))) { if self.edit(el, key, mods) { return Ok(()); } } else { self.someone_listens(window_of(w.key)); }
        let h = self.keys_go_to(window_of(w.key));
        let scan = unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) } as isize;
        let alt = mods.alt && !mods.ctrl;
        let base = 1 | scan << 16 | if extended { 1 << 24 } else { 0 } | if alt { 1 << 29 } else { 0 };
        let (down, up) = if alt { (WM_SYSKEYDOWN, WM_SYSKEYUP) } else { (WM_KEYDOWN, WM_KEYUP) };
        with_keys(h, mods, || { post(h, down, vk as usize, base)?; post(h, up, vk as usize, base | 1 << 30 | 1 << 31) })
    }

    fn type_text(&mut self, w: &Window<El>, text: &str) -> Res<()> {
        let h = window_of(w.key);
        if self.real(w) {
            let one = |u: u16, flags| INPUT { r#type: INPUT_KEYBOARD, Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: VIRTUAL_KEY(0), wScan: u, dwFlags: KEYEVENTF_UNICODE | flags, time: 0, dwExtraInfo: 0 } } };
            for c in text.chars() {
                match c { '\n' => { strike(VK_RETURN.0, false, true); strike(VK_RETURN.0, false, false); } '\t' => { strike(VK_TAB.0, false, true); strike(VK_TAB.0, false, false); }
                    c => { let mut b = [0u16; 2]; let all: Vec<INPUT> = c.encode_utf16(&mut b).iter().flat_map(|u| [one(*u, KEYBD_EVENT_FLAGS(0)), one(*u, KEYEVENTF_KEYUP)]).collect(); unsafe { SendInput(&all, std::mem::size_of::<INPUT>() as i32); } } }
            }
            return Ok(());
        }
        if self.shared(h) { return Err(self.why.take().unwrap_or_else(|| SHARED.into())); }
        if !self.focus.contains_key(&app_pid(h)) && !self.someone_listens(h) { return Err("no field in this window has the caret, so nothing was typed: click the one you mean first".into()); }
        let mut to = self.keys_go_to(h);
        for c in text.chars() {
            // The letters after such a key would overtake what Windows makes of it, so it has to be over first.
            match c { '\n' | '\t' => { self.key(w, if c == '\n' { "return" } else { "tab" }, Mods::default())?; for _ in 0..4 { caught_up(to, 1000); } settle(thread(to).1, 300); to = self.keys_go_to(h); }, c => { let mut b = [0u16; 2]; for u in c.encode_utf16(&mut b) { post(to, WM_CHAR, *u as usize, 1)?; } } }
        }
        Ok(())
    }

    fn turn(&self, name: &str, ms: u64) -> Option<Turn> { Turn::take(name, ms) }
    fn front(&mut self) -> Option<u64> { Some(self.hidden_front().unwrap_or_else(|| unsafe { GetForegroundWindow() })).filter(|h| !h.is_invalid()).map(key_of) }
    fn bring_to_front(&mut self, key: u64, back: bool) -> bool {
        let from = self.guard.stand_down(key as isize, back);
        unlock_front();
        let ok = !back && join_front(window_of(key)) || to_front(window_of(key));
        if std::env::var_os("CU_TRACE").is_some() { eprintln!("{} front {} \"{}\"{}", tick(), if back { "given back to" } else { "given to" }, title(window_of(key)), if ok { "" } else { ", which did not take it" }); }
        // Only the window an agent was given may get real keys and the real mouse, not the one the user has back.
        self.front = (ok && !back).then_some(key as isize);
        // An app that is only now done with what it was told in front may put itself there once more.
        if let Some(h) = from.filter(|_| ok) { self.guard.arm(app_pid(h), "", Duration::from_secs(3)); self.guard.0 .0.lock().unwrap().user = key as isize; }
        ok
    }
    fn release_front(&mut self) { self.front = None; }
    fn users(&mut self, key: u64, own: u64) -> bool {
        let (user, own) = (window_of(key), window_of(own));
        let there = unsafe { IsWindow(Some(own)).as_bool() && IsWindowVisible(own).as_bool() && GetForegroundWindow() == user };
        there && self.shared(own)
    }
    fn belongs(&mut self, key: u64, app: &AppInfo) -> bool { app_pid(window_of(key)) == app.pid }
    fn close(&mut self, w: &Window<El>) -> bool { post(window_of(w.key), WM_CLOSE, 0, 0).is_ok() }
    fn place(&mut self, w: &Window<El>, at: Option<Point>, size: Option<Point>) -> bool {
        let (p, s) = (at.unwrap_or_default(), size.unwrap_or_default());
        let flags = SWP_NOZORDER | SWP_NOACTIVATE | if at.is_none() { SWP_NOMOVE } else { SET_WINDOW_POS_FLAGS(0) } | if size.is_none() { SWP_NOSIZE } else { SET_WINDOW_POS_FLAGS(0) };
        unsafe { SetWindowPos(window_of(w.key), None, p.x as i32, p.y as i32, s.x as i32, s.y as i32, flags).is_ok() }
    }

    fn capture(&mut self, w: Option<&Window<El>>) -> Res<Picture> {
        let Some(w) = w else {
            let r = unsafe { Rect { x: GetSystemMetrics(SM_XVIRTUALSCREEN) as f64, y: GetSystemMetrics(SM_YVIRTUALSCREEN) as f64, w: GetSystemMetrics(SM_CXVIRTUALSCREEN) as f64, h: GetSystemMetrics(SM_CYVIRTUALSCREEN) as f64 } };
            return photo(None, r);
        };
        let h = window_of(w.key);
        if unsafe { IsIconic(h).as_bool() } { self.begin_input(w)?; }
        // One that hangs would hold us up for as long.
        if send(h, WM_NULL, 0, 0).is_none() { return Err("the app does not answer".into()); }
        let mut p = window_photo(h)?;
        // With the app's open menus on it, as a person would see it.
        let pid = app_pid(h);
        for t in tops().iter().rev().filter(|t| t.popup && t.pid == pid && t.h != h) { if let Ok(m) = window_photo(t.h) { p.paste(&m); } }
        Ok(p)
    }

    fn origin(&mut self, key: u64) -> Option<Point> { let h = window_of(key); unsafe { IsWindow(Some(h)).as_bool() }.then(|| { let r = frame(h); Point { x: r.x, y: r.y } }) }

    fn read_picture(&mut self, p: &Picture) -> Res<Vec<(String, Rect)>> { e(recognize(p), "reading text from the picture failed (is a language with text recognition installed?)") }

    /// Until it has rested for a moment. Longer than `ms` only while it is hard at work, or does not look at what it is sent.
    fn quiet(&mut self, app: &AppInfo, ms: u64) {
        let start = Instant::now();
        let patience = Duration::from_millis(ms + if self.work.borrow().never_rests(app.pid) { 0 } else { 3000 });
        let window = tops().into_iter().find(|t| t.pid == app.pid).map(|t| t.h);
        let (mut calm, mut hard) = (0, 0);
        self.work.borrow_mut().look(app.pid);
        loop {
            std::thread::sleep(Duration::from_millis(5));
            let most = self.work.borrow_mut().look(app.pid).into_iter().fold(0.0, f64::max);
            if most < 0.03 { calm += 1 } else { calm = 0 }
            hard = if most > 0.5 { 4 } else { (hard - 1).max(0) };
            let now = start.elapsed();
            if calm < 3 && now < Duration::from_millis(ms) { continue; }
            if hard == 0 && window.is_none_or(answers) || crate::engine::STOP.load(std::sync::atomic::Ordering::Relaxed) { return; }
            if now >= patience { self.work.borrow_mut().tireless.insert(app.pid, Instant::now()); return; }
        }
    }

    fn busy(&mut self, app: &AppInfo) -> bool {
        tops().into_iter().find(|t| t.pid == app.pid).is_some_and(|t| self.held_up(t.h))
    }

    fn enter(&mut self, app: &AppInfo, ms: u64) -> bool {
        let Some(turn) = Turn::take(&app.pid.to_string(), ms) else { return false };
        self.turn = Some(turn);
        self.guard.arm(app.pid, "", Duration::from_secs(30));
        true
    }
    /// A busy app can open the window that was asked for, and put it in front, well after the act is over.
    fn leave(&mut self) { self.turn = None; self.guard.arm(0, "", Duration::from_secs(6)); }
}

// ---- keys

/// Run `f` while the app believes these keys are held down. Only the app: the real keyboard is not touched.
fn with_keys(h: HWND, m: Mods, f: impl FnOnce() -> Res<()>) -> Res<()> {
    if m == Mods::default() { return f(); }
    unsafe {
        let (me, (there, pid)) = (GetCurrentThreadId(), thread(h));
        if !AttachThreadInput(me, there, true).as_bool() { return Err("this app does not accept keys with Ctrl, Alt or Shift in the background: use foreground".into()); }
        let mut was = [0u8; 256];
        let _ = GetKeyboardState(&mut was);
        let mut now = was;
        for (on, keys) in [(m.ctrl, [VK_CONTROL, VK_LCONTROL]), (m.shift, [VK_SHIFT, VK_LSHIFT]), (m.alt, [VK_MENU, VK_LMENU])] { for k in keys { now[k.0 as usize] = if on { 0x80 } else { 0 }; } }
        let _ = SetKeyboardState(&now);
        let r = f();
        // The app looks at the held keys when it gets to the message, so wait until it has.
        std::thread::sleep(Duration::from_millis(5));
        send(h, WM_NULL, 0, 0);
        settle(pid, 250);
        let _ = SetKeyboardState(&was);
        let _ = AttachThreadInput(me, there, false);
        r
    }
}

fn strike(vk: u16, extended: bool, down: bool) {
    let flags = if down { KEYBD_EVENT_FLAGS(0) } else { KEYEVENTF_KEYUP } | if extended { KEYEVENTF_EXTENDEDKEY } else { KEYBD_EVENT_FLAGS(0) };
    let scan = unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) } as u16;
    unsafe { SendInput(&[INPUT { r#type: INPUT_KEYBOARD, Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: VIRTUAL_KEY(vk), wScan: scan, dwFlags: flags, time: 0, dwExtraInfo: 0 } } }], std::mem::size_of::<INPUT>() as i32); }
}
fn with_real_keys(m: Mods, f: impl FnOnce() -> Res<()>) -> Res<()> {
    let held: Vec<u16> = [(m.ctrl, VK_CONTROL), (m.alt, VK_MENU), (m.shift, VK_SHIFT), (m.meta, VK_LWIN)].iter().filter(|k| k.0).map(|k| k.1 .0).collect();
    for k in &held { strike(*k, false, true); }
    let r = f();
    for k in held.iter().rev() { strike(*k, false, false); }
    r
}

/// The key for a name or character: its number, whether it needs Shift, and whether it is one of the "extended" keys.
fn virtual_key(k: &str) -> Option<(u16, bool, bool)> {
    let mut chars = k.chars();
    if let (Some(c), None) = (chars.next(), chars.next()) {
        let v = unsafe { VkKeyScanW(*c.encode_utf16(&mut [0; 2]).first()?) };
        return (v != -1).then_some(((v & 0xff) as u16, v >> 8 & 1 == 1, false));
    }
    if let Some(n) = k.strip_prefix('f').and_then(|n| n.parse::<u16>().ok()).filter(|n| (1..=24).contains(n)) { return Some((0x6f + n, false, false)); }
    let (v, extended) = match k {
        "return" | "enter" => (VK_RETURN, false), "tab" => (VK_TAB, false), "space" => (VK_SPACE, false), "escape" | "esc" => (VK_ESCAPE, false), "delete" | "backspace" => (VK_BACK, false), "forwarddelete" | "del" => (VK_DELETE, true),
        "home" => (VK_HOME, true), "end" => (VK_END, true), "left" => (VK_LEFT, true), "right" => (VK_RIGHT, true), "up" => (VK_UP, true), "down" => (VK_DOWN, true), "pageup" => (VK_PRIOR, true), "pagedown" => (VK_NEXT, true),
        "insert" => (VK_INSERT, true), "menu" => (VK_APPS, true), _ => return None,
    };
    Some((v.0, false, extended))
}

// ---- pictures

fn window_photo(h: HWND) -> Res<Picture> {
    let mut r = RECT::default();
    e(unsafe { GetWindowRect(h, &mut r) }, "that window is gone")?;
    let p = photo(Some(h), rect(r))?;
    // Cut off the invisible border.
    let f = frame(h);
    let (dx, dy) = ((f.x - p.origin.x).max(0.0) as usize, (f.y - p.origin.y).max(0.0) as usize);
    let (w, hh) = ((f.w as usize).min(p.w.saturating_sub(dx)), (f.h as usize).min(p.h.saturating_sub(dy)));
    if (w, hh) == (p.w, p.h) || w == 0 || hh == 0 { return Ok(p); }
    let mut out = Picture { w, h: hh, rgb: vec![0; w * hh * 3], origin: Point { x: p.origin.x + dx as f64, y: p.origin.y + dy as f64 } };
    out.paste(&p);
    Ok(out)
}

/// A window drawn by its app into our memory (so covered ones work too), or a part of the screen.
fn photo(h: Option<HWND>, r: Rect) -> Res<Picture> {
    unsafe {
        let (w, hh) = (r.w as i32, r.h as i32);
        if w <= 0 || hh <= 0 { return Err("nothing to take a picture of".into()); }
        let screen = GetDC(None);
        let dc = CreateCompatibleDC(Some(screen));
        let info = BITMAPINFO { bmiHeader: BITMAPINFOHEADER { biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32, biWidth: w, biHeight: -hh, biPlanes: 1, biBitCount: 32, ..Default::default() }, ..Default::default() };
        let mut bits = std::ptr::null_mut();
        let made = CreateDIBSection(Some(dc), &info, DIB_RGB_COLORS, &mut bits, None, 0);
        let out = match made {
            Ok(b) => {
                let old = SelectObject(dc, b.into());
                let ok = match h {
                    Some(h) => PrintWindow(h, dc, PRINT_WINDOW_FLAGS(2)).as_bool() || PrintWindow(h, dc, PRINT_WINDOW_FLAGS(0)).as_bool(),
                    None => BitBlt(dc, 0, 0, w, hh, Some(screen), r.x as i32, r.y as i32, SRCCOPY).is_ok(),
                };
                let _ = GdiFlush();
                let rgb = std::slice::from_raw_parts(bits as *const u8, (w * hh * 4) as usize).chunks_exact(4).flat_map(|p| [p[2], p[1], p[0]]).collect();
                SelectObject(dc, old);
                let _ = DeleteObject(b.into());
                if ok { Ok(Picture { w: w as usize, h: hh as usize, rgb, origin: Point { x: r.x, y: r.y } }) } else { Err("this window cannot be photographed".into()) }
            }
            Err(x) => Err(x.message()),
        };
        let _ = DeleteDC(dc);
        ReleaseDC(None, screen);
        out
    }
}

/// Text recognition that comes with Windows.
fn recognize(p: &Picture) -> windows::core::Result<Vec<(String, Rect)>> {
    use windows::Graphics::Imaging::{BitmapPixelFormat, SoftwareBitmap};
    use windows::Media::Ocr::OcrEngine;
    use windows::Storage::Streams::DataWriter;
    let engine = OcrEngine::TryCreateFromUserProfileLanguages()?;
    let bgra: Vec<u8> = p.rgb.chunks_exact(3).flat_map(|c| [c[2], c[1], c[0], 255]).collect();
    let writer = DataWriter::new()?;
    writer.WriteBytes(&bgra)?;
    let picture = SoftwareBitmap::CreateCopyFromBuffer(&writer.DetachBuffer()?, BitmapPixelFormat::Bgra8, p.w as i32, p.h as i32)?;
    let mut out = vec![];
    for line in engine.RecognizeAsync(&picture)?.join()?.Lines()? {
        let mut r: Option<Rect> = None;
        for word in line.Words()? {
            let b = word.BoundingRect()?;
            let b = Rect { x: b.X as f64, y: b.Y as f64, w: b.Width as f64, h: b.Height as f64 };
            r = Some(match r { None => b, Some(a) => { let (x, y) = (a.x.min(b.x), a.y.min(b.y)); Rect { x, y, w: (a.x + a.w).max(b.x + b.w) - x, h: (a.y + a.h).max(b.y + b.h) - y } } });
        }
        if let Some(r) = r { out.push((line.Text()?.to_string(), r)); }
    }
    Ok(out)
}

fn mark(el: &El) -> Option<bool> { unsafe {
    if let Some(s) = el.pattern::<IUIAutomationTogglePattern>(UIA_TogglePatternId).and_then(|p| p.CurrentToggleState().ok()) { return Some(s == ToggleState_On); }
    el.pattern::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId).and_then(|p| p.CurrentIsSelected().ok()).map(|b| b.as_bool())
} }
/// What an act says that cannot be done while the user is in another window of the same app. See `shared`.
const SHARED: &str = "the user is working in another window of this same app, and all its windows share one keyboard, so this was not done: {set} or {type} into a field of one line works, or use foreground:true, or open the page in a browser profile of its own";
fn several_lines(el: &El) -> bool { el.e.as_ref().and_then(|x| unsafe { x.CurrentAriaProperties() }.ok()).is_some_and(|p| p.to_string().contains("multiline=true")) }
enum Caret { Beside(HWND, IUIAutomationElement), Here, Nobody }
fn opens(el: &El) -> bool { el.pattern::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId).is_some_and(|p| unsafe { p.CurrentExpandCollapseState() }.is_ok_and(|s| s != ExpandCollapseState_LeafNode)) }
fn on_page(el: &El) -> bool { matches!(&*el.framework(), "Chrome" | "Gecko") }
fn x_kind(el: &El) -> UIA_CONTROLTYPE_ID { el.e.as_ref().and_then(|x| unsafe { x.CurrentControlType() }.ok()).unwrap_or_default() }

/// What a click on it does, as the element says itself.
/// All that is written on a page, or the first of it.
fn page_says(page: &IUIAutomationElement) -> Option<String> { El::of(page.clone()).pattern::<IUIAutomationTextPattern>(UIA_TextPatternId).and_then(|p| whole(&p, 20000)) }
fn act_on(el: &El) -> bool { el.pattern::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId).is_some_and(|p| unsafe { p.DoDefaultAction().is_ok() }) }

fn start(file: &str, args: &str) -> bool {
    unsafe {
        let (file, args) = (wide(file), wide(args));
        let mut i = SHELLEXECUTEINFOW { cbSize: std::mem::size_of::<SHELLEXECUTEINFOW>() as u32, fMask: SEE_MASK_FLAG_NO_UI | SEE_MASK_NOASYNC, lpFile: PCWSTR(file.as_ptr()), lpParameters: PCWSTR(args.as_ptr()), nShow: SW_SHOWNOACTIVATE.0, ..Default::default() };
        ShellExecuteExW(&mut i).is_ok()
    }
}

/// What a program was started with.
fn words_of(pid: u32) -> Vec<String> {
    #[link(name = "ntdll")]
    extern "system" { fn NtQueryInformationProcess(process: HANDLE, what: i32, out: *mut u64, size: u32, used: *mut u32) -> i32; }
    const COMMAND_LINE: i32 = 60;
    let Some(p) = Process::open(pid) else { return vec![] };
    // Its length in bytes, where it is, and then the line itself, all in here.
    let (mut b, mut used) = (vec![0u64; 8192], 0u32);
    if unsafe { NtQueryInformationProcess(p.0, COMMAND_LINE, b.as_mut_ptr(), (b.len() * 8) as u32, &mut used) } < 0 { return vec![]; }
    let (units, head) = ((b[0] & 0xffff) as usize / 2, 2 * std::mem::size_of::<usize>());
    if units == 0 || head + units * 2 > b.len() * 8 { return vec![]; }
    let line: Vec<u16> = unsafe { std::slice::from_raw_parts((b.as_ptr() as *const u8).add(head) as *const u16, units) }.iter().copied().chain([0]).collect();
    let mut n = 0;
    let all = unsafe { CommandLineToArgvW(PCWSTR(line.as_ptr()), &mut n) };
    if all.is_null() { return vec![]; }
    let out = (0..n as usize).map(|i| unsafe { (*all.add(i)).to_string() }.unwrap_or_default()).collect();
    unsafe { let _ = LocalFree(Some(HLOCAL(all as *mut _))); }
    out
}

/// Every app in the Start menu: its name, and what starts it.
fn start_menu() -> Vec<(String, String)> {
    unsafe {
        let name = wide("shell:AppsFolder");
        let Ok(folder) = SHCreateItemFromParsingName::<_, _, IShellItem>(PCWSTR(name.as_ptr()), None) else { return vec![] };
        let Ok(items) = folder.BindToHandler::<_, IEnumShellItems>(None, &BHID_EnumItems) else { return vec![] };
        let text = |i: &IShellItem, k| i.GetDisplayName(k).map(|p| { let s = p.to_string().unwrap_or_default(); CoTaskMemFree(Some(p.0 as *const _)); s }).unwrap_or_default();
        let mut out = vec![];
        loop {
            let mut one = [None];
            if items.Next(&mut one, None).is_err() { break; }
            let Some(i) = one[0].take() else { break };
            out.push((text(&i, SIGDN_NORMALDISPLAY), text(&i, SIGDN_PARENTRELATIVEPARSING)));
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_replaced_store_window_keeps_its_host_identity() {
        let app = AppInfo { name: "Settings".into(), id: "ApplicationFrameHost".into(), pid: 41, front: false };
        let startup = Top { h: HWND::default(), pid: 41, host: 41, title: "Settings".into(), popup: false };
        let replacement = Top { h: HWND::default(), pid: 99, host: 41, title: "Settings".into(), popup: false };
        let unrelated = Top { h: HWND::default(), pid: 98, host: 41, title: "Calculator".into(), popup: false };
        assert!(belongs_to(&startup, &app));
        assert!(belongs_to(&replacement, &app));
        assert!(!belongs_to(&unrelated, &app));
    }
}
