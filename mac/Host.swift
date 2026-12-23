// For programs that run an agent (an assistant app, a test runner): replies they can read without parsing the text that
// is written for the model, and a stop before buttons that need a person's yes. Asked for per call, next to the
// arguments, so the model never sees it: params._meta.cu = {"data": true, "frames": true, "stop_before": "^(delete|send)"}
// After a yes the rest is sent with the stop still on and "allow": the label, which lets that one press of the first step by.
import ApplicationServices
import Foundation

final class Host {
    let data: Bool, frames: Bool
    let stopBefore: NSRegularExpression?
    let allow: String?
    private var press = 0, allowed: Int?    // a yes is for one press, though one press can be asked about under several names
    var held: (step: Int, label: String)?   // where an act stopped for a yes
    var ran = 0, of = 0
    var pid: pid_t?

    init?(_ meta: Any?) throws {
        guard let m = (meta as? [String: Any])?["cu"] as? [String: Any] else { return nil }
        data = m["data"] as? Bool ?? false
        frames = m["frames"] as? Bool ?? false
        allow = m["allow"] as? String
        guard let said = m["stop_before"], !(said is NSNull) else { stopBefore = nil; return }
        // A guard that cannot be understood must not become no guard.
        guard let s = said as? String, !s.isEmpty, let r = try? NSRegularExpression(pattern: s, options: [.caseInsensitive]) else { throw CUError("_meta.cu.stop_before is not a regular expression; nothing was done") }
        stopBefore = r
    }

    func minds(_ label: String) -> Bool {
        let s = label.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !s.isEmpty, stopBefore?.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)) != nil else { return false }
        if ran == 0, label == allow, allowed == nil || allowed == press { allowed = press; return false }
        return true
    }
    func nextPress() { press += 1 }

    /// The reply as data: the state of the app the call ended in.
    func reply() -> [String: Any] {
        var out: [String: Any] = [:]
        if of > 0 { out["act"] = ["ran": ran, "of": of] as [String: Any] }
        if let held { out["needs_yes"] = ["step": held.step, "label": held.label] as [String: Any] }
        guard data, let pid, let snap = memory(pid).latest else { return out }
        out["pid"] = Int(pid)
        out["front"] = isFront(pid)
        out["partial"] = snap.partial
        if let w = memory(pid).window {
            let sheet = attrList(w, kAXChildrenAttribute).contains { roleOf($0) == "Sheet" }
            var window: [String: Any] = ["title": attrString(w, kAXTitleAttribute) ?? "", "sheet": sheet,
                                         "modal": sheet || attrBool(w, kAXModalAttribute) || ["AXDialog", "AXSystemDialog"].contains(attrString(w, kAXSubroleAttribute) ?? "")]
            if frames, let f = frame(w) { window["frame"] = rounded(f) }
            out["window"] = window
        }
        out["menu_open"] = snap.entries.contains { $0.text == "# open menu" }
        out["elements"] = snap.entries.compactMap { e -> [String: Any]? in
            guard let id = e.id else { return nil }
            var d: [String: Any] = ["id": id, "role": e.role, "label": e.label, "text": e.text]
            if !e.enabled { d["enabled"] = false }
            if e.focused { d["focused"] = true; out["focused"] = id }
            if e.selected { d["selected"] = true }
            if ["TextField", "TextArea", "SearchField", "ComboBox", "PopUpButton", "Slider", "CheckBox", "RadioButton", "Switch", "Toggle"].contains(e.role) { d["value"] = e.value }
            if frames, case .element(let x)? = e.target, let f = frame(x) { d["frame"] = rounded(f) }
            return d
        }
        return out
    }

    private func rounded(_ f: CGRect) -> [Int] { [f.minX, f.minY, f.width, f.height].map { $0.isFinite ? Int($0.rounded()) : 0 } }
}

/// Thrown before the press, so nothing has happened yet.
struct NeedsYes: Error, CustomStringConvertible {
    let label: String
    var description: String { "not pressed: \"\(clip(label, 60))\" needs the user's yes first" }
}
