// Small helpers shared by every part of the daemon: errors, AX attribute access, app lookup.
import AppKit
import ApplicationServices
import Foundation
import QuartzCore

struct CUError: Error, CustomStringConvertible {
    let description: String
    /// What came of the step, which says whether it may be done again: see `carryOut`.
    enum Miss { case final, unfound, unopened, several, effect }
    let miss: Miss
    init(_ message: String, _ miss: Miss = .final) { description = message; self.miss = miss }
}

func json(_ object: Any) -> String {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: .withoutEscapingSlashes)) ?? Data("{}".utf8)
    return String(decoding: data, as: UTF8.self)
}

/// An AXUIElement as a dictionary key. Equality is macOS's own notion of "the same element" and costs no IPC.
struct ElementKey: Hashable {
    let element: AXUIElement
    init(_ e: AXUIElement) { element = e }
    static func == (a: ElementKey, b: ElementKey) -> Bool { CFEqual(a.element, b.element) }
    func hash(into h: inout Hasher) { h.combine(CFHash(element)) }
}

func same(_ a: AXUIElement?, _ b: AXUIElement?) -> Bool {
    guard let a, let b else { return false }
    return CFEqual(a, b)
}

func attr(_ element: AXUIElement, _ name: String) -> AnyObject? {
    var value: CFTypeRef?
    return asking(element) { AXUIElementCopyAttributeValue(element, name as CFString, &value) } == .success ? value : nil
}
/// Every question to an app that is asked often goes through here.
func asking(_ element: AXUIElement, _ question: () -> AXError) -> AXError {
    if anySilent, isSilent(element) { return .cannotComplete }
    let asked = CACurrentMediaTime(), r = question()
    if r == .cannotComplete { if CACurrentMediaTime() - asked > 0.4 { noteSilence(element) } } else if anySilent { noteAnswer(element) }
    return r
}

/// An app that is frozen lets every question run into its time limit of half a second, and a step asks dozens. After three in a row
/// it is asked again only every quarter of a second, and all that is asked in between goes without an answer at once.
private nonisolated(unsafe) var silent: [pid_t: (times: Int, last: CFTimeInterval)] = [:]
private nonisolated(unsafe) var anySilent = false
private let silentLock = NSLock()
private func pidOf(_ e: AXUIElement) -> pid_t { var pid: pid_t = 0; AXUIElementGetPid(e, &pid); return pid }
private func isSilent(_ e: AXUIElement) -> Bool { let pid = pidOf(e); return silentLock.withLock { silent[pid].map { $0.times >= 3 && CACurrentMediaTime() - $0.last < 0.25 } ?? false } }
/// Several are asked side by side, and one moment of silence is one silence.
private func noteSilence(_ e: AXUIElement) {
    let pid = pidOf(e), now = CACurrentMediaTime()
    silentLock.withLock { let was = silent[pid]; silent[pid] = was.map { now - $0.last < 0.35 ? ($0.times, now) : ($0.times + 1, now) } ?? (1, now); anySilent = true }
}
/// Has it been silent for so long that it is no longer asked each time?
func isSilent(_ pid: pid_t) -> Bool { anySilent && silentLock.withLock { (silent[pid]?.times ?? 0) >= 3 } }
/// Only what is gone for good, not what a busy app says nothing about.
func isGone(_ e: AXUIElement) -> Bool { var v: CFTypeRef?; return asking(e) { AXUIElementCopyAttributeValue(e, kAXRoleAttribute as CFString, &v) } == .invalidUIElement }
private func noteAnswer(_ e: AXUIElement) { let pid = pidOf(e); silentLock.withLock { silent[pid] = nil; anySilent = !silent.isEmpty } }
func forgetSilence(_ pid: pid_t) { silentLock.withLock { silent[pid] = nil; anySilent = !silent.isEmpty } }
/// Does the app answer at all? One that is only busy is given this long.
func answers(_ pid: pid_t, within seconds: Double) -> Bool {
    let app = appElement(pid), stop = CACurrentMediaTime() + seconds
    while true {
        var value: CFTypeRef?
        // Some apps, games above all, say at once that they cannot: they are not frozen, only without accessibility.
        let asked = CACurrentMediaTime(), r = AXUIElementCopyAttributeValue(app, kAXRoleAttribute as CFString, &value)
        if r != .cannotComplete || CACurrentMediaTime() - asked < 0.4 { if anySilent { noteAnswer(app) }; return true }
        if CACurrentMediaTime() > stop || kill(pid, 0) != 0 { return false }
        nap(0.02)
    }
}

