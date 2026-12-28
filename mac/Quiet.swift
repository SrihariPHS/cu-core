// The user's window stays key and on top while an agent works in an app behind it.
import AppKit
import ApplicationServices
import Foundation
import QuartzCore

/// An app that opens a menu, a drop-down or a drag takes the keyboard for it, even in the background, and its window comes up with it.
/// macOS tells the app in front that it lost the keyboard, and that app's window then stops blinking its caret and drops what is
/// typed. Here that message is kept from it, the keyboard is given back as soon as the menu is there (which stays open and can be
/// used), and the windows go back in their order within a frame or so.
///
/// That the message can be held back, and which one it is, was found by Cua (cua-driver, MIT, github.com/trycua/cua). This is written anew.
final class Quiet {
    private typealias Steal = @convention(c) (Int32, UInt32, UnsafeMutablePointer<Int32>) -> Int32
    private typealias Release = @convention(c) (Int32) -> Int32
    private static func find<T>(_ name: String, _: T.Type) -> T? { dlsym(skyLight, name).map { unsafeBitCast($0, to: T.self) } }
    private let steal = find("SLPSStealKeyFocusReturningID", Steal.self), giveBack = find("SLPSReleaseKeyFocusWithID", Release.self)
    private let connection = find("SLSMainConnectionID", ConnectionFn.self).map { $0() } ?? 0

    private typealias Numbers = @convention(c) (UInt32, UInt32) -> Unmanaged<CFArray>?
    private static let numbers = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGWindowListCreate").map { unsafeBitCast($0, to: Numbers.self) }  // Swift hides this one

    private let lock = NSLock()
    private var working: [pid_t: Int] = [:], leaving: [pid_t: CFTimeInterval] = [:]
    private var taps: [pid_t: CFMachPort] = [:]
    private var user: pid_t = 0
    private var rest: [pid_t: [Place]] = [:]           // how the windows lay before an agent began in that app
    private var ready: [UInt32: AXUIElement] = [:]     // the user's windows, to be raised without looking for them first
    private var since = CFTimeInterval(0)              // when that was first noted
    private var watching: [pid_t: CFTimeInterval] = [:], awake = false, closely = CFTimeInterval(0)
    private var mine: UInt32 = 0        // the window the user works in
    private var calm: Set<UInt32>?      // what lay over it when all was as it should be. Only the thread that looks uses this
    private var looking = CFTimeInterval(0)  // until then, that we take the keyboard ourselves is nobody's business
    private var loop: CFRunLoop?
    private let work = DispatchQueue(label: "quiet", qos: .userInteractive)

    private var deaf = false
    /// This macOS does not have what this needs, or does not allow it: everything still works, only not unnoticed.
    var fails: Bool { steal == nil || giveBack == nil || lock.withLock { deaf } }

