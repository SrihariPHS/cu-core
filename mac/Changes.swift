// Change notifications: one AXObserver per app on a run-loop thread, so waits end when the app stops changing.
import ApplicationServices
import Foundation
import QuartzCore

let changeLock = NSLock()
var changedAt: [pid_t: CFTimeInterval] = [:]
var observers: [pid_t: AXObserver] = [:]
private var subscribing = Set<pid_t>()
/// What was handed to macOS for an app, kept for good even if the app would not have it yet: macOS goes on using it on a thread of
/// its own after the call has come back, and letting go of it there ended this whole program.
private struct Handed { let observer: AXObserver, app: AXUIElement, refcon: UnsafeMutableRawPointer }
private var handed: [pid_t: Handed] = [:], kept: [Handed] = []
var observerLoop: CFRunLoop?

func lastChange(_ pid: pid_t) -> CFTimeInterval {
    changeLock.lock(); defer { changeLock.unlock() }
    return changedAt[pid] ?? 0
}

/// Goes with every notification. An object that is never let go, not just the number: for a panel that another process draws
/// (Save, Open), macOS takes hold of whatever is given to it here, and a number crashes it.
private final class Watched: NSObject { let pid: pid_t; init(_ pid: pid_t) { self.pid = pid } }

let onChange: AXObserverCallback = { _, _, _, refcon in
    guard let refcon else { return }
    let pid = Unmanaged<Watched>.fromOpaque(refcon).takeUnretainedValue().pid
    changeLock.lock(); changedAt[pid] = CACurrentMediaTime(); changeLock.unlock()
    changeSignal.lock(); changeCount[pid, default: 0] += 1; changeSignal.broadcast(); changeSignal.unlock()
}

/// The app has quit. What macOS was handed stays, only no longer under this number.
func unwatch(_ pid: pid_t) {
    if let old = handed.removeValue(forKey: pid) { kept.append(old) }
    observers[pid] = nil
}

/// Subscribe to the app's UI-change notifications once. Returns false if the app does not support them.
func watch(_ pid: pid_t) -> Bool {
    // A busy app takes its time over this, so it is asked without holding up the agents in other apps.
    let (known, mine) = sharedLock.withLock { observers[pid] != nil ? (true, false) : (false, subscribing.insert(pid).inserted) }
    guard mine else { return known }
    defer { sharedLock.withLock { _ = subscribing.remove(pid) } }
    guard let loop = observerLoop else { return false }
    var mineToUse = sharedLock.withLock { handed[pid] }
    if mineToUse == nil {
        var observer: AXObserver?
        guard AXObserverCreate(pid, onChange, &observer) == .success, let observer else { return false }
        let new = Handed(observer: observer, app: AXUIElementCreateApplication(pid), refcon: Unmanaged.passRetained(Watched(pid)).toOpaque())
        sharedLock.withLock { handed[pid] = new }
        mineToUse = new
    }
    guard let observer = mineToUse?.observer, let app = mineToUse?.app, let refcon = mineToUse?.refcon else { return false }
    var any = false
    for n in [kAXValueChangedNotification, kAXUIElementDestroyedNotification, kAXCreatedNotification,
              kAXFocusedUIElementChangedNotification, kAXTitleChangedNotification, kAXSelectedChildrenChangedNotification,
              kAXSelectedTextChangedNotification, kAXLayoutChangedNotification, kAXWindowCreatedNotification,
              kAXSelectedRowsChangedNotification, kAXRowCountChangedNotification, kAXMenuOpenedNotification] {
        if [.success, .notificationAlreadyRegistered].contains(AXObserverAddNotification(observer, app, n as CFString, refcon)) { any = true }
    }
    guard any else { return false }
    CFRunLoopAddSource(loop, AXObserverGetRunLoopSource(observer), .defaultMode)
    CFRunLoopWakeUp(loop)
    sharedLock.withLock { observers[pid] = observer }
    return true
}
