//! The steps an agent can send, checked once at the boundary: a bad step is reported before any step has run.
use crate::platform::{Mods, Point, Res};
use serde_json::Value;

#[derive(Clone, Debug)]
pub enum Ref { Name(String), At(Point) }

#[derive(Clone, Debug)]
pub enum Step {
    Click { on: Ref, right: bool, count: u32, times: u32, mods: Mods }, Hover(Ref), Drag { from: Ref, to: Ref, mods: Mods },
    Set(Ref, Value), Type(String, Option<Ref>), Key(Vec<(String, Mods)>, u32), Replace { on: Ref, find: String, with: String, all: bool },
    Select(Ref, Option<String>),
    Menu(String), Scroll(Option<Ref>, i32, i32), ScrollEnd(Option<Ref>, f64), ScrollTo(Ref),
    WaitFor(String, bool, f64), Expect(Ref, Option<Value>, bool, f64), Wait(f64),
    Window(String), App(String), Move(Point), Size(Point), Focus, Quit,
}

pub const HELP: &str = "steps: click, right_click, double_click, hover, drag+to, set+value, type, key, replace+find+with(+all), select(+find), menu, scroll+dy, scroll_to, wait_for, wait_gone, wait, expect(+value), expect_gone, window, app, move, size, focus, quit";

fn text(v: &Value) -> Option<String> {
    match v { Value::String(s) => Some(s.clone()), Value::Number(n) => Some(n.to_string()), _ => None }
}
/// No screen, count or time needs more, and larger or endless numbers do harm further on.
fn sane(n: f64) -> f64 { if n.is_nan() { 0.0 } else { n.clamp(-1e6, 1e6) } }
fn pair(v: &Value) -> Option<Point> {
    let a = v.as_array()?;
    if a.len() == 2 { Some(Point { x: sane(a[0].as_f64()?), y: sane(a[1].as_f64()?) }) } else { None }
}
fn reference(v: &Value) -> Option<Ref> {
    match v { Value::String(s) if !s.is_empty() => Some(Ref::Name(s.clone())), v => pair(v).map(Ref::At) }
}

/// "ctrl+shift+t" -> ("t", mods). cmd means ctrl here, so prompts written for a Mac keep working.
pub fn combo(s: &str) -> (String, Mods) {
    let mut m = Mods::default();
    if s.chars().count() == 1 { return (s.into(), m); }
    let mut key = String::new();
    for part in s.split('+') {
        match part.trim().to_lowercase().as_str() {
            "ctrl" | "control" | "cmd" | "command" => m.ctrl = true,
            "shift" => m.shift = true,
            "alt" | "opt" | "option" => m.alt = true,
            "win" | "super" | "meta" => m.meta = true,
            k => key = k.into(),
        }
    }
    (key, m)
}

pub fn known_key(k: &str) -> bool {
    k.chars().count() == 1 || matches!(k, "return" | "enter" | "tab" | "space" | "escape" | "esc" | "delete" | "backspace" | "forwarddelete" | "del"
        | "home" | "end" | "pageup" | "pagedown" | "left" | "right" | "up" | "down" | "insert" | "menu")
        || k.strip_prefix('f').and_then(|n| n.parse::<u8>().ok()).is_some_and(|n| (1..=12).contains(&n))
}