    /// An agent is about to do something in `pid`.
    func begin(_ pid: pid_t) {
        guard let front = frontPid(), front != pid, steal != nil, giveBack != nil else { return }
        let now = order()
        lock.lock(); defer { lock.unlock() }
        if user != front { rest = [:]; ready = [:]; user = front }
        // What the app raised before may still lie over the user's window. That is not how the user left it, unless they clicked since.
        if working[pid] == nil {
            let clicked = CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: .leftMouseDown) < CACurrentMediaTime() - since
            if clicked || covered(pid, now).isEmpty { rest[pid] = now; since = CACurrentMediaTime() }
        }
        working[pid, default: 0] += 1; leaving[pid] = nil
        mind(pid, .infinity)
        listen(front); listen(pid)
        mine = now.first { $0.pid == front && $0.layer == 0 && $0.frame.width > 1 && $0.frame.height > 1 }?.id ?? 0
        let above = now.prefix { $0.pid != pid }.filter { $0.layer == 0 }.map(\.pid)
        work.async {
            // The user's app first. To ask an app for its windows takes 15 ms and more: too long once one of them has come up.
            for owner in [front] + Set(above).subtracting([front]) {
                let found = windowList(appElement(owner)).map { (windowID($0), $0) }
                for (_, e) in found { AXUIElementSetMessagingTimeout(e, 0.1) }
                self.lock.withLock { self.ready.merge(found) { _, new in new } }
            }
        }
    }
    /// It is done there. What it set off can still come a moment later.
    func end(_ pid: pid_t) {
        lock.withLock {
            guard let n = working[pid] else { return }
            working[pid] = n > 1 ? n - 1 : nil
            // A question about the changes, a window that opens: what brings a window up can come well after the click.
            if n == 1 { leaving[pid] = CACurrentMediaTime() + 0.6; watching[pid] = CACurrentMediaTime() + 2 }
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.7) { self.stop() }
    }
    private func stop() {
        lock.withLock {
            leaving = leaving.filter { $0.value > CACurrentMediaTime() }
            guard working.isEmpty, leaving.isEmpty else { return }
            for (_, tap) in taps { CFMachPortInvalidate(tap) }
            taps = [:]
        }
    }

    private func listen(_ pid: pid_t) {
        if let tap = taps[pid] { if CFMachPortIsValid(tap) { if !CGEvent.tapIsEnabled(tap: tap) { CGEvent.tapEnable(tap: tap, enable: true) }; return }; taps[pid] = nil }
        guard let tap = CGEvent.tapCreateForPid(pid: pid, place: .headInsertEventTap, options: .defaultTap, eventsOfInterest: 1 << 21, callback: { _, type, e, who in
            quiet.heard(type, e, pid_t(Int(bitPattern: who)))
        }, userInfo: UnsafeMutableRawPointer(bitPattern: Int(pid))), let source = CFMachPortCreateRunLoopSource(nil, tap, 0) else { deaf = kill(pid, 0) == 0; return }
        deaf = false
        taps[pid] = tap
        if loop == nil {
            let ready = DispatchSemaphore(value: 0)
            let t = Thread {
                self.loop = CFRunLoopGetCurrent()
                CFRunLoopAddTimer(self.loop, CFRunLoopTimerCreateWithHandler(nil, .greatestFiniteMagnitude, 0, 0, 0) { _ in }, .commonModes)
                ready.signal(); CFRunLoopRun()
            }
            t.qualityOfService = .userInteractive; t.start(); ready.wait()
        }
        CFRunLoopAddSource(loop, source, .commonModes); CFRunLoopWakeUp(loop)
    }

    /// `who` is told something about the keyboard. Nil keeps it from them.
    private func heard(_ type: CGEventType, _ e: CGEvent, _ who: pid_t) -> Unmanaged<CGEvent>? {
        let pass = Unmanaged.passUnretained(e)
        lock.lock(); defer { lock.unlock() }
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput { if let tap = taps[who] { CGEvent.tapEnable(tap: tap, enable: true) }; return pass }
        guard type.rawValue == 21, e.getIntegerValueField(CGEventField(rawValue: 64)!) == 0x4000 else { return pass }  // "you lost the keyboard"
        let taker = pid_t(truncatingIfNeeded: e.getIntegerValueField(CGEventField(rawValue: 73)!)), now = CACurrentMediaTime()
        if taker == getpid() { return now < looking ? nil : pass }
        guard who == user, working[taker] != nil || leaving[taker].map({ $0 > now }) ?? false else { return pass }
        work.async { self.undo(taker, who) }
        return nil
    }

    private func undo(_ taker: pid_t, _ user: pid_t) {
        guard frontPid() == user else { return }
        keepBehind(taker)
        // Given back before the menu is there, the window it belongs to would come up once more.
        let began = CACurrentMediaTime()
        while CACurrentMediaTime() - began < 0.15 { let now = order(); if now.contains(where: { $0.pid == taker && $0.layer >= 101 }) { restore(taker, now); break }; usleep(1000) }
        returnKeys()
    }

    /// A window comes up when it is clicked, whoever sent the click, and with a menu that it opens or closes. While an agent works in an
    /// app its windows are watched, and go back under what they were under. Called when one is about to come up: then it is looked closely.
    func keepBehind(_ pid: pid_t, for seconds: Double = 0.4) {
        lock.lock(); defer { lock.unlock() }
        guard rest[pid] != nil else { return }
        let now = CACurrentMediaTime()
        closely = max(closely, now + seconds)
        mind(pid, now + seconds)
    }
    private func mind(_ pid: pid_t, _ until: CFTimeInterval) {
        watching[pid] = max(watching[pid] ?? 0, until)
        if awake { return }
        awake = true
        let t = Thread { while let pause = self.look() { usleep(pause) } }
        t.qualityOfService = .userInteractive; t.start()
    }
    /// How long to wait before the next look, in microseconds. Nil when there is nothing to look after any more.
    private func look() -> UInt32? {
        let (all, user, close) = lock.withLock { () -> ([pid_t], pid_t, Bool) in
            let now = CACurrentMediaTime()
            watching = watching.filter { $0.value > now }
            awake = !watching.isEmpty
            return (Array(watching.keys), self.user, closely > now)
        }
        if all.isEmpty { return nil }
        // The user went elsewhere, or to this very app: what lies on top is their own doing now.
        guard frontPid() == user else { lock.withLock { watching = [:]; awake = false }; return nil }
        // The numbers of the windows over the user's are had in a tenth of the time that all there is to say about them takes.
        let over = above(lock.withLock { mine })
        if over != nil, over == calm { return close ? 700 : 8000 }
        let now = order()
        var moved = false
        for pid in all where restore(pid, now) { moved = true }
        calm = moved ? nil : over
        return close || moved ? 700 : 8000
    }

    /// Whoever takes the keyboard gets a number that only they learn, counted up over all. Taking it ourselves gives the next one.
    private func returnKeys() {
        lock.withLock { looking = CACurrentMediaTime() + 0.5 }
        var own: Int32 = 0
        guard let steal, let giveBack, steal(connection, 0xC80, &own) == 0, own != 0 else { return }
        _ = giveBack(own)
        for back in 1...4 where own - Int32(back) > 0 { if giveBack(own - Int32(back)) == 0 { return } }
    }

    private func above(_ window: UInt32) -> Set<UInt32>? {
        guard window != 0, let list = Self.numbers?(CGWindowListOption.optionOnScreenAboveWindow.rawValue, window)?.takeRetainedValue() else { return nil }
        return Set((0..<CFArrayGetCount(list)).map { UInt32(truncatingIfNeeded: Int(bitPattern: CFArrayGetValueAtIndex(list, $0))) })
    }
    private struct Place { let id: UInt32, pid: pid_t, layer: Int, frame: CGRect }
    private func order() -> [Place] {
        (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []).compactMap { w in
            guard let id = w[kCGWindowNumber as String] as? UInt32, let pid = w[kCGWindowOwnerPID as String] as? pid_t, let layer = w[kCGWindowLayer as String] as? Int,
                  let frame = (w[kCGWindowBounds as String] as? NSDictionary).flatMap({ CGRect(dictionaryRepresentation: $0) }) else { return nil }
            return Place(id: id, pid: pid, layer: layer, frame: frame)
        }
    }
    /// What lay over the windows of `pid` before and now lies under one of them, from the top down.
    private func covered(_ pid: pid_t, _ now: [Place]) -> [Place] {
        let ordinary = { (w: Place) in w.layer == 0 && w.frame.width > 1 && w.frame.height > 1 }
        let was = (rest[pid] ?? []).filter(ordinary), now = now.filter(ordinary)
        guard let its = was.firstIndex(where: { $0.pid == pid }), let top = now.firstIndex(where: { $0.pid == pid }) else { return [] }
        let above = Set(now[..<top].map(\.id)), there = Set(now.map(\.id))
        return was[..<its].filter { !above.contains($0.id) && there.contains($0.id) }
    }
    /// They go back on top of it, the lowest first. What the user works in goes there at once, and once more when the others are.
    @discardableResult private func restore(_ pid: pid_t, _ now: [Place]) -> Bool {
        let (under, ready, user) = lock.withLock { (covered(pid, now), self.ready, self.user) }
        let known = under.compactMap { w in ready[w.id].map { (w, $0) } }
        guard let first = known.first(where: { $0.0.pid == user }) ?? known.first else { return false }
        _ = perform(first.1, kAXRaiseAction)
        guard known.count > 1 else { return true }
        for (_, e) in known.reversed() { _ = perform(e, kAXRaiseAction) }
        return true
    }
}
let quiet = Quiet()
