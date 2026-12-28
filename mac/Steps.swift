// The steps an agent can send, checked once at the boundary: a bad step is reported before any step has run.
import ApplicationServices
import Foundation

/// No screen, count or time needs more, and turning a larger one into an Int would end the daemon for everybody.
private func sane(_ n: Double) -> Double { n.isNaN ? 0 : min(1e6, max(-1e6, n)) }

/// Where to act: an id or label from the screen, or a pixel of the last picture.
enum Ref: CustomStringConvertible {
    case name(String), point(CGPoint)
    init?(_ v: Any?) {
        if let s = v as? String, !s.isEmpty { self = .name(s) }
        else if let xy = v as? [NSNumber], xy.count == 2 { self = .point(CGPoint(x: sane(xy[0].doubleValue), y: sane(xy[1].doubleValue))) }
        else { return nil }
    }
    var description: String {
        switch self { case .name(let s): return s; case .point(let p): return "[\(Int(p.x)),\(Int(p.y))]" }
    }
}

enum ScrollMove { case by(dx: Int32, dy: Int32), to(Double) }

enum Step {
    case click(Ref, right: Bool, count: Int, times: Int, mods: CGEventFlags)
    case hover(Ref)
    case drag(Ref, to: Ref, mods: CGEventFlags, place: String?)  // before or after what it is dragged to, instead of on it
    case set(Ref, Any)
    case type(String, into: Ref?)
    case key(String, times: Int)
    case replace(Ref, find: String, with: String, all: Bool)
    case select(Ref, find: String?)
    case menu(String)
    case scroll(Ref?, ScrollMove)
    case scrollTo(Ref)
    case waitFor(String, gone: Bool, timeout: Double)
    case wait(Double)
    case expect(Ref, Any?, gone: Bool, timeout: Double)
    case window(String)
    case app(String)
    case move(CGPoint), size(CGSize)
    case focus, quit

    static let help = "steps: click, right_click, double_click, hover, drag+to, set+value, type, key, replace+find+with(+all), select(+find), menu, scroll+dy, scroll_to, wait_for, wait_gone, wait, expect(+value), expect_gone, window, app, move, size, focus, quit"

    /// What can go with each action. Anything else is refused: a word that is passed over in silence ("target" for "into")
    /// ends with text in the wrong field.
    private static let extras: [String: [String]] = [
        "click": ["times", "mods", "count", "button"], "right_click": ["mods"], "double_click": ["mods"], "hover": [], "drag": ["to", "mods", "place"],
        "set": ["value"], "type": ["into", "in"], "key": ["times"], "replace": ["find", "with", "all"], "select": ["find", "text", "value", "option"],
        "menu": [], "scroll": ["dx", "dy", "to"], "scroll_to": [], "wait_for": [], "wait_gone": [], "wait": [], "expect": ["value"], "expect_gone": [],
        "window": [], "app": [], "move": [], "size": [], "focus": [], "quit": [],
    ]
    private static let remarks: Set<String> = ["timeout", "comment", "note", "description", "reason", "why"]  // change nothing where they do not belong

