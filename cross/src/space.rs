//! A space: a private virtual screen with its own session bus. Whatever runs in it cannot be seen by, or get in the way
//! of, the user or other agents. It needs no desktop at all, so UI tests run in one on a build server too.
use std::io::Read;
use std::os::fd::AsRawFd;
use std::os::unix::process::CommandExt;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

/// Everything started here dies with us, however we end.
fn tied(c: &mut Command) -> &mut Command {
    unsafe { c.pre_exec(|| { libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM); Ok(()) }) }
}

static ENDED: AtomicBool = AtomicBool::new(false);
extern "C" fn ended(_: libc::c_int) { ENDED.store(true, Ordering::Relaxed); }

/// Every process below us. Ones whose parent has gone are given to us (see `enter`), so none is missed.
fn below(me: i32) -> Vec<i32> {
    let all: Vec<(i32, i32)> = std::fs::read_dir("/proc").into_iter().flatten().flatten().filter_map(|d| {
        let pid = d.file_name().to_str()?.parse().ok()?;
        let stat = std::fs::read_to_string(d.path().join("stat")).ok()?;
        Some((pid, stat.rsplit(')').next()?.split_whitespace().nth(1)?.parse().ok()?))
    }).collect();
    let mut out = vec![me];
    let mut i = 0;
    while i < out.len() { let parent = out[i]; out.extend(all.iter().filter(|p| p.1 == parent).map(|p| p.0)); i += 1; }
    out.split_off(1)
}

fn start(c: &mut Command, what: &str) -> Result<Child, String> { tied(c).spawn().map_err(|e| format!("--space needs {what}: {e}")) }

/// Run `cu <args>`, or `-- <command>`, inside a new space and return its exit code.
pub fn enter(args: &[String]) -> Result<i32, String> {
    // Apps opened in the space must not outlive it, also when it is stopped half way.
    unsafe {
        libc::prctl(libc::PR_SET_CHILD_SUBREAPER, 1);
        for s in [libc::SIGTERM, libc::SIGINT, libc::SIGHUP] { libc::signal(s, ended as extern "C" fn(libc::c_int) as libc::sighandler_t); }
    }
    let size = std::env::var("CU_SPACE_SIZE").unwrap_or("1440x900".into());
    // The server picks a free display number itself and writes it to this pipe.
    let mut fds = [0; 2];
    if unsafe { libc::pipe(fds.as_mut_ptr()) } != 0 { return Err("no pipe".into()); }
    let (mut read, write) = unsafe { use std::os::fd::FromRawFd; (std::fs::File::from_raw_fd(fds[0]), std::fs::File::from_raw_fd(fds[1])) };
    let mut screen = start(Command::new("Xvfb").args(["-displayfd", &write.as_raw_fd().to_string(), "-screen", "0", &format!("{size}x24"), "-nolisten", "tcp", "-noreset"]).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()), "Xvfb (package xvfb)")?;
    drop(write);
    let mut number = String::new();
    let mut b = [0u8];
    while read.read(&mut b).map_err(|e| e.to_string())? == 1 && b[0] != b'\n' { number.push(b[0] as char); }
    if number.is_empty() { let _ = screen.wait(); return Err("the virtual screen did not start".into()); }
    let display = format!(":{number}");
    // Its own runtime folder too, so nothing talks to the user's session by accident.
    let dir = std::env::temp_dir().join(format!("cu-space-{}", std::process::id()));
    std::fs::DirBuilder::new().create(&dir).map_err(|e| e.to_string())?;
    std::fs::set_permissions(&dir, std::os::unix::fs::PermissionsExt::from_mode(0o700)).map_err(|e| e.to_string())?;
    let me = std::env::current_exe().map_err(|e| e.to_string())?;
    let inside = |c: &mut Command| { c.env("CU_SPACE", "1").env("DISPLAY", &display).env_remove("WAYLAND_DISPLAY").env("XDG_RUNTIME_DIR", &dir).env("XDG_SESSION_TYPE", "x11").env("GDK_BACKEND", "x11").env("QT_QPA_PLATFORM", "xcb").env_remove("DBUS_SESSION_BUS_ADDRESS"); };
    let _manager = ["openbox", "xfwm4", "metacity", "icewm", "fluxbox"].iter().find_map(|m| { let mut c = Command::new(m); inside(&mut c); start(c.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()), m).ok() });
    let mut c = Command::new("dbus-run-session");
    // After "--" comes any command, for example an app's whole test suite.
    if args.first().is_some_and(|a| a == "--") { c.args(args); } else { c.arg("--").arg(me).args(args); }
    inside(&mut c);
    let code = start(&mut c, "dbus-run-session (package dbus)")
        .and_then(|mut c| loop {
            if let Some(s) = c.try_wait().map_err(|e| e.to_string())? { return Ok(s.code().unwrap_or(1)); }
            if ENDED.load(Ordering::Relaxed) { return Ok(130); }
            std::thread::sleep(Duration::from_millis(5));
        });
    for signal in [libc::SIGTERM, libc::SIGKILL] {
        let me = std::process::id() as i32;
        for p in below(me) { if p as u32 != screen.id() { unsafe { libc::kill(p, signal); } } }
        for _ in 0..40 { while unsafe { libc::waitpid(-1, std::ptr::null_mut(), libc::WNOHANG) } > 0 {} if below(me).iter().all(|p| *p as u32 == screen.id()) { break; } std::thread::sleep(Duration::from_millis(25)); }
    }
    let _ = screen.kill();
    let _ = screen.wait();
    let _ = std::fs::remove_dir_all(&dir);
    code
}
