import AppKit
import CoreGraphics
import Foundation

/// CGEvent synthetic input, addressed to a pid (never the global HID stream),
/// optionally stamped with the target window number so AppKit delivers events
/// to that window while the app is in the background (cu-core technique).
enum EventPoster {
    static func post(_ ev: CGEvent, pid: pid_t, window: UInt32? = nil) {
        switch ev.type {
        case .mouseMoved, .leftMouseDown, .leftMouseUp, .rightMouseDown, .rightMouseUp,
             .leftMouseDragged, .rightMouseDragged, .otherMouseDown, .otherMouseUp, .scrollWheel:
            Background.AgentCursor.show(at: ev.location)
        default: break
        }
        if let window, window > 0 {
            ev.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(window))
            ev.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(window))
        }
        if pid > 0 {
            ev.postToPid(pid)
        } else {
            ev.post(tap: .cghidEventTap)
        }
        // Slight separation so targets register discrete events.
        Thread.sleep(forTimeInterval: 0.012)
    }

    static func mouseKind(_ button: String, down: Bool) -> CGEventType {
        switch button {
        case "right": return down ? .rightMouseDown : .rightMouseUp
        case "middle": return down ? .otherMouseDown : .otherMouseUp
        default: return down ? .leftMouseDown : .leftMouseUp
        }
    }
    static func mouseButton(_ button: String) -> CGMouseButton {
        switch button {
        case "right": return .right
        case "middle": return .center
        default: return .left
        }
    }

    static func move(to pt: CGPoint, pid: pid_t, window: UInt32? = nil) {
        guard let ev = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left) else { return }
        post(ev, pid: pid, window: window)
    }

    static func click(at pt: CGPoint, pid: pid_t, button: String = "left", count: Int = 1, window: UInt32? = nil) {
        move(to: pt, pid: pid, window: window)
        for _ in 0..<max(1, count) {
            if let d = CGEvent(mouseEventSource: nil, mouseType: mouseKind(button, down: true), mouseCursorPosition: pt, mouseButton: mouseButton(button)) {
                post(d, pid: pid, window: window)
            }
            if let u = CGEvent(mouseEventSource: nil, mouseType: mouseKind(button, down: false), mouseCursorPosition: pt, mouseButton: mouseButton(button)) {
                post(u, pid: pid, window: window)
            }
            Thread.sleep(forTimeInterval: 0.08)
        }
    }

    static func drag(from: CGPoint, to: CGPoint, pid: pid_t, window: UInt32? = nil) {
        move(to: from, pid: pid, window: window)
        if let d = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: from, mouseButton: .left) { post(d, pid: pid, window: window) }
        let steps = 10
        for i in 1...steps {
            let t = CGFloat(i) / CGFloat(steps)
            let p = CGPoint(x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t)
            if let m = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDragged, mouseCursorPosition: p, mouseButton: .left) { post(m, pid: pid, window: window) }
            Thread.sleep(forTimeInterval: 0.016)
        }
        if let u = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: to, mouseButton: .left) { post(u, pid: pid, window: window) }
    }

    /// Scroll wheel lines. Positive dy = content moves up-page (wheel up); callers map direction.
    static func scroll(at pt: CGPoint, pid: pid_t, dxLines: Int, dyLines: Int, window: UInt32? = nil) {
        move(to: pt, pid: pid, window: window)
        guard let ev = CGEvent(scrollWheelEvent2Source: nil, units: .line,
                               wheelCount: 2, wheel1: Int32(dyLines), wheel2: Int32(dxLines), wheel3: 0) else { return }
        ev.location = pt
        post(ev, pid: pid, window: window)
    }

    /// A key event stamped with the app's focused window number (as AppKit's
    /// own events are), sent to the app's process only: AppKit then delivers
    /// it to that window even while the app is in the background.
    @discardableResult
    static func pressKeyStamped(vk: UInt16, flags: CGEventFlags, pid: pid_t, chars: String? = nil) -> Bool {
        let window = Background.focusedWindowID(pid)
        guard window > 0 else { return false }
        var posted = false
        for type in [NSEvent.EventType.keyDown, .keyUp] {
            var mods: NSEvent.ModifierFlags = []
            if flags.contains(.maskCommand) { mods.insert(.command) }
            if flags.contains(.maskShift) { mods.insert(.shift) }
            if flags.contains(.maskAlternate) { mods.insert(.option) }
            if flags.contains(.maskControl) { mods.insert(.control) }
            let c = chars ?? ""
            if let ns = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: mods,
                                         timestamp: ProcessInfo.processInfo.systemUptime,
                                         windowNumber: Int(window), context: nil,
                                         characters: c, charactersIgnoringModifiers: c,
                                         isARepeat: false, keyCode: vk),
               let cg = ns.cgEvent {
                cg.flags = flags
                if pid > 0 { cg.postToPid(pid) } else { cg.post(tap: .cghidEventTap) }
                posted = true
            }
        }
        return posted
    }

    static func pressKey(vk: UInt16, flags: CGEventFlags, pid: pid_t) {
        // Frontmost target: plain pid-posted events reach the key window
        // directly — stamping/window lookups would only add latency.
        if !Background.isFront(pid), pressKeyStamped(vk: vk, flags: flags, pid: pid) {
            Thread.sleep(forTimeInterval: 0.003)
            return
        }
        // Fallback (no window id / no SkyLight): plain pid-posted key events.
        if let d = CGEvent(keyboardEventSource: nil, virtualKey: vk, keyDown: true) {
            d.flags = flags
            if pid > 0 { d.postToPid(pid) } else { d.post(tap: .cghidEventTap) }
            Thread.sleep(forTimeInterval: 0.003)
        }
        if let u = CGEvent(keyboardEventSource: nil, virtualKey: vk, keyDown: false) {
            u.flags = flags
            if pid > 0 { u.postToPid(pid) } else { u.post(tap: .cghidEventTap) }
        }
    }

    /// Per-character stamped keystrokes (real typing: SwiftUI bindings,
    /// autocomplete and IME-sensitive apps see actual key events).
    static func typeKeysStamped(_ text: String, pid: pid_t) {
        for ch in text {
            if ch == "\n" {
                _ = pressKeyStamped(vk: 36, flags: [], pid: pid, chars: "\r")
            } else if let (vk, shift) = KeyCodes.forCharacter(ch) {
                // Real keycode+modifier delivery (no vk=0-with-chars ambiguity).
                _ = pressKeyStamped(vk: vk, flags: shift ? [.maskShift] : [], pid: pid)
            } else {
                typeUnicode(String(ch), pid: pid)
            }
            Thread.sleep(forTimeInterval: 0.002)
        }
    }

    /// Unicode text entry in <=20 UTF-16 chunks (keyboard-layout independent).
    /// No per-event sleep (12ms/event made 1000 chars cost ~1.2s); 2ms per chunk.
    static func typeUnicode(_ text: String, pid: pid_t) {
        func postFast(_ ev: CGEvent) {
            if pid > 0 { ev.postToPid(pid) } else { ev.post(tap: .cghidEventTap) }
        }
        let units = Array(text.utf16)
        var i = 0
        while i < units.count {
            var end = min(i + 20, units.count)
            // Never split a surrogate pair across events.
            if end > i && end < units.count && units[end - 1] >= 0xD800 && units[end - 1] <= 0xDBFF { end += 1 }
            let chunk = Array(units[i..<end])
            if let d = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true) {
                d.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
                postFast(d)
            }
            if let u = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: false) {
                u.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
                postFast(u)
            }
            Thread.sleep(forTimeInterval: 0.002)
            i = end
        }
    }
}