    /// Line ends are shown as ⏎, and models copy what they are shown.
    init(_ said: [String: Any]) throws {
        var s = said.filter { !($0.value is NSNull) }  // some clients send every field they know, empty
        for k in ["find", "with", "type", "value", "replace", "select", "text"] { if let t = s[k] as? String, t.contains("⏎") { s[k] = t.replacingOccurrences(of: "⏎", with: "\n") } }
        if let c = s.removeValue(forKey: "click_count") { s["count"] = c }
        func fail(_ m: String) -> CUError { CUError("bad step \(json(said)): \(m)") }
        func ref(_ k: String) throws -> Ref { guard let r = Ref(s[k]) else { throw fail("\"\(k)\" takes an id, a label or [x,y]") }; return r }
        func isTrue(_ v: Any?) -> Bool { (v as? NSNumber)?.boolValue ?? ((v as? String)?.lowercased() == "true") }
        func number(_ k: String) throws -> Double? {
            guard let v = s[k] else { return nil }
            guard let n = (v as? NSNumber)?.doubleValue ?? (v as? String).flatMap(Double.init), n.isFinite else { throw fail("\"\(k)\" takes a number") }
            return sane(n)
        }
        /// Control characters and the codes of the function keys are keys, not text: 3 is Enter.
        func plain(_ t: String) throws {
            guard !t.unicodeScalars.contains(where: { $0.value < 32 && !"\n\r\t".unicodeScalars.contains($0) || $0.value == 127 || (0xF700...0xF747).contains($0.value) }) else { throw fail("the text has a control character in it: press keys with {\"key\":…}") }
        }
        func string(_ k: String) throws -> String? {
            guard let v = s[k] else { return nil }
            guard let t = v as? String ?? (v as? NSNumber)?.stringValue else { throw fail("\"\(k)\" takes text") }
            try plain(t)
            return t
        }
        func name(_ k: String) throws -> String { guard let t = try string(k), !t.isEmpty else { throw fail("\"\(k)\" takes text") }; return t }
        func pair(_ k: String) throws -> (Double, Double) {
            guard let xy = s[k] as? [NSNumber], xy.count == 2, xy.allSatisfy({ $0.doubleValue.isFinite }) else { throw fail("\"\(k)\" takes two numbers, like [100,80]") }
            return (sane(xy[0].doubleValue), sane(xy[1].doubleValue))
        }

        var said = s.keys.filter { Step.extras[$0] != nil }.sorted()
        if said.isEmpty, s["dy"] != nil || s["dx"] != nil { said = ["scroll"] }
        guard let action = said.first else { throw fail(Step.help) }
        guard said.count == 1 else { throw fail("one action per step: send " + said.map { "{\"\($0)\":…}" }.joined(separator: ", ") + " as separate steps, in the order you want") }
        let fits = Step.extras[action]!
        if let odd = s.keys.first(where: { $0 != action && !fits.contains($0) && !Step.remarks.contains($0) }) {
            throw fail("\"\(odd)\" does not go with \"\(action)\"" + (fits.isEmpty ? ", which stands alone" : ", which takes " + fits.map { "\"\($0)\"" }.joined(separator: ", ")))
        }

        var mods: CGEventFlags = []
        if let m = s["mods"] {
            let words = (m as? [String]) ?? (m as? String)?.split(whereSeparator: { "+, ".contains($0) }).map(String.init) ?? ["?"]
            for w in words { let f = parseCombo(w); guard f.key.isEmpty, !f.flags.isEmpty else { throw fail("\"mods\" takes \"cmd\", \"shift\", \"alt\" or \"ctrl\"") }; mods.insert(f.flags) }
        }
        let limit = try number("timeout"), given = limit ?? 5
        let seconds = min(25, max(0, given > 60 ? given / 1000 : given))  // agents send both seconds and milliseconds
        let times = min(100, max(1, Int(try number("times") ?? 1)))
        switch action {
        case "click":
            let button = try string("button") ?? "left"
            guard ["left", "right"].contains(button) else { throw fail("\"button\" is \"left\" or \"right\"") }
            self = .click(try ref("click"), right: button == "right", count: min(3, max(1, Int(try number("count") ?? 1))), times: times, mods: mods)
        case "right_click": self = .click(try ref(action), right: true, count: 1, times: 1, mods: mods)
        case "double_click": self = .click(try ref(action), right: false, count: 2, times: 1, mods: mods)
        case "hover": self = .hover(try ref(action))
        case "drag":
            let place = try string("place")
            guard place == nil || ["before", "after"].contains(place!) else { throw fail("\"place\" is \"before\" or \"after\", or left out to drop on it") }
            self = .drag(try ref(action), to: try ref("to"), mods: mods, place: place)
        case "set":
            guard let v = s["value"], v is String || v is NSNumber else { throw fail("set needs \"value\": text, a number, or true/false") }
            if let t = v as? String { try plain(t) }
            self = .set(try ref(action), v)
        case "type":
            let into = s["into"] != nil ? "into" : s["in"] != nil ? "in" : nil
            self = .type(try string(action)!, into: try into.map(ref))
        case "key":
            let k = try name(action)
            for part in k.split(separator: " ") where k.count > 1 && keyCodes[parseCombo(String(part)).key] == nil { throw fail("unknown key \"\(part)\"") }
            self = .key(k, times: times)
        case "replace":
            // {replace:"Tuesday", with:"Friday"} names the text itself.
            guard let f = try string("find") ?? string(action), !f.isEmpty, let with = try string("with") else { throw fail("replace needs \"find\" and \"with\"") }
            self = .replace(try ref(action), find: f, with: with, all: isTrue(s["all"]))
        case "select":
            // {select:"Size", value:"Large"} can only mean the option of a popup.
            if let v = s["value"] ?? s["option"] { guard v is String || v is NSNumber else { throw fail("\"value\" takes an option's name") }; self = .set(try ref(action), v) }
            else { self = .select(try ref(action), find: try string("find") ?? string("text")) }
        case "menu": self = .menu(try name(action))
        case "scroll_to": self = .scrollTo(try ref(action))
        case "scroll":
            var to: Double?
            if let t = s["to"] { to = ["top": 0, "bottom": 1][t as? String ?? ""]; if to == nil { to = try? number("to") }; if to == nil { throw fail("\"to\" is \"top\", \"bottom\" or a number from 0 to 1") } }
            let dx = try number("dx"), dy = try number("dy")
            self = .scroll(s[action] == nil ? nil : try ref(action), to.map { .to(min(1, max(0, $0))) } ?? .by(dx: Int32(dx ?? 0), dy: Int32(dy ?? (dx == nil ? -5 : 0))))
        case "wait_for": self = .waitFor(try name(action), gone: false, timeout: seconds)
        case "wait_gone": self = .waitFor(try name(action), gone: true, timeout: seconds)
        case "expect": self = .expect(try ref(action), s["value"], gone: false, timeout: limit == nil ? 2 : seconds)
        case "expect_gone": self = .expect(try ref(action), nil, gone: true, timeout: limit == nil ? 2 : seconds)
        case "wait": self = .wait(min(max(0, try number(action)!), 10000) / 1000)
        case "window": self = .window(try name(action))
        case "app": self = .app(try name(action))
        case "move": let (x, y) = try pair(action); self = .move(CGPoint(x: x, y: y))
        case "size": let (w, h) = try pair(action); self = .size(CGSize(width: w, height: h))
        case "focus": guard isTrue(s[action]) else { throw fail("{\"focus\":true} brings the app to the front, seldom needed; to put the caret in a field click it") }; self = .focus
        default: guard isTrue(s[action]) else { throw fail("{\"quit\":true} quits the app") }; self = .quit
        }
    }

