// Focus without raise: an app's window becomes key while the user's app stays in front.
import AppKit
import ApplicationServices
import Carbon.HIToolbox
import Foundation
import QuartzCore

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
        lentKeys.end(pid, except: self)
        let focused = focusedWindowID(pid), front = isFront(pid)
        var target = windowID(window)
        if target == 0 || same(topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute)), window) { target = focused }
        if let h = holder { if h.pid == pid && h.window == target { return }; release() }
        if front && target == focused { return }
        record(pid, target, type: 0x0d, focus: 0x01)
        record(pid, target, type: 0x01, focus: 0)
        record(pid, target, type: 0x02, focus: 0)
        holder = (pid, target, front ? focused : nil)
        Session.current.keysAt = CACurrentMediaTime() + 0.02
        // Now and then an app behind the others does not note it (Finder, once in five times), and what follows would go to the window that had
        // the keys before. It does when it is told by name as well. That moves nothing on the screen.
        if target != focused, !front, let window {
            let app = appElement(pid), began = CACurrentMediaTime()
            func noted() -> Bool { focusedWindowID(pid) == target }
            var told = 0.0
            while !noted(), case let gone = CACurrentMediaTime() - began, gone < 0.5 {
                if gone > 0.06 + told * 0.1 { _ = setAttr(app, kAXFocusedWindowAttribute, window); told += 1 }
                nap(0.005)
            }
        }
    }

    /// The same for a panel that another process draws in the app's window.
    func move(_ pid: pid_t, _ window: UInt32) {
        guard postRecord != nil, holder?.window != window else { return }
        release()
        record(pid, window, type: 0x0d, focus: 0x01)
        record(pid, window, type: 0x01, focus: 0)
        record(pid, window, type: 0x02, focus: 0)
        holder = (pid, window, nil)
        nap(0.02)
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

private typealias KeyOwnerFn = @convention(c) (UnsafeMutableRawPointer, UnsafeMutableRawPointer) -> Int32
private let keyOwner = dlsym(skyLight, "SLPSGetKeyFocusProcess").map { unsafeBitCast($0, to: KeyOwnerFn.self) }
/// The app that gets what is typed now.
private func typedInto() -> pid_t? {
    var psn = [UInt32](repeating: 0, count: 2), more: (UInt64, UInt64) = (0, 0), pid: pid_t = 0  // what else it writes is not described anywhere: room for two words
    guard let keyOwner, let pidForPSN, keyOwner(&psn, &more) == 0, pidForPSN(psn, &pid) == 0, pid > 0 else { return nil }
    return pid
}

/// An app that opens a menu takes the keyboard from whoever has it, even in the background, and the menu closes if it is taken back.
/// So while an agent works in an app, a key the user presses that would go there goes to the app in front instead. The rest of the
/// time nothing here looks at keys, and what is looked at is not kept.
final class UserKeys {
    private let lock = NSLock()
    private var working: [pid_t: Int] = [:], leaving = Set<pid_t>(), down: [Int64: pid_t] = [:], tap: CFMachPort?, menuUntil = CFTimeInterval(0)
    /// While somebody asks for a password, macOS shows key presses to nobody else.
    var guarding: Bool { lock.withLock { keyOwner != nil && !working.isEmpty && tap.map(CGEvent.tapIsEnabled) ?? false } && !IsSecureEventInputEnabled() }
    func begin(_ pid: pid_t) {
        quiet.begin(pid)
        lock.withLock { working[pid, default: 0] += 1; if tap == nil { start() } }
        if let tap { CGEvent.tapEnable(tap: tap, enable: true) }
    }
    func end(_ pid: pid_t) {
        quiet.end(pid)
        lock.withLock { leaving.insert(pid); working[pid] = working[pid].flatMap { $0 > 1 ? $0 - 1 : nil } }
        rest()
    }
    /// A menu is about to open. A key that is on its way as it takes the keyboard would end up in it, so from now on none is let on its way.
    func menuComes() { lock.withLock { menuUntil = CACurrentMediaTime() + 0.5 } }
    /// Stops looking, once no app that was worked in has the keyboard any more.
    private func rest(_ tries: Int = 0) {
        lock.lock(); defer { lock.unlock() }
        guard working.isEmpty, let tap else { return }
        guard let to = typedInto(), leaving.contains(to) || to == getpid(), to != frontPid(), tries < 10 else { leaving = []; return CGEvent.tapEnable(tap: tap, enable: false) }
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.05) { self.rest(tries + 1) }
    }
    private func start() {
        let keys = CGEventMask(1 << CGEventType.keyDown.rawValue | 1 << CGEventType.keyUp.rawValue)
        tap = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .defaultTap, eventsOfInterest: keys, callback: { _, type, e, _ in userKeys.route(type, e) }, userInfo: nil)
        guard let tap, let source = CFMachPortCreateRunLoopSource(nil, tap, 0) else { return }
        let t = Thread { CFRunLoopAddSource(CFRunLoopGetCurrent(), source, .commonModes); CFRunLoopRun() }
        t.qualityOfService = .userInteractive; t.start()
    }
    fileprivate func route(_ type: CGEventType, _ e: CGEvent) -> Unmanaged<CGEvent>? {
        let same = Unmanaged.passUnretained(e)
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput { if let tap { CGEvent.tapEnable(tap: tap, enable: true) }; return same }
        let key = e.getIntegerValueField(.keyboardEventKeycode)
        if type == .keyUp, let to = lock.withLock({ down.removeValue(forKey: key) }) { e.postToPid(to); return nil }
        // cmd+tab, cmd+space and cmd+` belong to the system. Anything else is for the app the user is in.
        guard type == .keyDown, !(e.flags.contains(.maskCommand) && [48, 49, 50].contains(key)), let into = typedInto(), let front = frontPid() else { return same }
        let own = into == front  // what is typed goes where it should. A shortcut may be the system's, and is left alone then
        if own, !e.flags.isDisjoint(with: [.maskCommand, .maskControl]) { return same }
        // This program itself has the keyboard for an instant while it hands it back.
        guard lock.withLock({ guard own ? CACurrentMediaTime() < menuUntil : working[into] != nil || leaving.contains(into) || into == getpid() else { return false }; down[key] = front; return true }) else { return same }
        e.postToPid(front)
        return nil
    }
}
let userKeys = UserKeys()