/// Fresh list of GUI apps. NSWorkspace.runningApplications is a cache that a
/// daemon never sees refreshed, so ask the kernel for pids instead.
func liveApps() -> [NSRunningApplication] {
    var pids = [pid_t](repeating: 0, count: 4096)
    let n = proc_listallpids(&pids, Int32(pids.count * MemoryLayout<pid_t>.size))
    return pids.prefix(max(0, Int(n))).compactMap { pid in
        guard pid > 0, let app = NSRunningApplication(processIdentifier: pid), app.bundleIdentifier != nil else { return nil }
        return app
    }
}

var appCache: [String: NSRunningApplication] = [:]

func runningApp(_ query: String) -> NSRunningApplication? {
    if let pid = Int32(query) {
        // On a busy Mac the system can have no answer for a moment about an app that is running.
        for _ in 0..<20 { if let app = NSRunningApplication(processIdentifier: pid) { return app }; if kill(pid, 0) != 0 { break }; nap(0.025) }
        return nil
    }
    sharedLock.lock(); defer { sharedLock.unlock() }
    // Same name again (the common case): ~0 ms instead of a ~15 ms pid scan.
    if let cached = appCache[query], !cached.isTerminated { return cached }
    let apps = liveApps()
    let q = query.lowercased()
    let path = query.hasPrefix("/") ? URL(fileURLWithPath: query).resolvingSymlinksInPath().path : nil
    let ways: [(NSRunningApplication) -> Bool] = path != nil ? [{ $0.bundleURL?.resolvingSymlinksInPath().path == path }] : [
        { $0.bundleIdentifier?.lowercased() == q }, { ($0.localizedName ?? "").lowercased() == q },
        { $0.bundleURL?.deletingPathExtension().lastPathComponent.lowercased() == q },  // "Visual Studio Code" -> Code
        { $0.activationPolicy == .regular && ($0.localizedName ?? "").lowercased().contains(q) }]
    guard let found = ways.lazy.map({ apps.filter($0) }).first(where: { !$0.isEmpty }) else { return nil }
    let best = found.count == 1 ? found[0] : withWindows(found)
    if let best { appCache[query] = best }  // without a window yet, look again next time
    return best ?? found[0]
}