    /// Accepts a list, a single step, or either as a JSON string (some clients stringify nested arguments).
    static func parse(_ raw: Any?) throws -> [Step] {
        var v = raw
        if let s = raw as? String, let data = s.data(using: .utf8) { v = try? JSONSerialization.jsonObject(with: data) }
        let list = (v as? [[String: Any]]) ?? (v as? [String: Any]).map { [$0] } ?? []
        guard !list.isEmpty else { throw CUError("steps must be a list like [{\"click\":\"e3\"}]") }
        return try list.map(Step.init)
    }

    /// Steps after which the screen may look different.
    var changesUI: Bool { if case .wait = self { return false }; return true }

    /// Steps aimed at a spot rather than a control: what they do may be visible only in the picture.
    var mayOnlyShowInPixels: Bool {
        switch self {
        case .drag, .hover, .scroll, .click(.point, _, _, _, _): return true
        default: return false
        }
    }

    /// Steps that make sense after the app has quit.
    var worksWithoutApp: Bool {
        switch self { case .wait, .app, .waitFor(_, gone: true, _), .expect(_, _, gone: true, _): return true; default: return false }
    }

    /// Steps that only change or move about in a text: a window that appears after them is not their doing.
    var staysInWindow: Bool {
        switch self {
        case .replace, .select, .hover, .scroll, .scrollTo, .move, .size: return true
        case .type(let s, _): return !s.contains(where: \.isNewline)
        case .key(let k, _): return ["left", "right", "up", "down", "home", "end", "pageup", "pagedown"].contains(parseCombo(k).key)
        default: return false
        }
    }

    var isWait: Bool {
        switch self { case .wait, .waitFor, .expect: return true; default: return false }
    }

    /// Steps whose input reaches a window only while it is the key window.
    var needsKeyWindow: Bool {
        switch self {
        case .wait, .waitFor, .expect, .app, .window, .focus, .quit, .move, .size: return false
        default: return true
        }
    }
}