/// Some boxes close as soon as their app loses the keys ("Go to Folder" when it is a window of its own). An agent that opens one
/// and looks at it before it goes on would never get to use it. So the keys stay with the app from that act to the next: until
/// the same agent works there again, another one needs them, or half a minute is over.
final class LentKeys {
    private let lock = NSLock()
    private var held: [pid_t: (keys: KeyFocus, session: Session)] = [:]

    func lend(_ keys: KeyFocus, _ pid: pid_t, _ session: Session) {
        lock.withLock { held[pid] = (keys, session) }
        DispatchQueue.global().asyncAfter(deadline: .now() + 30) { [weak keys] in
            guard let keys, self.lock.withLock({ guard self.held[pid]?.keys === keys else { return false }; self.held[pid] = nil; return true }) else { return }
            keys.release()
        }
    }
    /// What this agent left with the app, to go on with.
    func back(_ pid: pid_t, _ session: Session) -> KeyFocus? {
        lock.withLock { guard let h = held[pid], h.session === session else { return nil }; held[pid] = nil; return h.keys }
    }
    func end(_ pid: pid_t, except keys: KeyFocus) {
        lock.withLock { () -> KeyFocus? in guard let h = held[pid], h.keys !== keys else { return nil }; held[pid] = nil; return h.keys }?.release()
    }
}
let lentKeys = LentKeys()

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

/// An app that was asked to open behind the others can still put itself in front, as it starts or when its document is
/// ready, and some do so in the middle of their work: a browser with every empty tab. While an agent works there and for a few
/// seconds more this gives the front back to whoever had it, unless the user went there (a click, cmd+tab, a launcher) or an agent
/// asked for it. The same goes for an app that the one it works in brings up: a link that opens in the browser.
final class FrontGuard {
    private let lock = NSLock()
    private var watched: [String: CFTimeInterval] = [:]  // the apps being opened, by path, and until when
    private var user: pid_t?                             // had the front last, not counting those
    private var since = CFTimeInterval(0), command = CFTimeInterval(0), returned = CFTimeInterval(0)
    private var others = CFTimeInterval(0)               // until then an app that comes up was opened by what an agent pressed
    private var wanted: [String: CFTimeInterval] = [:]   // but not these, which an agent asked for
    private var asked = pid_t(0), earlier = CFTimeInterval(0)  // who took the keys last without the front, and `command` before that
    private var running = false

    private func path(_ url: URL?) -> String? { url?.resolvingSymlinksInPath().path }
    private func path(_ pid: pid_t) -> String? { path(NSRunningApplication(processIdentifier: pid)?.bundleURL) }

    /// Called before the app is opened, and once more when it is: from then on `seconds` are enough.
    func keepBehind(_ app: URL, _ seconds: Double, start: Bool) {
        guard let app = path(app) else { return }
        lock.lock(); defer { lock.unlock() }
        let now = CACurrentMediaTime()
        guard start else { if watched[app] != nil { watched[app] = now + seconds }; return }
        let front = frontPid()
        guard front.flatMap(path) != app else { return }
        watched[app] = now + seconds
        if running { return }
        running = true; user = front; since = now; command = 0; asked = 0
        Thread.detachNewThread { while self.look() { nap(0.005) } }
    }

