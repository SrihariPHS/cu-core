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

/// What can go with each action; None for a word that is no action.
fn extras(action: &str) -> Option<&'static [&'static str]> {
    Some(match action {
        "click" => &["times", "mods", "count", "button"], "right_click" | "double_click" => &["mods"], "drag" => &["to", "mods"],
        "set" | "expect" => &["value"], "type" => &["into", "in"], "key" => &["times"], "replace" => &["find", "with", "all"],
        "select" => &["find", "text", "value", "option"], "scroll" => &["dx", "dy", "to"],
        "hover" | "menu" | "scroll_to" | "wait_for" | "wait_gone" | "wait" | "expect_gone" | "window" | "app" | "move" | "size" | "focus" | "quit" => &[],
        _ => return None,
    })
}
/// These change nothing where they do not belong.
const REMARKS: &[&str] = &["timeout", "comment", "note", "description", "reason", "why"];

impl Step {
    /// Line ends are shown as ⏎, and models copy what they are shown.
    pub fn parse(said: &Value) -> Res<Step> {
        let bad = |m: &str| format!("bad step {said}: {m}");
        let mut owned = said.as_object().ok_or_else(|| bad(HELP))?.clone();
        owned.retain(|_, v| !v.is_null()); // some clients send every field they know, empty
        for k in ["find", "with", "type", "value", "replace", "select", "text"] {
            if let Some(Value::String(t)) = owned.get_mut(k) { if t.contains('⏎') { *t = t.replace('⏎', "\n"); } }
        }
        if let Some(c) = owned.remove("click_count") { owned.insert("count".into(), c); }
        let o = &owned;
        let get = |k: &str| o.get(k);
        let on = |k: &str| get(k).and_then(reference).ok_or_else(|| bad(&format!("\"{k}\" takes an id, a label or [x,y]")));
        let num = |k: &str| match get(k) {
            None => Ok(None),
            Some(v) => v.as_f64().or_else(|| v.as_str()?.trim().parse().ok()).filter(|n: &f64| n.is_finite()).map(|n| Some(sane(n))).ok_or_else(|| bad(&format!("\"{k}\" takes a number"))),
        };
        // Control characters are keys, not text: 3 is Enter to some apps.
        let plain = |t: &str| if t.chars().any(|c| c.is_ascii_control() && !"\n\r\t".contains(c)) { Err(bad("the text has a control character in it: press keys with {\"key\":…}")) } else { Ok(()) };
        let word = |k: &str| -> Result<Option<String>, String> { match get(k) { None => Ok(None), Some(v) => { let t = text(v).ok_or_else(|| bad(&format!("\"{k}\" takes text")))?; plain(&t)?; Ok(Some(t)) } } };
        let name = |k: &str| word(k)?.filter(|t| !t.is_empty()).ok_or_else(|| bad(&format!("\"{k}\" takes text")));
        let value = |k: &str| get(k).filter(|v| v.is_string() || v.is_number() || v.is_boolean()).cloned().ok_or_else(|| bad(&format!("this step needs \"{k}\": text, a number, or true/false")));
        let yes = |v: Option<&Value>| v.is_some_and(|v| v.as_bool().unwrap_or(v == "true" || v == 1));
        let two = |k: &str| get(k).and_then(pair).ok_or_else(|| bad(&format!("\"{k}\" takes two numbers, like [100,80]")));

        let mut actions: Vec<&str> = o.keys().map(String::as_str).filter(|k| extras(k).is_some()).collect();
        if actions.is_empty() && (o.contains_key("dy") || o.contains_key("dx")) { actions.push("scroll"); }
        let action = *actions.first().ok_or_else(|| bad(HELP))?;
        if actions.len() > 1 { return Err(bad(&format!("one action per step: send {} as separate steps, in the order you want", actions.iter().map(|a| format!("{{\"{a}\":…}}")).collect::<Vec<_>>().join(", ")))); }
        let fits = extras(action).unwrap_or(&[]);
        // A word that is passed over in silence ("target" for "into") ends with text in the wrong field.
        if let Some(odd) = o.keys().find(|k| *k != action && !fits.contains(&k.as_str()) && !REMARKS.contains(&k.as_str())) {
            return Err(bad(&format!("\"{odd}\" does not go with \"{action}\", which {}", if fits.is_empty() { "stands alone".into() } else { format!("takes {}", fits.iter().map(|f| format!("\"{f}\"")).collect::<Vec<_>>().join(", ")) })));
        }

        let mut mods = Mods::default();
        let held: Vec<String> = match get("mods") { None => vec![], Some(Value::String(s)) => s.split(['+', ',', ' ']).filter(|p| !p.is_empty()).map(String::from).collect(), Some(Value::Array(a)) => a.iter().map(|v| v.as_str().unwrap_or("?").to_string()).collect(), _ => vec!["?".into()] };
        for h in &held {
            let (key, m) = combo(&format!("{h}+"));
            if !key.is_empty() || m == Mods::default() { return Err(bad("\"mods\" takes \"ctrl\", \"shift\", \"alt\" or \"win\"")); }
            mods = Mods { ctrl: mods.ctrl | m.ctrl, shift: mods.shift | m.shift, alt: mods.alt | m.alt, meta: mods.meta | m.meta };
        }
        let times = num("times")?.unwrap_or(1.0).clamp(1.0, 100.0) as u32;
        // Agents send both seconds and milliseconds.
        let limit = num("timeout")?.map(|t| if t > 60.0 { t / 1000.0 } else { t });
        let wait = |default: f64| limit.unwrap_or(default).clamp(0.0, 25.0);
        Ok(match action {
            "click" => {
                let button = word("button")?.unwrap_or("left".into());
                if button != "left" && button != "right" { return Err(bad("\"button\" is \"left\" or \"right\"")); }
                Step::Click { on: on(action)?, right: button == "right", count: num("count")?.unwrap_or(1.0).clamp(1.0, 3.0) as u32, times, mods }
            }
            "right_click" => Step::Click { on: on(action)?, right: true, count: 1, times: 1, mods },
            "double_click" => Step::Click { on: on(action)?, right: false, count: 2, times: 1, mods },
            "hover" => Step::Hover(on(action)?),
            "drag" => Step::Drag { from: on(action)?, to: on("to")?, mods },
            "set" => { let v = value("value")?; if let Some(t) = v.as_str() { plain(t)?; } Step::Set(on(action)?, v) }
            "type" => {
                let into = ["into", "in"].into_iter().find(|k| o.contains_key(*k));
                Step::Type(word(action)?.unwrap_or_default().replace("\r\n", "\n").replace('\r', "\n"), into.map(on).transpose()?)
            }
            "key" => {
                let k = name(action)?;
                let keys: Vec<_> = if k.chars().count() == 1 { vec![combo(&k)] } else { k.split_whitespace().map(combo).collect() };
                if let Some((k, _)) = keys.iter().find(|(k, _)| !known_key(k)) { return Err(bad(&format!("unknown key \"{k}\""))); }
                Step::Key(keys, times)
            }
            "replace" => {
                // {replace:"Tuesday", with:"Friday"} names the text itself.
                let find = match word("find")? { Some(f) => Some(f), None => word(action).ok().flatten() }.filter(|f| !f.is_empty());
                let (Some(find), Some(with)) = (find, word("with")?) else { return Err(bad("replace needs \"find\" and \"with\"")) };
                Step::Replace { on: on(action)?, find, with, all: yes(get("all")) }
            }
            // {select:"Size", value:"Large"} can only mean the option of a drop-down.
            "select" => match ["value", "option"].into_iter().find(|k| o.contains_key(*k)) { Some(k) => Step::Set(on(action)?, value(k)?), None => Step::Select(on(action)?, match word("find")? { Some(f) => Some(f), None => word("text")? }) },
            "menu" => Step::Menu(name(action)?),
            "scroll_to" => Step::ScrollTo(on(action)?),
            "scroll" => {
                let at = if o.contains_key(action) { Some(on(action)?) } else { None };
                match word("to")?.as_deref() {
                    Some("top") => Step::ScrollEnd(at, 0.0), Some("bottom") => Step::ScrollEnd(at, 1.0),
                    Some(f) => Step::ScrollEnd(at, f.parse::<f64>().ok().filter(|f| f.is_finite()).ok_or_else(|| bad("\"to\" is \"top\", \"bottom\" or a number from 0 to 1"))?.clamp(0.0, 1.0)),
                    None => { let lines = |n: Option<f64>, or: f64| n.unwrap_or(or).clamp(-1000.0, 1000.0) as i32; let (dx, dy) = (num("dx")?, num("dy")?); Step::Scroll(at, lines(dx, 0.0), lines(dy, if dx.is_some() { 0.0 } else { -5.0 })) }
                }
            }
            "wait_for" => Step::WaitFor(name(action)?, false, wait(5.0)),
            "wait_gone" => Step::WaitFor(name(action)?, true, wait(5.0)),
            "expect" => Step::Expect(on(action)?, if o.contains_key("value") { Some(value("value")?) } else { None }, false, wait(2.0)),
            "expect_gone" => Step::Expect(on(action)?, None, true, wait(2.0)),
            "wait" => Step::Wait(num(action)?.unwrap_or(0.0).clamp(0.0, 10000.0) / 1000.0),
            "window" => Step::Window(name(action)?),
            "app" => Step::App(name(action)?),
            "move" => Step::Move(two(action)?),
            "size" => Step::Size(two(action)?),
            "focus" if yes(get(action)) => Step::Focus,
            "focus" => return Err(bad("{\"focus\":true} brings the app to the front, seldom needed; to put the caret in a field click it")),
            _ if yes(get(action)) => Step::Quit,
            _ => return Err(bad("{\"quit\":true} quits the app")),
        })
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
        assert!(matches!(Step::parse(&json!({"scroll": [1, 2], "dy": -3e10})), Ok(Step::Scroll(_, 0, -1000))));
        assert!(matches!(Step::parse(&json!({"click": [1e300, 2]})), Ok(Step::Click { on: Ref::At(p), .. }) if p.x == 1e6));
        assert!(matches!(Step::parse(&json!({"type": "a\r\nb\rc"})), Ok(Step::Type(t, None)) if t == "a\nb\nc"));
    }

