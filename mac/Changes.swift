// Change notifications: one AXObserver per app on a run-loop thread, so waits end when the app stops changing.
import ApplicationServices
import Foundation
import QuartzCore

let changeLock = NSLock()
var changedAt: [pid_t: CFTimeInterval] = [:]
var observers: [pid_t: AXObserver] = [:]
private var subscribing = Set<pid_t>()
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

/// Subscribe to the app's UI-change notifications once. Returns false if the app does not support them.
func watch(_ pid: pid_t) -> Bool {
    // A busy app takes its time over this, so it is asked without holding up the agents in other apps.
    let (known, mine) = sharedLock.withLock { observers[pid] != nil ? (true, false) : (false, subscribing.insert(pid).inserted) }
    guard mine else { return known }
    defer { sharedLock.withLock { _ = subscribing.remove(pid) } }
    guard let loop = observerLoop else { return false }
    var observer: AXObserver?
    guard AXObserverCreate(pid, onChange, &observer) == .success, let observer else { return false }
    let app = AXUIElementCreateApplication(pid)
    let refcon = Unmanaged.passRetained(Watched(pid)).toOpaque()
    var any = false
    for n in [kAXValueChangedNotification, kAXUIElementDestroyedNotification, kAXCreatedNotification,
              kAXFocusedUIElementChangedNotification, kAXTitleChangedNotification, kAXSelectedChildrenChangedNotification,
              kAXSelectedTextChangedNotification, kAXLayoutChangedNotification, kAXWindowCreatedNotification,
              kAXSelectedRowsChangedNotification, kAXRowCountChangedNotification, kAXMenuOpenedNotification] {
        if AXObserverAddNotification(observer, app, n as CFString, refcon) == .success { any = true }
    }
    guard any else { return false }
    CFRunLoopAddSource(loop, AXObserverGetRunLoopSource(observer), .defaultMode)
    CFRunLoopWakeUp(loop)
    sharedLock.withLock { observers[pid] = observer }
    return true
}