impl Step {
    /// Line ends are shown as ⏎, and models copy what they are shown.
    pub fn parse(said: &Value) -> Res<Step> {
        let mut owned = said.clone();
        for k in ["find", "with", "type", "value", "replace", "select", "text"] {
            if let Some(Value::String(t)) = owned.get_mut(k) { if t.contains('⏎') { *t = t.replace('⏎', "\n"); } }
        }
        let s = &owned;
        let bad = |m: &str| format!("bad step {s}: {m}");
        let o = s.as_object().ok_or_else(|| bad(HELP))?;
        let get = |k: &str| o.get(k);
        let on = |k: &str| get(k).and_then(reference).ok_or_else(|| bad(&format!("\"{k}\" takes an id, a label or [x,y]")));
        let num = |k: &str| get(k).and_then(|v| v.as_f64().or_else(|| v.as_str()?.parse().ok())).map(sane);
        let word = |k: &str| get(k).and_then(text);
        let mods = combo(&(word("mods").unwrap_or_default() + "+")).1;
        let times = num("times").unwrap_or(1.0).clamp(1.0, 100.0) as u32;
        // Agents send both seconds and milliseconds.
        let wait = |default: f64| num("timeout").map(|t| if t > 60.0 { t / 1000.0 } else { t }).unwrap_or(default).clamp(0.0, 25.0);
        Ok(if o.contains_key("click") {
            Step::Click { on: on("click")?, right: word("button").as_deref() == Some("right"), count: num("count").unwrap_or(1.0).clamp(1.0, 3.0) as u32, times, mods }
        } else if o.contains_key("right_click") { Step::Click { on: on("right_click")?, right: true, count: 1, times: 1, mods } }
        else if o.contains_key("double_click") { Step::Click { on: on("double_click")?, right: false, count: 2, times: 1, mods } }
        else if o.contains_key("hover") { Step::Hover(on("hover")?) }
        else if o.contains_key("drag") { Step::Drag { from: on("drag")?, to: on("to")?, mods } }
        else if o.contains_key("set") { Step::Set(on("set")?, get("value").filter(|v| !v.is_null()).cloned().ok_or_else(|| bad("set needs \"value\""))?) }
        else if let Some(t) = word("type") { Step::Type(t.replace("\r\n", "\n").replace('\r', "\n"), get("into").and_then(reference)) }
        else if let Some(k) = word("key") {
            let keys: Vec<_> = if k.chars().count() == 1 { vec![combo(&k)] } else { k.split_whitespace().map(combo).collect() };
            if let Some((k, _)) = keys.iter().find(|(k, _)| !known_key(k)) { return Err(bad(&format!("unknown key \"{k}\""))); }
            Step::Key(keys, times)
        } else if o.contains_key("replace") {
            Step::Replace { on: on("replace")?, find: word("find").or_else(|| word("replace")).filter(|f| !f.is_empty() && s.get("with").is_some()).ok_or_else(|| bad("replace needs \"find\" and \"with\""))?, with: word("with").unwrap_or_default(), all: get("all").is_some_and(|v| v.as_bool().unwrap_or(v == "true")) }
        } else if o.contains_key("select") {
            // {select:"Size", value:"Large"} can only mean the option of a drop-down.
            match get("value").or_else(|| get("option")).filter(|v| !v.is_null()) { Some(v) => Step::Set(on("select")?, v.clone()), None => Step::Select(on("select")?, word("find").or_else(|| word("text"))) }
        } else if let Some(m) = word("menu") { Step::Menu(m) }
        else if o.contains_key("scroll_to") { Step::ScrollTo(on("scroll_to")?) }
        else if ["scroll", "dy", "dx"].iter().any(|k| o.contains_key(*k)) {
            let at = get("scroll").and_then(reference);
            match word("to").as_deref() {
                Some("top") => Step::ScrollEnd(at, 0.0), Some("bottom") => Step::ScrollEnd(at, 1.0),
                Some(f) => Step::ScrollEnd(at, f.parse::<f64>().map_err(|_| bad("to is \"top\", \"bottom\" or 0..1"))?.clamp(0.0, 1.0)),
                None => { let lines = |k, or: f64| num(k).unwrap_or(or).clamp(-1000.0, 1000.0) as i32; Step::Scroll(at, lines("dx", 0.0), lines("dy", if o.contains_key("dx") { 0.0 } else { -5.0 })) }
            }
        } else if let Some(t) = word("wait_for") { Step::WaitFor(t, false, wait(5.0)) }
        else if let Some(t) = word("wait_gone") { Step::WaitFor(t, true, wait(5.0)) }
        else if o.contains_key("expect") { Step::Expect(on("expect")?, get("value").cloned(), false, wait(2.0)) }
        else if o.contains_key("expect_gone") { Step::Expect(on("expect_gone")?, None, true, wait(2.0)) }
        else if let Some(ms) = num("wait") { Step::Wait(ms.clamp(0.0, 10000.0) / 1000.0) }
        else if let Some(w) = word("window") { Step::Window(w) }
        else if let Some(a) = word("app") { Step::App(a) }
        else if let Some(p) = get("move").and_then(pair) { Step::Move(p) }
        else if let Some(p) = get("size").and_then(pair) { Step::Size(p) }
        else if o.contains_key("focus") { Step::Focus }
        else if o.contains_key("quit") { Step::Quit }
        else { return Err(bad(HELP)); })
    }

    /// Accepts a list, a single step, or either as a JSON string (some clients stringify nested arguments).
    pub fn parse_all(v: &Value) -> Res<Vec<Step>> {
        let owned;
        let v = match v { Value::String(s) => { owned = serde_json::from_str::<Value>(s).unwrap_or(Value::Null); &owned } v => v };
        match v {
            Value::Array(a) if !a.is_empty() => a.iter().map(Step::parse).collect(),
            Value::Object(_) => Ok(vec![Step::parse(v)?]),
            _ => Err("steps must be a list like [{\"click\":\"e3\"}]".into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn reads_steps_in_the_shapes_agents_send() {
        assert!(matches!(Step::parse(&json!({"click": [3, 4]})), Ok(Step::Click { on: Ref::At(Point { x: 3.0, y: 4.0 }), .. })));
        assert!(matches!(Step::parse(&json!({"wait_for": "x", "timeout": 3000})), Ok(Step::WaitFor(_, false, t)) if t == 3.0));
        assert!(matches!(Step::parse(&json!({"type": 42})), Ok(Step::Type(t, None)) if t == "42"));
        assert_eq!(Step::parse_all(&json!("[{\"key\":\"cmd+s\"}]")).unwrap().len(), 1);
        assert_eq!(combo("ctrl+shift+t"), ("t".into(), Mods { ctrl: true, shift: true, ..Mods::default() }));
        assert_eq!(combo("+").0, "+");
        assert!(matches!(Step::parse(&json!({"replace": "Notes", "find": "a⏎", "with": ""})), Ok(Step::Replace { find, .. }) if find == "a\n"));
    }

    #[test]
    fn absurd_numbers_and_windows_line_ends_do_no_harm() {
        assert!(matches!(Step::parse(&json!({"wait_for": "x", "timeout": -3})), Ok(Step::WaitFor(_, false, t)) if t == 0.0));
        assert!(matches!(Step::parse(&json!({"wait_for": "x", "timeout": "nan"})), Ok(Step::WaitFor(_, false, t)) if t == 0.0));
        assert!(matches!(Step::parse(&json!({"scroll": [1, 2], "dy": -3e10})), Ok(Step::Scroll(_, 0, -1000))));
        assert!(matches!(Step::parse(&json!({"click": [1e300, 2]})), Ok(Step::Click { on: Ref::At(p), .. }) if p.x == 1e6));
        assert!(matches!(Step::parse(&json!({"type": "a\r\nb\rc"})), Ok(Step::Type(t, None)) if t == "a\nb\nc"));
    }

    #[test]
    fn refuses_steps_it_does_not_know() {
        for s in [json!({"clik": "x"}), json!({"set": "x"}), json!({"key": "ctrl+nope"}), json!({"click": 5}), json!("x")] { assert!(Step::parse(&s).is_err(), "{s}"); }
        assert!(Step::parse_all(&json!([])).is_err());
    }
}