/// The same app can be running more than once, and a copy that some tool started may have no window at all.
private func withWindows(_ apps: [NSRunningApplication]) -> NSRunningApplication? {
    func owners(_ which: CGWindowListOption) -> Set<pid_t> {
        let list = CGWindowListCopyWindowInfo([which, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
        return Set(list.filter { ($0[kCGWindowLayer as String] as? Int) == 0 }.compactMap { $0[kCGWindowOwnerPID as String] as? pid_t })
    }
    let seen = owners(.optionOnScreenOnly)
    if let app = apps.first(where: { seen.contains($0.processIdentifier) }) { return app }
    let any = owners(.optionAll)
    return apps.first { any.contains($0.processIdentifier) }
}

func appFor(_ args: [String: Any]) throws -> NSRunningApplication {
    let name = args["app"] as? String ?? ""
    guard !name.isEmpty, let app = runningApp(name) else {
        throw CUError(!name.isEmpty && findApp(name) != nil ? "\"\(name)\" is not running: call open to start it behind the user's windows" : "no app matching \"\(name)\" (see apps)")
    }
    return app
}

func frame(_ element: AXUIElement) -> CGRect? {
    guard let p = attr(element, kAXPositionAttribute), let s = attr(element, kAXSizeAttribute) else { return nil }
    var point = CGPoint.zero, size = CGSize.zero
    AXValueGetValue(p as! AXValue, .cgPoint, &point)
    AXValueGetValue(s as! AXValue, .cgSize, &size)
    guard [point.x, point.y, size.width, size.height].allSatisfy({ abs($0) < 1e7 }) else { return nil }  // also false for what is no number
    return CGRect(origin: point, size: size)
}

func attrElement(_ element: AXUIElement, _ name: String) -> AXUIElement? {
    guard let v = attr(element, name), CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
    return (v as! AXUIElement)
}

func attrList(_ element: AXUIElement, _ name: String) -> [AXUIElement] { (attr(element, name) as? [AXUIElement]) ?? [] }

/// The app's windows. While they are all on another desktop, as they are when the user has a full-screen app in front, an app
/// lists none, but still says which one is its main one.
func windowList(_ app: AXUIElement) -> [AXUIElement] { orMain(attrList(app, kAXWindowsAttribute), app) }
func orMain(_ listed: [AXUIElement], _ app: AXUIElement) -> [AXUIElement] {
    guard listed.isEmpty else { return listed }
    var out: [AXUIElement] = []
    for name in [kAXMainWindowAttribute, kAXFocusedWindowAttribute] {
        if let w = topWindow(attrElement(app, name)), roleOf(w) == "Window", !out.contains(where: { same($0, w) }) { out.append(w) }
    }
    return out
}

func attrString(_ element: AXUIElement, _ name: String) -> String? { attr(element, name) as? String }
func attrBool(_ element: AXUIElement, _ name: String) -> Bool { (attr(element, name) as? Bool) == true }
/// Still a part of its app. A view that was taken out of its window goes on answering, but hangs on nothing.
func attached(_ e: AXUIElement) -> Bool {
    guard let role = attrString(e, kAXRoleAttribute) else { return false }
    if attrElement(e, kAXWindowAttribute) != nil || ["AXWindow", "AXSheet", "AXApplication", "AXMenuBar"].contains(role) { return true }
    var node = e
    for _ in 0..<60 { guard let up = attrElement(node, kAXParentAttribute) else { return ["Application", "Window", "Sheet", "Drawer"].contains(roleOf(node)) }; node = up }
    return true
}
func roleOf(_ element: AXUIElement) -> String { (attrString(element, kAXRoleAttribute) ?? "").replacingOccurrences(of: "AX", with: "") }
func canSet(_ e: AXUIElement, _ name: String) -> Bool {
    var settable = DarwinBoolean(false)
    return AXUIElementIsAttributeSettable(e, name as CFString, &settable) == .success && settable.boolValue
}
func setAttr(_ element: AXUIElement, _ name: String, _ value: CFTypeRef) -> Bool {
    AXUIElementSetAttributeValue(element, name as CFString, value) == .success
}
func actions(_ element: AXUIElement) -> [String] {
    var names: CFArray?
    _ = asking(element) { AXUIElementCopyActionNames(element, &names) }
    return (names as? [String]) ?? []
}

/// Perform an action. "Cannot complete" means the app took the message but is now busy inside it (a modal
/// dialog or an open menu does exactly this), so it counts as done: repeating it would press twice.
/// Known at once: the list of running apps is brought up to date a little later.
func hasQuit(_ app: NSRunningApplication) -> Bool { app.isTerminated || kill(app.processIdentifier, 0) != 0 && errno == ESRCH }

func perform(_ element: AXUIElement, _ action: String) -> Bool {
    let r = AXUIElementPerformAction(element, action as CFString)
    if r != .success, tracing { fputs("   \(action) on \(roleOf(element)): \(r.rawValue)\n", stderr) }
    if r == .success || r == .cannotComplete { return true }
    // One that was gone before says so (invalid). This one was there, and what it did took it away before it could answer.
    guard r == .failure || r == .attributeUnsupported, action == kAXPressAction else { return false }
    for _ in 0..<25 { if !attached(element) { return true }; usleep(20000) }
    return false
}

func appElement(_ pid: pid_t) -> AXUIElement { AXUIElementCreateApplication(pid) }
func focusedElement(_ pid: pid_t) -> AXUIElement? {
    let app = appElement(pid)
    if let e = attrElement(app, kAXFocusedUIElementAttribute) { return e }
    // An app that is not in front often says nothing about a page it shows. The box on the page knows whether the caret is in it.
    guard let e = caretLock.withLock({ carets[pid] }), attrBool(e, kAXFocusedAttribute) else { return nil }
    let there = topWindow(attrElement(e, kAXWindowAttribute)), here = topWindow(attrElement(app, kAXFocusedWindowAttribute))
    return here == nil || same(there, here) ? e : nil
}
/// The same two for someone who is about to type: an app that is frozen for a moment gives no answer, and that is not an answer.
func patiently(_ e: AXUIElement, _ name: String) -> AnyObject? {
    let stop = CACurrentMediaTime() + 3
    while true {
        var value: CFTypeRef?
        let r = AXUIElementCopyAttributeValue(e, name as CFString, &value)
        if r == .success { return value }
        guard r == .cannotComplete, CACurrentMediaTime() < stop else { return nil }
        usleep(20000)
    }
}
func textNow(_ e: AXUIElement) -> String? { patiently(e, kAXValueAttribute) as? String }
func caretBox(_ pid: pid_t) -> AXUIElement? {
    if let e = focusedElement(pid) { return e }
    _ = patiently(appElement(pid), kAXFocusedUIElementAttribute)
    if let e = caretLock.withLock({ carets[pid] }) { _ = patiently(e, kAXFocusedAttribute) }
    return focusedElement(pid)
}
private let caretLock = NSLock()
private nonisolated(unsafe) var carets: [pid_t: AXUIElement] = [:]
func forgetCaret(_ pid: pid_t) { caretLock.withLock { carets[pid] = nil } }
/// The box that was given the caret last, or was seen to have it.
func caretWent(to e: AXUIElement, _ pid: pid_t) { caretLock.withLock { carets[pid] = e } }

/// What a person would call the element.
func nameOf(_ e: AXUIElement) -> String {
    for a in [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute] { if let s = attrString(e, a), !s.isEmpty { return s } }
    return ""
}
