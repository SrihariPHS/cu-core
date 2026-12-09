import ApplicationServices
import AppKit
import CoreGraphics
import Foundation
import QuartzCore

/// True-background operation, ported from cu-core's daemon (main.swift):
/// SkyLight focus-without-raise makes a background app's window KEY without
/// activating the app, so key events, menu commands and close buttons land
/// while the user's frontmost app stays frontmost. The frontmost pid never
/// changes unless the caller explicitly uses activate_app / activate:true.
enum Background {
    typealias PostRecordFn = @convention(c) (UnsafeRawPointer, UnsafeRawPointer) -> Int32
    typealias PSNForPIDFn = @convention(c) (pid_t, UnsafeMutableRawPointer) -> Int32
    typealias AXGetWindowFn = @convention(c) (AXUIElement, UnsafeMutablePointer<UInt32>) -> Int32

    private static let skyLight = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_LAZY)
    private static let postRecord: PostRecordFn? = dlsym(skyLight, "SLPSPostEventRecordTo").map { unsafeBitCast($0, to: PostRecordFn.self) }
    private static let psnForPID: PSNForPIDFn? = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "GetProcessForPID").map { unsafeBitCast($0, to: PSNForPIDFn.self) }
    private static let axGetWindow: AXGetWindowFn? = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "_AXUIElementGetWindow").map { unsafeBitCast($0, to: AXGetWindowFn.self) }

    static var isAvailable: Bool { postRecord != nil && psnForPID != nil }

    /// Frontmost pid via the AXFrontmost attribute — the same signal System
    /// Events/auditors measure. NSWorkspace.frontmostApplication goes stale
    /// in this CLI process (main thread blocks in readLine, never pumps the
    /// runloop), and CGWindowList z-order disagrees with activation state
    /// for newly created windows. AXFrontmost is live and authoritative.
    static func frontmostPid() -> pid_t {
        for app in NSWorkspace.shared.runningApplications where app.activationPolicy == .regular {
            let el = AX.appElement(pid: app.processIdentifier)
            if AX.boolAttr(el, "AXFrontmost", default: false) { return app.processIdentifier }
        }
        return 0
    }

    static func isFront(_ pid: pid_t) -> Bool {
        AX.boolAttr(AX.appElement(pid: pid), "AXFrontmost", default: false)
    }

    static func windowID(of el: AXUIElement) -> UInt32 {
        guard let axGetWindow else { return 0 }
        var w: UInt32 = 0
        return axGetWindow(el, &w) == 0 ? w : 0
    }

    private static var windowIDCache: [pid_t: (UInt32, Date)] = [:]

    static func focusedWindowID(_ pid: pid_t) -> UInt32 {
        if let hit = windowIDCache[pid], Date().timeIntervalSince(hit.1) < 2.0 { return hit.0 }
        let w = focusedWindowIDUncached(pid)
        windowIDCache[pid] = (w, Date())
        return w
    }

    private static func focusedWindowIDUncached(_ pid: pid_t) -> UInt32 {
        let a = AX.appElement(pid: pid)
        var target: AXUIElement? = nil
        if let v = AX.copyAttr(a, kAXFocusedWindowAttribute) {
            target = unsafeBitCast(v, to: AXUIElement.self)
        } else if let first = AX.elements(AX.copyAttr(a, kAXWindowsAttribute)).first {
            target = first
        }
        guard let target else { return 0 }
        return windowID(of: target)
    }

    /// The app's on-screen window containing a point (for routing background mouse events).
    static func windowAt(_ point: CGPoint, _ pid: pid_t) -> UInt32? {
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else { return nil }
        for w in list where (w[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == pid {
            if let b = w[kCGWindowBounds as String] as? [String: CGFloat],
               CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0).contains(point) {
                return (w[kCGWindowNumber as String] as? NSNumber)?.uint32Value
            }
        }
        return nil
    }

    private static func record(_ pid: pid_t, _ window: UInt32, type: UInt8, focus: UInt8) {
        guard let postRecord, let psnForPID else { return }
        var psn = [UInt32](repeating: 0, count: 2)
        guard psnForPID(pid, &psn) == 0 else { return }
        var b = [UInt8](repeating: 0, count: 0xf8)
        b[0x04] = 0xf8; b[0x08] = type
        if focus != 0 { b[0x8a] = focus }
        if type == 0x01 || type == 0x02 { b[0x3a] = 0x10; for i in 0x20..<0x30 { b[i] = 0xff } }
        withUnsafeBytes(of: window) { for i in 0..<4 { b[0x3c + i] = $0[i] } }
        _ = postRecord(psn, b)
    }

    static func moveKeyFocus(from: pid_t, to: pid_t) {
        record(from, focusedWindowID(from), type: 0x0d, focus: 0x02)
        let w = focusedWindowID(to)
        record(to, w, type: 0x0d, focus: 0x01)
        record(to, w, type: 0x01, focus: 0)
        record(to, w, type: 0x02, focus: 0)
    }

    /// Purple agent tag (aside/MunimAgentCursor-style): a small floating dot
    /// that follows the agent's synthetic pointer so the user can see where
    /// the agent is acting. Non-activating panel, mouse-transparent; it never
    /// takes focus or frontmost status. Disable with COREUSE_NO_CURSOR=1.
    enum AgentCursor {
        private static var panel: NSPanel? = nil
        private static var inited = false
        private static let size: CGFloat = 18

        static func show(at point: CGPoint) {
            if ProcessInfo.processInfo.environment["COREUSE_NO_CURSOR"] == "1" { return }
            if !inited {
                NSApplication.shared.setActivationPolicy(.accessory)
                inited = true
            }
            if panel == nil {
                let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: size, height: size),
                                styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
                p.level = .floating
                p.isOpaque = false
                p.backgroundColor = .clear
                p.ignoresMouseEvents = true
                p.hasShadow = false
                let v = NSView(frame: NSRect(x: 0, y: 0, width: size, height: size))
                v.wantsLayer = true
                let layer = CALayer()
                layer.frame = v.bounds
                layer.cornerRadius = size / 2
                layer.backgroundColor = NSColor(calibratedRed: 0.62, green: 0.35, blue: 1.0, alpha: 0.95).cgColor
                layer.borderColor = NSColor.white.cgColor
                layer.borderWidth = 2
                v.layer = layer
                p.contentView = v
                panel = p
            }
            guard let panel else { return }
            // AX/CG points are top-left-origin; AppKit is bottom-left.
            let primaryH = NSScreen.main?.frame.height ?? 900
            panel.setFrameOrigin(NSPoint(x: point.x - size / 2, y: primaryH - point.y - size / 2))
            panel.orderFrontRegardless()
        }
    }

    /// Run `body` with the target app's window key but the user's app still in
    /// front; key focus is handed back afterwards. No-op wrapper when the
    /// target is already frontmost or SkyLight is unavailable.
    static func withKeyWindow<T>(_ pid: pid_t, _ body: () throws -> T) rethrows -> T {
        let userPid = frontmostPid()
        guard isAvailable, userPid != 0, userPid != pid else {
            return try body()
        }
        moveKeyFocus(from: userPid, to: pid)
        Thread.sleep(forTimeInterval: 0.005)
        defer { moveKeyFocus(from: pid, to: userPid) }
        return try body()
    }
}