    /// An agent just pressed something in this app that may open another one, as a link does. That one stays behind as well. Only so
    /// soon after: what comes up later was opened by somebody else.
    func mayOpenOthers(_ app: URL) {
        guard let app = path(app) else { return }
        lock.withLock { if watched[app] != nil { others = CACurrentMediaTime() + 2 } }
    }

    /// An agent wants this app in front, whatever was opened a moment ago.
    func allow(_ pid: pid_t) {
        lock.lock()
        if let p = path(pid) { watched[p] = nil; wanted[p] = CACurrentMediaTime() + 10 }
        let moving = CACurrentMediaTime() - returned < 0.3  // the front may just be on its way back
        lock.unlock()
        if moving { nap(0.3) }
    }

    private func look() -> Bool {
        lock.lock(); defer { lock.unlock() }
        let now = CACurrentMediaTime()
        watched = watched.filter { $0.value > now }
        guard !watched.isEmpty else { running = false; return false }
        if CGEventSource.flagsState(.combinedSessionState).contains(.maskCommand) { command = now; earlier = now }
        // Spotlight and the like take the keys and leave the front as it is.
        if let keys = typedInto(), keys != user, keys != getpid(), path(keys).map({ p in !watched.keys.contains { p == $0 || p.hasPrefix($0 + "/") } }) ?? true {
            if keys != asked { earlier = command; asked = keys }
            command = now
        }
        guard let front = frontPid(), front != user, let its = path(front), now - returned > 0.06 else { return true }
        guard let opened = watched.keys.first(where: { its == $0 || its.hasPrefix($0 + "/") }) else {
            if asked == front { command = earlier }  // it took the keys as it came up, and is no launcher
            // It may be slow to start, so whoever pressed cmd or used a launcher a while ago may have been after this one.
            if others > now, now - command > 8, (wanted[its] ?? 0) < now, NSRunningApplication(processIdentifier: front)?.activationPolicy == .regular { watched[its] = now + 4 }
            else { user = front; since = now }
            return true
        }
        let last = { (types: [CGEventType]) in types.map { CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: $0) }.min()! }
        // Any other input that is neither a key nor the pointer passing by is a swipe over to it.
        let clicked = last([.leftMouseDown]) < now - since || last([CGEventType(rawValue: ~0)!]) + 0.05 < min(0.6, last([.keyDown, .keyUp, .flagsChanged, .mouseMoved]))
        if clicked || now - command < 1 { watched[opened] = nil; return true }
        guard let user, NSRunningApplication(processIdentifier: user)?.isTerminated == false else { watched[opened] = nil; return true }
        _ = setAttr(appElement(user), kAXFrontmostAttribute, kCFBooleanTrue)
        returned = CACurrentMediaTime()
        return true
    }
}
let frontGuard = FrontGuard()

/// Only for the explicit {focus:true} step: cu-core otherwise never takes the screen.
func bringToFront(_ app: NSRunningApplication) -> Bool {
    let pid = app.processIdentifier
    frontGuard.allow(pid)
    func up() -> Bool { isFront(pid) && windowInfo(pid)?.parked != true }
    if up() { return true }
    // macOS 14+ ignores activate() from a background process; asking through accessibility works.
    for _ in 0..<2 {
        _ = setAttr(appElement(pid), kAXFrontmostAttribute, kCFBooleanTrue)
        let stop = Date().addingTimeInterval(1)
        while Date() < stop { if up() { return true }; nap(0.02) }
        // In front in name only (Stage Manager still has it parked): step to Finder and back.
        if let finder = runningApp("com.apple.finder") { _ = setAttr(appElement(finder.processIdentifier), kAXFrontmostAttribute, kCFBooleanTrue); nap(0.3) }
    }
    return up()
}

/// Run `body` with the app in front, one agent at a time, then give the screen back, unless the user has moved
/// on to something else meanwhile.
func inFront<T>(_ app: NSRunningApplication, within seconds: Double = 20, _ body: () throws -> T) throws -> T {
    let session = Session.current, pid = app.processIdentifier
    guard frontTurn.take(session, within: seconds) else { throw CUError("another agent is using the foreground; try again, or work in the background") }
    defer { frontTurn.give(session) }
    let before = frontPid()  // only now: while waiting it was the other agent's app
    guard bringToFront(app) else { throw CUError("macOS did not bring \(app.localizedName ?? "the app") to the front") }
    defer {
        if let before, before != pid, isFront(pid), let previous = NSRunningApplication(processIdentifier: before), !previous.isTerminated { _ = bringToFront(previous) }
    }
    let asked = session.asked
    session.asked = true
    defer { session.asked = asked }
    return try body()
}
