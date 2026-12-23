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
    case drag(Ref, to: Ref, mods: CGEventFlags)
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

    /// Line ends are shown as ⏎, and models copy what they are shown.
    init(_ said: [String: Any]) throws {
        var s = said
        for k in ["find", "with", "type", "value", "replace", "select", "text"] { if let t = s[k] as? String, t.contains("⏎") { s[k] = t.replacingOccurrences(of: "⏎", with: "\n") } }
        func fail(_ m: String) -> CUError { CUError("bad step \(json(s)): \(m)") }
        func ref(_ k: String) throws -> Ref { guard let r = Ref(s[k]) else { throw fail("\"\(k)\" takes an id, a label or [x,y]") }; return r }
        func number(_ k: String) -> Double? { ((s[k] as? NSNumber)?.doubleValue ?? (s[k] as? String).flatMap(Double.init)).map(sane) }
        func string(_ k: String) -> String? { s[k] as? String ?? (s[k] as? NSNumber)?.stringValue }
        let mods = parseCombo((string("mods") ?? "") + "+").flags
        let given = number("timeout") ?? 5
        let seconds = min(25, max(0, given > 60 ? given / 1000 : given))  // agents send both seconds and milliseconds
        let times = min(100, max(1, Int(number("times") ?? 1)))
        if s["click"] != nil {
            let count = min(3, max(1, Int(number("count") ?? 1)))
            self = .click(try ref("click"), right: string("button") == "right", count: count, times: times, mods: mods)
        } else if s["right_click"] != nil { self = .click(try ref("right_click"), right: true, count: 1, times: 1, mods: mods) }
        else if s["double_click"] != nil { self = .click(try ref("double_click"), right: false, count: 2, times: 1, mods: mods) }
        else if s["hover"] != nil { self = .hover(try ref("hover")) }
        else if s["drag"] != nil { self = .drag(try ref("drag"), to: try ref("to"), mods: mods) }
        else if s["set"] != nil {
            guard let v = s["value"], !(v is NSNull) else { throw fail("set needs \"value\"") }
            self = .set(try ref("set"), v)
        } else if let t = string("type") { self = .type(t, into: Ref(s["into"] ?? s["in"])) }
        else if let k = string("key") {
            for part in k.split(separator: " ") where k.count > 1 && keyCodes[parseCombo(String(part)).key] == nil { throw fail("unknown key \"\(part)\"") }
            self = .key(k, times: times)
        } else if s["replace"] != nil {
            // {replace:"Tuesday", with:"Friday"} names the text itself.
            guard let f = string("find") ?? string("replace"), !f.isEmpty, s["with"] != nil else { throw fail("replace needs \"find\" and \"with\"") }
            self = .replace(try ref("replace"), find: f, with: string("with") ?? "", all: (s["all"] as? NSNumber)?.boolValue ?? (string("all") == "true"))
        } else if s["select"] != nil {
            // {select:"Size", value:"Large"} can only mean the option of a popup.
            if let v = s["value"] ?? s["option"], !(v is NSNull) { self = .set(try ref("select"), v) }
            else { self = .select(try ref("select"), find: string("find") ?? string("text")) }
        } else if let m = string("menu") { self = .menu(m) }
        else if s["scroll_to"] != nil { self = .scrollTo(try ref("scroll_to")) }
        else if s["scroll"] != nil || s["dy"] != nil || s["dx"] != nil {
            let end: [String: Double] = ["top": 0, "bottom": 1]
            let to = (s["to"] as? String).flatMap { end[$0] } ?? number("to")
            self = .scroll(Ref(s["scroll"]), to.map { .to(min(1, max(0, $0))) } ?? .by(dx: Int32(number("dx") ?? 0), dy: Int32(number("dy") ?? (s["dx"] == nil ? -5 : 0))))
        } else if let t = string("wait_for") { self = .waitFor(t, gone: false, timeout: seconds) }
        else if let t = string("wait_gone") { self = .waitFor(t, gone: true, timeout: seconds) }
        else if s["expect"] != nil { self = .expect(try ref("expect"), s["value"], gone: false, timeout: number("timeout") == nil ? 2 : seconds) }
        else if s["expect_gone"] != nil { self = .expect(try ref("expect_gone"), nil, gone: true, timeout: number("timeout") == nil ? 2 : seconds) }
        else if let ms = number("wait") { self = .wait(min(ms, 10000) / 1000) }
        else if let w = string("window") { self = .window(w) }
        else if let a = string("app") { self = .app(a) }
        else if let m = s["move"] as? [NSNumber], m.count == 2 { self = .move(CGPoint(x: m[0].doubleValue, y: m[1].doubleValue)) }
        else if let z = s["size"] as? [NSNumber], z.count == 2 { self = .size(CGSize(width: z[0].doubleValue, height: z[1].doubleValue)) }
        else if s["focus"] != nil { self = .focus }
        else if s["quit"] != nil { self = .quit }
        else { throw fail(Step.help) }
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
