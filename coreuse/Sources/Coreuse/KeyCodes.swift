import CoreGraphics
import Foundation

/// Pure chord parser + virtual-keycode table (unit-testable, no GUI calls).
enum KeyCodes {
    private static let letters: [Character: UInt16] = [
        "a": 0, "s": 1, "d": 2, "f": 3, "g": 4, "h": 5, "j": 38, "k": 40, "l": 37,
        "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "u": 32, "i": 34, "o": 31, "p": 35,
        "b": 11, "n": 45, "m": 46, "z": 6, "x": 7, "c": 8, "v": 9,
    ]
    private static let digits: [Character: UInt16] = [
        "1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28, "9": 25, "0": 29,
    ]
    private static let punct: [Character: UInt16] = [
        "-": 27, "=": 24, "[": 33, "]": 30, "\\": 42, ";": 41, "'": 39,
        ",": 43, ".": 47, "/": 44, "`": 50,
    ]
    static let named: [String: UInt16] = [
        "return": 36, "enter": 36, "tab": 48, "escape": 53, "esc": 53,
        "space": 49, "delete": 51, "backspace": 51, "forwarddelete": 117, "fdelete": 117, "del": 117,
        "up": 126, "down": 125, "left": 123, "right": 124,
        "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
        "minus": 27, "equal": 24, "leftbracket": 33, "rightbracket": 30, "backslash": 42,
        "semicolon": 41, "quote": 39, "comma": 43, "period": 47, "slash": 44, "grave": 50,
        "numpad0": 82, "numpad1": 83, "numpad2": 84, "numpad3": 85, "numpad4": 86, "numpad5": 87,
        "numpad6": 88, "numpad7": 89, "numpad8": 91, "numpad9": 92,
        "numpadadd": 69, "numpadsubtract": 78, "numpadmultiply": 67, "numpaddivide": 75,
        "numpaddecimal": 65, "numpadenter": 76,
        "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
        "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    ]
    static let supportedHint = "single chars (a-z 0-9 - = [ ] \\ ; ' , . / `) or named keys: "
        + "return tab escape space delete backspace forwarddelete up down left right home end pageup pagedown f1-f12; "
        + "modifiers joined with '+': cmd/command, ctrl/control, alt/option, shift (e.g. cmd+a, cmd+shift+t)."

    /// Parse e.g. "cmd+shift+t", "Return", "7". Returns nil for unknown tokens.
    static func parse(_ raw: String) -> (vk: UInt16, flags: CGEventFlags)? {
        let rawParts = raw.split(separator: "+", omittingEmptySubsequences: false)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        let parts = rawParts.map { $0.lowercased() }
        guard !parts.isEmpty, parts.count <= 5 else { return nil }
        var flags: CGEventFlags = []
        var keyToken: String? = nil
        var keyTokenRaw: String? = nil
        for (pi, p) in parts.enumerated() {
            switch p {
            case "cmd", "command", "meta", "super": flags.insert(.maskCommand)
            case "ctrl", "control": flags.insert(.maskControl)
            case "alt", "option", "opt": flags.insert(.maskAlternate)
            case "shift": flags.insert(.maskShift)
            default:
                guard keyToken == nil else { return nil }
                keyToken = p
                keyTokenRaw = rawParts[pi]
            }
        }
        guard let tok = keyToken else { return nil }
        if tok.count == 1, let c = tok.first {
            if let vk = letters[c] ?? digits[c] ?? punct[c] {
                var f = flags
                // Uppercase detection must use the RAW token (parts are lowercased).
                if (keyTokenRaw ?? "").contains(where: { $0.isUppercase }) { f.insert(.maskShift) }
                return (vk, f)
            }
            return nil
        }
        if let vk = named[tok] { return (vk, flags) }
        return nil
    }

    private static let shiftedSymbols: [Character: Character] = [
        "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
        "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\", ":": ";", "\"": "'", "<": ",", ">": ".", "?": "/", "~": "`",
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

    /// Is this chord cmd+q / ctrl+cmd+q (quit / lock) — requires explicit confirm.
    static func isDestructiveChord(vk: UInt16, flags: CGEventFlags) -> Bool {
        vk == 12 && flags.contains(.maskCommand) // "q"
    }
}
