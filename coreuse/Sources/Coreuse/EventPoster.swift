import CoreGraphics
import Foundation

/// CGEvent synthetic input. AX-first is handled by callers; this is the fallback path.
/// Events are posted to a pid (CGEventPostToPid) so they reach background apps;
/// falls back to the HID tap when pid == 0 (frontmost app).
enum EventPoster {
    static func post(_ ev: CGEvent, pid: pid_t) {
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

    static func move(to pt: CGPoint, pid: pid_t) {
        guard let ev = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left) else { return }
        post(ev, pid: pid)
    }

    static func click(at pt: CGPoint, pid: pid_t, button: String = "left", count: Int = 1) {
        move(to: pt, pid: pid)
        for _ in 0..<max(1, count) {
            if let d = CGEvent(mouseEventSource: nil, mouseType: mouseKind(button, down: true), mouseCursorPosition: pt, mouseButton: mouseButton(button)) {
                post(d, pid: pid)
            }
            if let u = CGEvent(mouseEventSource: nil, mouseType: mouseKind(button, down: false), mouseCursorPosition: pt, mouseButton: mouseButton(button)) {
                post(u, pid: pid)
            }
            Thread.sleep(forTimeInterval: 0.08)
        }
    }

    static func drag(from: CGPoint, to: CGPoint, pid: pid_t) {
        move(to: from, pid: pid)
        if let d = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: from, mouseButton: .left) { post(d, pid: pid) }
        let steps = 10
        for i in 1...steps {
            let t = CGFloat(i) / CGFloat(steps)
            let p = CGPoint(x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t)
            if let m = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDragged, mouseCursorPosition: p, mouseButton: .left) { post(m, pid: pid) }
            Thread.sleep(forTimeInterval: 0.016)
        }
        if let u = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: to, mouseButton: .left) { post(u, pid: pid) }
    }

    /// Scroll wheel lines. Positive dy = content moves up-page (wheel up); callers map direction.
    static func scroll(at pt: CGPoint, pid: pid_t, dxLines: Int, dyLines: Int) {
        move(to: pt, pid: pid)
        guard let ev = CGEvent(scrollWheelEvent2Source: nil, units: .line,
                               wheelCount: 2, wheel1: Int32(dyLines), wheel2: Int32(dxLines), wheel3: 0) else { return }
        let loc = CGPoint(x: pt.x, y: pt.y)
        ev.location = loc
        post(ev, pid: pid)
    }

    static func pressKey(vk: UInt16, flags: CGEventFlags, pid: pid_t) {
        // 3ms down/up separation is plenty for pid-targeted events (was 12ms x2,
        // which alone lost press_key latency benchmarks to the incumbent).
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

    /// Unicode text entry in <=20 UTF-16 chunks (keyboard-layout independent).
    /// No per-event sleep (12ms/event made 1000 chars cost ~1.2s); 2ms per chunk.
    static func typeUnicode(_ text: String, pid: pid_t) {
        func postFast(_ ev: CGEvent) {
            if pid > 0 { ev.postToPid(pid) } else { ev.post(tap: .cghidEventTap) }
        }
        let units = Array(text.utf16)
        var i = 0
        while i < units.count {
            let chunk = Array(units[i..<min(i + 20, units.count)])
            if let d = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true) {
                d.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
                postFast(d)
            }
            if let u = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: false) {
                u.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
                postFast(u)
            }
            Thread.sleep(forTimeInterval: 0.002)
            i += 20
        }
    }
}
