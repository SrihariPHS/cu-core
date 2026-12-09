import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

# ---------- KeyCodes.forCharacter ----------
patch("KeyCodes.swift", [(
"""    /// Is this chord cmd+q / ctrl+cmd+q (quit / lock) — requires explicit confirm.""",
"""    private static let shiftedSymbols: [Character: Character] = [
        "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
        "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\\\", ":": ";", "\\"": "'", "<": ",", ">": ".", "?": "/", "~": "`",
    ]

    /// Map a character to (virtual keycode, needsShift) for stamped typing.
    static func forCharacter(_ ch: Character) -> (vk: UInt16, shift: Bool)? {
        if let v = letters[ch] ?? digits[ch] ?? punct[ch] { return (v, false) }
        let lower = ch.lowercased()
        if lower.count == 1, let lc = lower.first, ch.isUppercase,
           let v = letters[lc] ?? digits[lc] ?? punct[lc] { return (v, true) }
        if let base = shiftedSymbols[ch], let v = letters[base] ?? digits[base] ?? punct[base] { return (v, true) }
        return nil
    }

    /// Is this chord cmd+q / ctrl+cmd+q (quit / lock) — requires explicit confirm.""")])

# ---------- EventPoster: surrogate-safe chunks, flags always, stamped typing via vk+shift ----------
patch("EventPoster.swift", [(
"""            if let ns = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: mods,
                                         timestamp: ProcessInfo.processInfo.systemUptime,
                                         windowNumber: Int(window), context: nil,
                                         characters: c, charactersIgnoringModifiers: c,
                                         isARepeat: false, keyCode: vk),
               let cg = ns.cgEvent {
                if chars == nil { cg.flags = flags }""",
"""            if let ns = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: mods,
                                         timestamp: ProcessInfo.processInfo.systemUptime,
                                         windowNumber: Int(window), context: nil,
                                         characters: c, charactersIgnoringModifiers: c,
                                         isARepeat: false, keyCode: vk),
               let cg = ns.cgEvent {
                cg.flags = flags"""),
(
"""    static func typeKeysStamped(_ text: String, pid: pid_t) {
        for ch in text {
            if ch == "\\n" {
                _ = pressKeyStamped(vk: 36, flags: [], pid: pid, chars: "\\r")
            } else {
                _ = pressKeyStamped(vk: 0, flags: [], pid: pid, chars: String(ch))
            }
            Thread.sleep(forTimeInterval: 0.002)
        }
    }""",
"""    static func typeKeysStamped(_ text: String, pid: pid_t) {
        for ch in text {
            if ch == "\\n" {
                _ = pressKeyStamped(vk: 36, flags: [], pid: pid, chars: "\\r")
            } else if let (vk, shift) = KeyCodes.forCharacter(ch) {
                // Real keycode+modifier delivery (no vk=0-with-chars ambiguity).
                _ = pressKeyStamped(vk: vk, flags: shift ? [.maskShift] : [], pid: pid)
            } else {
                typeUnicode(String(ch), pid: pid)
            }
            Thread.sleep(forTimeInterval: 0.002)
        }
    }"""),
(
"""        let units = Array(text.utf16)
        var i = 0
        while i < units.count {
            let chunk = Array(units[i..<min(i + 20, units.count)])""",
"""        let units = Array(text.utf16)
        var i = 0
        while i < units.count {
            var end = min(i + 20, units.count)
            // Never split a surrogate pair across events.
            if end > i && end < units.count && units[end - 1] >= 0xD800 && units[end - 1] <= 0xDBFF { end += 1 }
            let chunk = Array(units[i..<end])"""),
(
"""            Thread.sleep(forTimeInterval: 0.002)
            i += 20
        }""",
"""            Thread.sleep(forTimeInterval: 0.002)
            i = end
        }""")])

# ---------- Background: drop focused-window-id cache ----------
patch("Background.swift", [(
"""    private static var windowIDCache: [pid_t: (UInt32, Date)] = [:]

    static func focusedWindowID(_ pid: pid_t) -> UInt32 {
        if let hit = windowIDCache[pid], Date().timeIntervalSince(hit.1) < 2.0 { return hit.0 }
        let w = focusedWindowIDUncached(pid)
        windowIDCache[pid] = (w, Date())
        return w
    }

    private static func focusedWindowIDUncached(_ pid: pid_t) -> UInt32 {""",
"""    static func focusedWindowID(_ pid: pid_t) -> UInt32 {""")])

# ---------- Models: jsonData fallback emits INTERNAL object, not {} ----------
patch("Models.swift", [(
"""func jsonData(_ obj: Any) -> Data {
    // No sortedKeys: per-key sorting on every response is measurable on
    // 800-element snapshots and nothing depends on key order.
    (try? JSONSerialization.data(withJSONObject: obj)) ?? Data("{}".utf8)
}""",
"""func jsonData(_ obj: Any) -> Data {
    // No sortedKeys: per-key sorting on every response is measurable on
    // 800-element snapshots and nothing depends on key order.
    if let data = try? JSONSerialization.data(withJSONObject: obj) { return data }
    // Never collapse a failed serialization to "{}" success: surface INTERNAL.
    return Data("{\\"error\\":\\"INTERNAL\\",\\"message\\":\\"response serialization failed (non-JSON value?)\\"}".utf8)
}""")])
print("batch B1 done")
