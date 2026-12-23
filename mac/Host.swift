// For programs that run an agent (an assistant app, a test runner): replies they can read without parsing the text that
// is written for the model, and a stop before buttons that need a person's yes. Asked for per call, next to the
// arguments, so the model never sees it: params._meta.cu = {"data": true, "frames": true, "stop_before": "^(delete|send)"}
import ApplicationServices
import Foundation

final class Host {
    let data: Bool, frames: Bool
    let stopBefore: NSRegularExpression?
    var held: (step: Int, label: String)?   // where an act stopped for a yes
    var ran = 0, of = 0
    var pid: pid_t?

    init?(_ meta: Any?) throws {
        guard let m = (meta as? [String: Any])?["cu"] as? [String: Any] else { return nil }
        data = m["data"] as? Bool ?? false
        frames = m["frames"] as? Bool ?? false
        guard let said = m["stop_before"], !(said is NSNull) else { stopBefore = nil; return }
        // A guard that cannot be understood must not become no guard.
        guard let s = said as? String, !s.isEmpty, let r = try? NSRegularExpression(pattern: s, options: [.caseInsensitive]) else { throw CUError("_meta.cu.stop_before is not a regular expression; nothing was done") }
        stopBefore = r
    }

    func minds(_ label: String) -> Bool {
        let s = label.trimmingCharacters(in: .whitespacesAndNewlines)
        return !s.isEmpty && stopBefore?.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)) != nil
    }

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
            // The marks stand after the last quote; inside one they are the app's own words.
            let marks = e.text.components(separatedBy: "\"").last ?? ""
            if marks.contains("*focused") || e.text.contains(" *focused (selected \"") { d["focused"] = true; out["focused"] = id }
            if marks.contains("*selected") { d["selected"] = true }
            if case .element(let x)? = e.target {
                if ["TextField", "TextArea", "SearchField", "ComboBox", "PopUpButton", "Slider", "CheckBox", "RadioButton", "Switch", "Toggle"].contains(e.role) { d["value"] = text(attr(x, kAXValueAttribute)) }
                if frames, let f = frame(x) { d["frame"] = rounded(f) }
            }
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
