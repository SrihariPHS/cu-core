//! cu: fast computer use for AI agents.
//!   cu mcp                       MCP over stdio (one process per agent)
//!   cu state|act|open|...        one call from a shell
//!   cu --space <any of these>    on a private virtual screen (Linux)
#[cfg(target_os = "linux")] mod dbus;
#[cfg(target_os = "linux")] mod guard;
#[cfg(target_os = "linux")] mod linux;
#[cfg(target_os = "linux")] mod space;
#[cfg(target_os = "linux")] mod stay;
#[cfg(target_os = "linux")] mod x11;
#[cfg(windows)] mod windows;
mod dates;
mod engine;
mod files;
mod platform;
mod screen;
mod steps;
mod tidy;

use engine::{Engine, Reply, STOP};
use serde_json::{json, Value};
use std::io::{BufRead, Write};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};

#[cfg(target_os = "linux")] fn platform() -> platform::Res<linux::Linux> { linux::Linux::new() }
#[cfg(windows)] fn platform() -> platform::Res<windows::Windows> { windows::Windows::new() }

fn stop(on: bool) {
    STOP.store(on, Ordering::Relaxed);
    #[cfg(windows)]
    windows::ring(on);
}

const GUIDE: &str = "Computer use for this computer. Works in the background: the user keeps their mouse, keyboard and screen.
1. open or state once: you get lines `id Role \"label\" = \"value\"`.
2. act with every step you can predict, in one call. It answers with what changed (~ changed, + new, - gone): that is the check, so do not re-read or take a screenshot to verify.
3. Steps can use labels of things that are not on screen yet: {click:\"Save…\"}, then {set:\"Name\",value:\"x\"} waits for the dialog. Use wait_for for slow results.
4. Other agents may be working too. You keep your own window in an app; in a shared app open your own window first.
5. Documents that are already open belong to the user. For a new one press ctrl+n; never type over one you did not open.
6. Take a screenshot only for things with no text (canvas, images, games).";

const ACT: &str = "Run steps on an app in order, in the background, then return what changed; that is your verification. Batch every step you can predict. A target is an id, a label (found when its step runs, so it may appear during the batch), or [x,y] in the last screenshot. Steps:
{click:T} (+times:n, mods:\"ctrl\") {double_click:T} {right_click:T} {hover:T} {drag:T,to:T}
{set:T,value:V} text field (replaces all), checkbox (true/false), a branch that opens and closes (true/false), drop-down (option name), slider (number)
{type:\"text\"} at the caret (+into:T) {key:\"ctrl+s\"} (+times:n) {replace:T,find,with} edit part of a text (+all:true every place) {select:T,find:\"words\"} select them, to format or copy
{menu:\"Format > Bold\"} {scroll:T,dy:-10} {scroll:T,to:\"bottom\"} {scroll_to:T}
{wait_for:\"text\"} {wait_gone:\"text\"} (+timeout seconds, default 5) {expect:\"text\"} or {expect:T,value:V} fail unless true, {expect_gone:\"text\"} {window:\"title\"} switch window {app:\"Name\"} continue in another app
{move:[x,y]} {size:[w,h]} {quit:true} {focus:true} bring to front, only if truly needed";

fn tools() -> Value {
    let s = || json!({"type": "string"});
    let b = || json!({"type": "boolean"});
    let object = |p: Value, r: Value| json!({"type": "object", "properties": p, "required": r});
    json!([
        {"name": "apps", "description": "List running apps.", "inputSchema": object(json!({}), json!([]))},
        {"name": "doctor", "description": "Check desktop connectivity and basic computer-use readiness.", "inputSchema": object(json!({}), json!([]))},
        {"name": "state", "description": "Read an app's UI, one line per element: `id Role \"label\" = \"value\"`. Ids stay the same while an element exists. Table rows are one line; e12c2 is column 2 of row e12. Only the working window and rows in view are listed. find: filter by text (also searches rows out of view and text in pictures). read: an id, returns its full text (documents, web pages, long values). all: every window.",
         "inputSchema": object(json!({"app": {"type": "string", "description": "name or pid"}, "find": s(), "read": s(), "window": {"type": "string", "description": "work in the window with this title from now on"}, "ocr": {"type": "boolean", "description": "also read text from the picture"}, "all": b()}), json!(["app"]))},
        {"name": "act", "description": ACT, "inputSchema": object(json!({"app": {"type": "string", "description": "started if not running"}, "steps": {"type": "array", "items": {"type": "object"}}, "screenshot": {"type": "boolean", "description": "also return a picture afterwards"},
            "foreground": {"type": "boolean", "description": "bring the app to the front for this act, then give the screen back. Default is background"}, "return_state": b()}), json!(["app", "steps"]))},
        {"name": "screenshot", "description": "Picture of an app's window (or the whole screen). Use [x,y] pixels of it as targets in act. Only needed for things state cannot show.", "inputSchema": object(json!({"app": s()}), json!([]))},
        {"name": "open", "description": "Start an app in the background, or open a file or url in it (quicker and surer than its Open dialog), and return its state.", "inputSchema": object(json!({"app": s(), "file": {"type": "string", "description": "path or url to open in the app"}}), json!(["app"]))},
    ])
}

fn base64(b: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(b.len() * 4 / 3 + 4);
    for c in b.chunks(3) {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        for i in 0..4 { out.push(if i <= c.len() { T[(n >> (18 - 6 * i) & 63) as usize] as char } else { '=' }); }
    }
    out
}

/// Runs calls on this thread, connecting to the desktop on first use and again if that connection is lost.
struct Worker { engine: Option<Engine<Host>> }
#[cfg(target_os = "linux")] type Host = linux::Linux;
#[cfg(windows)] type Host = windows::Windows;
impl Worker {
    fn call(&mut self, tool: &str, args: &Value) -> Result<Reply, String> {
        if self.engine.is_none() { self.engine = Some(Engine::new(platform()?)); }
        let engine = self.engine.as_mut().unwrap();
        match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| engine.call(tool, args))) {
            Ok(r) => r,
            Err(_) => { self.engine = None; Err("internal error; state was reset, call state again".into()) }
        }
    }
}

fn answer(worker: &mut Worker, m: &Value) -> Option<Value> {
    let id = m.get("id")?.clone();
    let result = match m["method"].as_str().unwrap_or("") {
        "initialize" => json!({"protocolVersion": m["params"]["protocolVersion"].as_str().unwrap_or("2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "cu-core", "version": env!("CARGO_PKG_VERSION")}, "instructions": GUIDE}),
        "tools/list" => json!({"tools": tools()}),
        "ping" => json!({}),
        "tools/call" => match worker.call(m["params"]["name"].as_str().unwrap_or(""), &m["params"]["arguments"]) {
            Ok(r) => {
                let mut content = vec![json!({"type": "text", "text": r.text})];
                if let Some(j) = r.jpeg { content.push(json!({"type": "image", "data": base64(&j), "mimeType": "image/jpeg"})); }
                json!({"content": content})
            }
            Err(e) => json!({"content": [{"type": "text", "text": e}], "isError": true}),
        },
        other => return Some(json!({"jsonrpc": "2.0", "id": id, "error": {"code": -32601, "message": format!("unknown method {other}")}})),
    };
    Some(json!({"jsonrpc": "2.0", "id": id, "result": result}))
}

/// Reading never waits for a call to finish, so "cancelled" and a closed connection stop work at once.
fn mcp() {
    let (send, receive) = mpsc::channel::<Value>();
    let running = Arc::new(Mutex::new((Value::Null, Vec::<Value>::new()))); // the call in progress, and ones cancelled before they began
    let seen = running.clone();
    let gone = Arc::new(AtomicBool::new(false)); // the client: calls it left behind are not begun
    let left = gone.clone();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines() {
            let Ok(line) = line else { break };
            if line.trim().is_empty() { continue; }
            match serde_json::from_str::<Value>(&line) {
                Ok(m) if m["method"] == "notifications/cancelled" => {
                    let mut r = seen.lock().unwrap();
                    let id = m["params"]["requestId"].clone();
                    if r.0 == id { stop(true) } else { r.1.push(id) }
                }
                Ok(m) => { let _ = send.send(m); }
                Err(_) => write_line(&json!({"jsonrpc": "2.0", "id": null, "error": {"code": -32700, "message": "parse error"}})),
            }
        }
        let _r = seen.lock().unwrap();
        left.store(true, Ordering::Relaxed);
        stop(true);
    });
    let mut worker = Worker { engine: None };
    while let Ok(m) = receive.recv() {
        {
            let mut r = running.lock().unwrap();
            if let Some(i) = r.1.iter().position(|c| *c == m["id"] && !c.is_null()) { r.1.remove(i); continue; }
            if gone.load(Ordering::Relaxed) && m["method"] == "tools/call" { continue; }
            r.0 = m["id"].clone();
            stop(false);
        }
        if let Some(a) = answer(&mut worker, &m) { write_line(&a); }
        running.lock().unwrap().0 = Value::Null;
    }
}
fn write_line(v: &Value) { let mut o = std::io::stdout().lock(); let _ = writeln!(o, "{v}"); let _ = o.flush(); }

const USAGE: &str = "cu mcp                          serve an AI agent over MCP (stdio)
cu apps                         list running apps
cu doctor                       check desktop connectivity and readiness
cu state <app> [find]           read an app's UI
cu read <app> <id>              full text of an element
cu act <app> '<steps json>'     e.g. '[{\"click\":\"Save\"},{\"wait_for\":\"Saved\"}]'
cu open <app> [file or url]
cu screenshot [app] [out.jpg]
cu test <flow.json>             run UI tests; exit code 1 if any fails
cu --space <any of these>       the same on a private virtual screen (Linux)
cu --space -- <command>         run any program on a private virtual screen";

fn main() {
    #[cfg(windows)] windows::prepare();
    let mut args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().is_some_and(|a| a == "--space") {
        args.remove(0);
        #[cfg(target_os = "linux")] match space::enter(&args) { Ok(code) => std::process::exit(code), Err(e) => { eprintln!("{e}"); std::process::exit(1) } }
        #[cfg(not(target_os = "linux"))] { eprintln!("--space needs Linux"); std::process::exit(2) }
    }
    #[cfg(target_os = "linux")] if let [a, pid] = &args[..] { if let ("--tidy-after", Ok(pid)) = (a.as_str(), pid.parse()) { return x11::tidy_after(pid); } }
    let get = |i: usize| args.get(i).cloned().unwrap_or_default();
    let (tool, call) = match get(0).as_str() {
        "mcp" => return mcp(),
        "apps" => ("apps", json!({})),
        "doctor" => ("doctor", json!({})),
        "state" => ("state", json!({"app": get(1), "find": get(2)})),
        "read" => ("state", json!({"app": get(1), "read": get(2)})),
        "act" => ("act", json!({"app": get(1), "steps": get(2)})),
        "open" => ("open", json!({"app": get(1), "file": full_path(&get(2))})),
        "quit" => ("quit", json!({"app": get(1)})),
        "screenshot" => ("screenshot", json!({"app": get(1)})),
        "test" => ("test", json!({"file": get(1)})),
        _ => { println!("{USAGE}"); std::process::exit(if args.is_empty() { 0 } else { 2 }) }
    };
    let result = Worker { engine: None }.call(tool, &call);
    match result {
        Ok(r) => {
            if let Some(j) = r.jpeg {
                let out = if get(2).is_empty() { std::env::temp_dir().join(format!("cu-{}.jpg", std::process::id())).to_string_lossy().into_owned() } else { get(2) };
                if let Err(e) = std::fs::write(&out, j) { eprintln!("cannot write {out}: {e}"); std::process::exit(1); }
                println!("{out}  {}", r.text);
            } else { println!("{}", r.text); }
        }
        Err(e) => { println!("{e}"); std::process::exit(1) }
    }
}

fn full_path(p: &str) -> String { if p.is_empty() || p.contains("://") { return p.into(); } std::fs::canonicalize(p).map(|p| p.to_string_lossy().trim_start_matches(r"\\?\").to_string()).unwrap_or_else(|_| p.into()) }

#[cfg(test)]
mod protocol_tests {
    use super::*;

    #[test]
    fn base64_keeps_correct_padding() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64(b"foobar"), "Zm9vYmFy");
    }

    #[test]
    fn tools_expose_readiness_check() {
        assert!(tools().as_array().unwrap().iter().any(|tool| tool["name"] == "doctor"));
    }
}
