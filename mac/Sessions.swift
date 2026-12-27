// Several agents at once. Each connection is a session with its own ids, its own idea of what is on screen and
// its own window in each app, so agents never see or disturb each other's work. Only two things are shared and
// so take turns: one app's input (per app), and the front of the screen.
import ApplicationServices
import Foundation
import QuartzCore

final class Session {
    let id: Int
    var name: String
    let queue: DispatchQueue            // calls of one agent run in order; different agents run in parallel
    var memories: [pid_t: AppMemory] = [:]
    var postedEvents = false
    var postedAt = CFTimeInterval(0)
    var keysAt = CFTimeInterval(0)  // when the app that was given the keys has noted it
    var asked = false                  // for the front (foreground:true), so the real pointer may be used
    var screenPixel: CGFloat?          // the last picture was of the whole screen: how many points one of its pixels is
    var toldSeen = false               // that the user may notice this work
    var host: Host?                     // what the program behind this call asked for
    private var stopped = Set<String>(), closed = false, running = ""
    private let guardLock = NSLock()

    init(id: Int, name: String) { self.id = id; self.name = name; queue = DispatchQueue(label: "cu.session.\(id)") }

    func begin(_ request: String) { guardLock.withLock { running = request } }
    func end() { guardLock.withLock { _ = stopped.remove(running); running = "" } }
    func cancel(_ request: String) { guardLock.withLock { _ = stopped.insert(request) } }
    func close() { guardLock.withLock { closed = true } }
    var isCancelled: Bool { guardLock.withLock { closed || stopped.contains(running) } }

    private static let key = "cu.session"
    static let cli = Session(id: 0, name: "cli")  // one-shot `cu` commands share ids between runs
    static var current: Session { (Thread.current.threadDictionary[key] as? Session) ?? cli }
    func use<T>(_ body: () throws -> T) rethrows -> T {
        let before = Thread.current.threadDictionary[Session.key]
        Thread.current.threadDictionary[Session.key] = self
        defer { Thread.current.threadDictionary[Session.key] = before }
        return try body()
    }
}

func memory(_ pid: pid_t) -> AppMemory {
    let session = Session.current
    let life = sharedLock.withLock { lives[pid] ?? 0 }
    if let m = session.memories[pid], m.life == life { return m }
    for old in session.memories.keys where kill(old, 0) != 0 && errno == ESRCH { session.memories[old] = nil; forget(old) }
    let m = AppMemory(life); session.memories[pid] = m
    return m
}
private var lives: [pid_t: Int] = [:]
/// Numbers of apps that have quit are given out again: nothing that is known about this one holds for the next that has it.
func forget(_ pid: pid_t) {
    sharedLock.withLock { lives[pid, default: 0] += 1; chromium[pid] = nil; webSwitch[pid] = nil; presence[pid] = nil; forgetPage(pid); unwatch(pid) }
    forgetSilence(pid); forgetCaret(pid)
}

/// A turn that one session holds at a time.
final class Turn {
    private let condition = NSCondition()
    private var owner: Session?, depth = 0  // its holder may take it again inside: it is free after as many gives
    private var count = 0
    /// Goes up whenever the turn passes to a different session than the one that had it last.
    var handovers: Int { condition.lock(); defer { condition.unlock() }; return count }
    private weak var last: Session?

    /// False if it did not come free in time, or the caller was cancelled while waiting.
    func take(_ session: Session, within seconds: Double) -> Bool {
        condition.lock(); defer { condition.unlock() }
        let stop = Date().addingTimeInterval(seconds)
        while let o = owner, o !== session {
            if session.isCancelled || Date() > stop { return false }
            condition.wait(until: min(stop, Date().addingTimeInterval(0.1)))
        }
        owner = session; depth += 1
        if last !== session { last = session; count += 1 }
        return true
    }

    func give(_ session: Session) {
        condition.lock(); defer { condition.unlock() }
        guard owner === session else { return }
        depth -= 1
        if depth == 0 { owner = nil; condition.broadcast() }
    }
}

let sharedLock = NSRecursiveLock()  // guards the small tables below and the caches in other files
private var appTurns: [pid_t: Turn] = [:]
func appTurn(_ pid: pid_t) -> Turn {
    sharedLock.withLock {
        if let t = appTurns[pid] { return t }
        let t = Turn(); appTurns[pid] = t
        return t
    }
}
let frontTurn = Turn()

// Who worked where recently, so agents can keep out of each other's windows.
private var presence: [pid_t: [Int: (name: String, window: ElementKey?, at: CFTimeInterval)]] = [:]

func notePresence(_ pid: pid_t) {
    let s = Session.current, w = memory(pid).window.map(ElementKey.init)
    sharedLock.withLock { presence[pid, default: [:]][s.id] = (s.name, w, CACurrentMediaTime()) }
}

/// An agent that left is not working anywhere.
func forgetPresence(_ session: Session) {
    sharedLock.withLock { for pid in presence.keys { presence[pid]?[session.id] = nil } }
}

/// A warning when another agent used this app's same window in the last two minutes.
func neighbours(_ pid: pid_t) -> String? {
    let s = Session.current
    guard let mine = memory(pid).window.map(ElementKey.init) else { return nil }
    let others = sharedLock.withLock { (presence[pid] ?? [:]).filter { $0.key != s.id && $0.key != 0 && $0.value.window == mine && CACurrentMediaTime() - $0.value.at < 120 } }
    guard let other = others.first?.value else { return nil }
    return "# another agent (\(other.name)) is working in this same window: open your own with {key:\"cmd+n\"} or {window:\"title\"} if you can"
}
