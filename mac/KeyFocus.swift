// Focus without raise: an app's window becomes key while the user's app stays in front.
import AppKit
import ApplicationServices
import Foundation

// MARK: - Focus without raise (SkyLight window-server records, as used by yabai)
// Tells an app one of its windows is now key, without activating the app or moving any window:
// window commands (Save, Close, Select All...) then run while the user's app stays in front.

typealias PostRecordFn = @convention(c) (UnsafeRawPointer, UnsafeRawPointer) -> Int32
typealias PSNForPIDFn = @convention(c) (pid_t, UnsafeMutableRawPointer) -> Int32
typealias AXGetWindowFn = @convention(c) (AXUIElement, UnsafeMutablePointer<UInt32>) -> Int32
let skyLight = dlopen("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight", RTLD_LAZY)
let postRecord: PostRecordFn? = dlsym(skyLight, "SLPSPostEventRecordTo").map { unsafeBitCast($0, to: PostRecordFn.self) }
let psnForPID: PSNForPIDFn? = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "GetProcessForPID").map { unsafeBitCast($0, to: PSNForPIDFn.self) }
let axGetWindow: AXGetWindowFn? = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "_AXUIElementGetWindow").map { unsafeBitCast($0, to: AXGetWindowFn.self) }

func focusedWindowID(_ pid: pid_t) -> UInt32 {
    let a = AXUIElementCreateApplication(pid)
    var w: UInt32 = 0
    if let f = attr(a, kAXFocusedWindowAttribute) ?? (attr(a, kAXWindowsAttribute) as? [AnyObject])?.first { _ = axGetWindow?(f as! AXUIElement, &w) }
    return w
}

func record(_ pid: pid_t, _ window: UInt32, type: UInt8, focus: UInt8) {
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

func windowID(_ w: AXUIElement?) -> UInt32 {
    var id: UInt32 = 0
    if let w { _ = axGetWindow?(w, &id) }
    return id
}

/// Lets one background app take keystrokes and window commands for a while. The app is told its window is key;
/// the user's app is told nothing, so it keeps the user's keyboard, and several agents can do this at once in
/// different apps.
final class KeyFocus {
    private var holder: (pid: pid_t, window: UInt32, previous: UInt32?)?

    /// True when real keystrokes reach `pid`: it is in front, or it was given the key.
    func reaches(_ pid: pid_t) -> Bool { holder?.pid == pid || isFront(pid) }

    func take(_ pid: pid_t, _ window: AXUIElement?) {
        guard postRecord != nil else { return }
        let focused = focusedWindowID(pid), front = isFront(pid)
        var target = windowID(window)
        if target == 0 || same(topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute)), window) { target = focused }
        if let h = holder { if h.pid == pid && h.window == target { return }; release() }
        if front && target == focused { return }
        record(pid, target, type: 0x0d, focus: 0x01)
        record(pid, target, type: 0x01, focus: 0)
        record(pid, target, type: 0x02, focus: 0)
        holder = (pid, target, front ? focused : nil)
        Thread.sleep(forTimeInterval: 0.02)
    }

    func release() {
        guard let h = holder else { return }
        holder = nil
        if isFront(h.pid) {
            // The user is in this same app: give their window its key back.
            if let previous = h.previous { record(h.pid, previous, type: 0x01, focus: 0); record(h.pid, previous, type: 0x02, focus: 0) }
        } else { record(h.pid, h.window, type: 0x0d, focus: 0x02) }
    }
}

typealias FrontProcessFn = @convention(c) (UnsafeMutableRawPointer) -> Int32
typealias PIDForPSNFn = @convention(c) (UnsafeRawPointer, UnsafeMutablePointer<pid_t>) -> Int32
let frontProcess = dlsym(skyLight, "_SLPSGetFrontProcess").map { unsafeBitCast($0, to: FrontProcessFn.self) }
let pidForPSN = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "GetProcessPID").map { unsafeBitCast($0, to: PIDForPSNFn.self) }

/// The app in front, from the window server: NSWorkspace keeps an old answer after key focus has been lent out.
func frontPid() -> pid_t? {
    var psn = [UInt32](repeating: 0, count: 2), pid: pid_t = 0
    if let frontProcess, let pidForPSN, frontProcess(&psn) == 0, pidForPSN(psn, &pid) == 0, pid > 0 { return pid }
    return NSWorkspace.shared.frontmostApplication?.processIdentifier
}
func isFront(_ pid: pid_t) -> Bool { frontPid() == pid }

/// Only for the explicit {focus:true} step: cu-core otherwise never takes the screen.
func bringToFront(_ app: NSRunningApplication) -> Bool {
    let pid = app.processIdentifier
    func up() -> Bool { isFront(pid) && windowInfo(pid)?.parked != true }
    if up() { return true }
    // macOS 14+ ignores activate() from a background process; asking through accessibility works.
    for _ in 0..<2 {
        _ = setAttr(appElement(pid), kAXFrontmostAttribute, kCFBooleanTrue)
        let stop = Date().addingTimeInterval(1)
        while Date() < stop { if up() { return true }; Thread.sleep(forTimeInterval: 0.02) }
        // In front in name only (Stage Manager still has it parked): step to Finder and back.
        if let finder = runningApp("com.apple.finder") { _ = setAttr(appElement(finder.processIdentifier), kAXFrontmostAttribute, kCFBooleanTrue); Thread.sleep(forTimeInterval: 0.3) }
    }
    return up()
}

/// Run `body` with the app in front, one agent at a time, then give the screen back, unless the user has moved
/// on to something else meanwhile.
func inFront<T>(_ app: NSRunningApplication, within seconds: Double = 20, _ body: () throws -> T) throws -> T {
    let session = Session.current, pid = app.processIdentifier, before = frontPid()
    guard frontTurn.take(session, within: seconds) else { throw CUError("another agent is using the foreground; try again, or work in the background") }
    defer { frontTurn.give(session) }
    guard bringToFront(app) else { throw CUError("macOS did not bring \(app.localizedName ?? "the app") to the front") }
    defer {
        if let before, before != pid, isFront(pid), let previous = NSRunningApplication(processIdentifier: before), !previous.isTerminated { _ = bringToFront(previous) }
    }
    return try body()
}
