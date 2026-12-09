import ApplicationServices
import AppKit
import CoreGraphics
import Foundation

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

    static func isFront(_ pid: pid_t) -> Bool {
        NSWorkspace.shared.frontmostApplication?.processIdentifier == pid
    }

    static func windowID(of el: AXUIElement) -> UInt32 {
        guard let axGetWindow else { return 0 }
        var w: UInt32 = 0
        return axGetWindow(el, &w) == 0 ? w : 0
    }

    static func focusedWindowID(_ pid: pid_t) -> UInt32 {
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

    /// Run `body` with the target app's window key but the user's app still in
    /// front; key focus is handed back afterwards. No-op wrapper when the
    /// target is already frontmost or SkyLight is unavailable.
    static func withKeyWindow<T>(_ pid: pid_t, _ body: () throws -> T) rethrows -> T {
        guard isAvailable,
              let user = NSWorkspace.shared.frontmostApplication,
              user.processIdentifier != pid else {
            return try body()
        }
        moveKeyFocus(from: user.processIdentifier, to: pid)
        Thread.sleep(forTimeInterval: 0.02)
        defer { moveKeyFocus(from: pid, to: user.processIdentifier) }
        return try body()
    }
}