    #[test]
    fn refuses_steps_it_does_not_know() {
        for s in [json!({"clik": "x"}), json!({"set": "x"}), json!({"key": "ctrl+nope"}), json!({"click": 5}), json!("x"),
            json!({"type": "x", "into": 42}), json!({"type": "x", "target": "Name"}), json!({"quit": false}), json!({"focus": "Name"}), json!({"click": "a", "type": "b"}), json!({"replace": "a", "find": "b", "with": ["c"]}),
            json!({"set": "a", "value": ["b"]}), json!({"click": "a", "times": "often"}), json!({"wait_for": "x", "timeout": "nan"}), json!({"scroll": "a", "to": "end"}), json!({"click": "a", "mods": "hyper"}), json!({"move": [1]}),
            json!({"type": "a\u{3}"}), json!({"set": "a", "value": "\u{1b}"})] { assert!(Step::parse(&s).is_err(), "{s}"); }
        assert!(Step::parse_all(&json!([])).is_err());
        assert!(matches!(Step::parse(&json!({"type": "x", "into": null, "note": "why not"})), Ok(Step::Type(_, None))));
        assert!(matches!(Step::parse(&json!({"click": "a", "mods": ["ctrl", "shift"]})), Ok(Step::Click { mods: Mods { ctrl: true, shift: true, alt: false, meta: false }, .. })));
    }
}
