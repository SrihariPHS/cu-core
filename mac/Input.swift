// Synthetic input. Everything is addressed to the target app's process, never the global HID stream,
// so it works with the app in the background and never touches the user's mouse or keyboard.
import AppKit
import ApplicationServices
import Foundation
import QuartzCore

let keyCodes: [String: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14,
    "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27,
    "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36, "enter": 36, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "delete": 51, "backspace": 51, "escape": 53, "esc": 53, "f5": 96, "f6": 97, "f7": 98, "f3": 99, "f8": 100, "f9": 101,
    "f11": 103, "f10": 109, "f12": 111, "home": 115, "pageup": 116, "forwarddelete": 117, "f4": 118, "end": 119,
    "f2": 120, "pagedown": 121, "f1": 122, "left": 123, "right": 124, "down": 125, "up": 126,
]

/// Posted events are delivered asynchronously while AX calls run at once; before the next
/// step, let the app drain them so steps always happen in the order given.
func syncEvents() {
    let s = Session.current
    // Counted from the last one: what was waited for since then need not be waited for again.
    if s.postedEvents { nap(s.postedAt + 0.03 - CACurrentMediaTime()); s.postedEvents = false }
}

/// An app that was just given the keys takes 20 ms to note it. Only what needs the keys waits for that.
func keysReady() { let s = Session.current; if s.keysAt > 0 { nap(s.keysAt - CACurrentMediaTime()); s.keysAt = 0 } }

func post(_ event: CGEvent?, _ pid: pid_t) {
    guard let event else { return }
    keysReady()
    event.postToPid(pid)
    Session.current.postedEvents = true
    Session.current.postedAt = CACurrentMediaTime()
}

typealias SetWindowLocationFn = @convention(c) (CGEvent, CGPoint) -> Void
let setWindowLocation = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGEventSetWindowLocation").map { unsafeBitCast($0, to: SetWindowLocationFn.self) }

/// Post a mouse event to one window of a background app. AppKit drops a mouse event sent to a process unless it
/// carries both the window's number (field 51) and a position inside that window; with both, it is delivered as usual.
func postMouse(_ event: CGEvent?, _ p: CGPoint, _ pid: pid_t, _ window: AppWindow?) {
    guard let event else { return }
    event.location = p
    if let window {
        event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(window.id))
        event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(window.id))
        event.setIntegerValueField(CGEventField(rawValue: 51)!, value: Int64(window.id))
        setWindowLocation?(event, CGPoint(x: p.x - window.bounds.minX, y: p.y - window.bounds.minY))
    }
    post(event, pid)
}

func parseCombo(_ combo: String) -> (flags: CGEventFlags, key: String) {
    var flags: CGEventFlags = []
    var keyName = ""
    if combo.count == 1, let c = combo.first, let key = keyOf(c) { return ([], key) }
    if combo.count > 1, combo.hasSuffix("++") { return parseCombo(combo.dropLast() + "plus") }  // cmd++
    for part in combo.lowercased().split(separator: "+").map(String.init) {
        switch part {
        case "cmd", "command", "super_l": flags.insert(.maskCommand)
        case "shift", "shift_l": flags.insert(.maskShift)
        case "alt", "opt", "option", "alt_l": flags.insert(.maskAlternate)
        case "ctrl", "control", "control_l": flags.insert(.maskControl)
        case "fn": flags.insert(.maskSecondaryFn)
        case "arrowleft", "arrowright", "arrowup", "arrowdown": keyName = String(part.dropFirst(5))
        case "pgup", "page_up": keyName = "pageup"
        case "pgdn", "pgdown", "page_down": keyName = "pagedown"
        case "del": keyName = "delete"
        case "plus": keyName = "="; flags.insert(.maskShift)
        default: keyName = part.count == 1 ? keyOf(part.first!) ?? part : part
        }
    }
    return (flags, keyName)
}

/// The key a character is typed with that has a name of its own, however it was written.
func keyOf(_ c: Character) -> String? { c.isNewline || c == "⏎" ? "return" : c == "\t" ? "tab" : c == " " ? "space" : nil }

let namedCharacters = ["return": "\r", "enter": "\r", "tab": "\t", "space": " ", "escape": "\u{1b}", "esc": "\u{1b}",
                       "delete": "\u{7f}", "backspace": "\u{7f}"]

typealias ConnectionFn = @convention(c) () -> Int32
typealias WindowOwnerFn = @convention(c) (Int32, UInt32, UnsafeMutablePointer<Int32>) -> Int32
typealias ConnectionPIDFn = @convention(c) (Int32, UnsafeMutablePointer<pid_t>) -> Int32
private let serverConnection = dlsym(skyLight, "SLSMainConnectionID").map { unsafeBitCast($0, to: ConnectionFn.self) }
private let windowOwner = dlsym(skyLight, "SLSGetWindowOwner").map { unsafeBitCast($0, to: WindowOwnerFn.self) }
private let connectionPID = dlsym(skyLight, "SLSConnectionGetPID").map { unsafeBitCast($0, to: ConnectionPIDFn.self) }

/// The process and window that really draw `e`, when that is not its app.
func foreignOwner(_ e: AXUIElement, _ pid: pid_t) -> (pid: pid_t, window: UInt32)? {
    var window: UInt32 = 0, connection: Int32 = 0, owner: pid_t = 0
    guard axGetWindow?(e, &window) == 0, window != 0, let serverConnection, let windowOwner, let connectionPID,
          windowOwner(serverConnection(), window, &connection) == 0, connectionPID(connection, &owner) == 0, owner > 0, owner != pid else { return nil }
    return (owner, window)
}

/// Where keys for this app must go: the process and window of its focused element. Open and Save panels of
/// sandboxed apps are drawn by a separate system process; accessibility hides that, and keys sent to the app
/// itself never reach them, so ask the window server who really owns the window.
func keyTarget(_ pid: pid_t) -> (pid: pid_t, window: UInt32) {
    // No focused window or a nameless helper one (Finder renaming a file): number 0 lets the app use its key window.
    let window = attrElement(appElement(pid), kAXFocusedWindowAttribute)
    if window.map(isOverlay) ?? true { return (pid, 0) }
    guard let focused = focusedElement(pid) else { return (pid, workingWindowID(pid)) }
    if let hit = foreignOwner(focused, pid) { return hit }
    // A sheet on top of the panel ("Go to folder") does not say which window it is in: ask its neighbours, then the panel under it.
    var node = attrElement(focused, kAXParentAttribute)
    for _ in 0..<60 {
        guard let n = node, !["Window", "Application"].contains(roleOf(n)) else { break }
        if roleOf(n) == "Sheet" {
            for child in attrList(n, kAXChildrenAttribute).prefix(12) { if let hit = foreignOwner(child, pid) { return hit } }
        }
        node = attrElement(n, kAXParentAttribute)
    }
    return (pid, workingWindowID(pid))
}

/// Answers with the menu command behind the shortcut when that is greyed out: the app then most likely ignored the key.
@discardableResult
func pressKey(_ combo: String, _ pid: pid_t, keys: Bool, command: ((AXUIElement) -> Void)? = nil) throws -> String? {
    if combo.count == 1, keyOf(combo.first!) == nil { typeKeys(combo, pid); return nil }  // a character, exactly as written ("+", "A")
    let (flags, keyName) = parseCombo(combo)
    // Ctrl+End and cmd+End mean the end of the text everywhere else; on a Mac that is cmd+down, and End only scrolls.
    if keyName == "end" || keyName == "home", !flags.isDisjoint(with: [.maskCommand, .maskControl]), let f = focusedElement(pid), textRoles.contains(roleOf(f)) {
        return try pressKey((flags.contains(.maskShift) ? "shift+" : "") + "cmd+" + (keyName == "end" ? "down" : "up"), pid, keys: keys, command: command)
    }
    // 1. A menu shortcut: press the menu item itself (works in the background, any app).
    //    Not while a system panel has the keys: cmd+shift+g there means "go to folder", not the app's Find Previous.
    let to = keyTarget(pid)
    // With an Open or Save panel up, a new document, another save or a close can only be meant for the app. The first is the menu's
    // to give; after the others, what is typed next would end up in whatever that panel belongs to.
    let new = flags == .maskCommand && keyName == "n"
    if to.pid != pid, !new, flags == .maskCommand, ["o", "s", "p", "t", "w", "q"].contains(keyName) {
        throw CUError("an Open or Save panel is open in this window and has the keys, so \(combo) would not reach the app; nothing was pressed. Answer the panel or cancel it first, or go to another window with {window:\"title\"}")
    }
    var greyed: String?
    // A page tells the menu late that there is something to select, so whether it is selected is seen in the box itself.
    let box = flags == .maskCommand && keyName == "a" ? focusedElement(pid).flatMap { textRoles.contains(roleOf($0)) && attrString($0, kAXValueAttribute)?.isEmpty == false ? $0 : nil } : nil
    func selected(_ e: AXUIElement) -> Bool {
        for i in 0..<30 { if i > 0 { nap(0.01) }; if attrString(e, kAXSelectedTextAttribute)?.isEmpty == false { return true } }
        return false
    }
    defer {
        if let box, !selected(box) {
            var all = CFRange(location: 0, length: ((attrString(box, kAXValueAttribute) ?? "") as NSString).length)
            _ = setAttr(box, kAXSelectedTextRangeAttribute, AXValueCreate(.cfRange, &all)!)
        }
    }
    if to.pid == pid || new, let item = menuItemFor(combo, pid) {
        command?(item)
        if try pressMenuItem({ menuItemFor(combo, pid) }) { return nil }
        if (attr(item, kAXEnabledAttribute) as? Bool) == false, box == nil { greyed = attrString(item, kAXTitleAttribute) }
    }
    // 2. When key events cannot reach the app: the focused element's own confirm/cancel action. Only then,
    //    because confirming a field ends its editing without pressing the dialog's default button as Return does.
    if !keys, flags.isEmpty, let action = ["return": "AXConfirm", "enter": "AXConfirm", "escape": "AXCancel", "esc": "AXCancel"][keyName],
       let focused = focusedElement(pid), actions(focused).contains(action), perform(focused, action) { return nil }
    // 3. Otherwise a key event addressed to the app's process.
    guard let code = keyCodes[keyName] else { throw CUError("unknown key \"\(keyName)\"") }
    postKey(code, flags, to, chars: namedCharacters[keyName] ?? (keyName.count == 1 ? (flags.contains(.maskShift) ? keyName.uppercased() : keyName) : nil))
    return greyed
}

let textRoles: Set<String> = ["TextField", "TextArea", "ComboBox", "SearchField"]

/// Insert at the caret through accessibility: instant, any length, no keystrokes.
func insertText(_ string: String, into e: AXUIElement) -> Bool {
    var settable = DarwinBoolean(false)
    return textRoles.contains(roleOf(e))
        && AXUIElementIsAttributeSettable(e, kAXSelectedTextAttribute as CFString, &settable) == .success && settable.boolValue
        && write(e, kAXSelectedTextAttribute, string)
}

/// Put text into a control through accessibility. An app takes note that a document has changed when it is done with an event,
/// and this is none: closed before the next one, the document is gone without a question. So an event that means nothing follows.
func write(_ e: AXUIElement, _ attribute: String, _ string: String) -> Bool {
    guard setAttr(e, attribute, string as CFString) else { return false }
    var pid: pid_t = 0
    if AXUIElementGetPid(e, &pid) == .success {
        memory(pid).wroteAt = CACurrentMediaTime()
        // Not through `post`: no step has to wait for this one.
        NSEvent.otherEvent(with: .applicationDefined, location: .zero, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: 0, context: nil, subtype: 0, data1: 0, data2: 0)?.cgEvent?.postToPid(pid)
    }
    return true
}

/// Type at the caret. Fields get real keystrokes when the app can receive them (search and autocomplete need
/// to see typing). Documents and long texts are inserted instead: exact, with no autocorrect or capitalizing.
func typeText(_ string: String, _ pid: pid_t, keys: Bool) {
    if let f = caretBox(pid), !keys || string.count > 200 || (roleOf(f) == "TextArea" && !isChromium(pid)) {
        // The same text over itself changes nothing, and some apps take a moment: neither is a reason to type it again.
        let before = textNow(f), picked = attrString(f, kAXSelectedTextAttribute)
        if insertText(string, into: f) {
            if picked == string { return }
            for i in 0..<12 { if i > 0 { nap(0.02) }; if textNow(f) != before { return } }
        } else if textNow(f) != before { return }  // too busy to say yes, and it did it
    }
    typeKeys(string, pid)
}

/// Keys are on their way for a while, and a press through accessibility would overtake them. So watch them arrive: until the field
/// has got as much longer as it should, or has stopped changing (it may leave letters out), or shows nothing of them at all.
private func arrived(_ string: String, in field: AXUIElement, after before: String, replacing picked: Int) {
    let want = (before as NSString).length - picked + (string as NSString).length, began = CACurrentMediaTime()
    var last = before, since = began, nudged = 0.0, pid: pid_t = 0
    AXUIElementGetPid(field, &pid)
    while CACurrentMediaTime() - began < 4 {
        let asked = CACurrentMediaTime()
        guard let now = textNow(field) else { return }
        since += CACurrentMediaTime() - asked  // an app that is busy answers late, and has not got to the keys yet either
        if now != last { last = now; since = CACurrentMediaTime() }
        if CACurrentMediaTime() - nudged > 0.04 { nudged = CACurrentMediaTime(); nudge(pid, field) }
        if now != before, (now as NSString).length >= want { return }
        // What was chosen, and is gone now, is not always told: all of the new text is there, and was not before.
        if now != before, CACurrentMediaTime() - since > 0.05, !string.isEmpty, now.contains(string), !before.contains(string) { return }
        if CACurrentMediaTime() - since > (now == before ? 0.6 : 1) { return }
        nap(0.01)
    }
}

func typeKeys(_ string: String, _ pid: pid_t) {
    let to = keyTarget(pid), field = caretBox(pid).flatMap { textRoles.contains(roleOf($0)) ? $0 : nil }
    let before = field.flatMap(textNow), picked = field.flatMap { attrString($0, kAXSelectedTextAttribute) } ?? ""
    defer { if let field, let before, !string.contains(where: \.isNewline) || roleOf(field) == "TextArea" { arrived(string, in: field, after: before, replacing: (picked as NSString).length) } }
    for (i, ch) in string.enumerated() {
        if ch.isNewline { postKey(36, [], to, chars: "\r") }
        else if ch == "\t" { postKey(48, [], to, chars: "\t") }
        else { postKey(0, [], to, chars: String(ch)) }
        if i % 40 == 39 { nap(0.004) }  // let the app's event queue drain
    }
}

/// A key event stamped with the app's focused window number (as AppKit's own events are), sent to the
/// app's process only: AppKit then delivers it to that window even while the app is in the background.
func postKey(_ code: CGKeyCode, _ flags: CGEventFlags, _ to: (pid: pid_t, window: UInt32), chars: String? = nil) {
    for type in [NSEvent.EventType.keyDown, .keyUp] {
        var mods: NSEvent.ModifierFlags = []
        if flags.contains(.maskCommand) { mods.insert(.command) }
        if flags.contains(.maskShift) { mods.insert(.shift) }
        if flags.contains(.maskAlternate) { mods.insert(.option) }
        if flags.contains(.maskControl) { mods.insert(.control) }
        let c = chars ?? ""
        if let ns = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: mods, timestamp: ProcessInfo.processInfo.systemUptime,
                                     windowNumber: Int(to.window), context: nil, characters: c, charactersIgnoringModifiers: c,
                                     isARepeat: false, keyCode: UInt16(code)), let cg = ns.cgEvent {
            if !flags.isEmpty { cg.flags = flags }
            // An event made from a sign of more than one unit, such as an emoji, forgets it.
            if c.utf16.count > 1 { let units = Array(c.utf16); cg.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units) }
            post(cg, to.pid)
        }
    }
}

private var mouseEventNumber: Int64 = 1000
private func mouse(_ type: CGEventType, _ p: CGPoint, _ pid: pid_t, _ window: AppWindow?, button: CGMouseButton = .left, clicks: Int = 0, flags: CGEventFlags = []) {
    let e = CGEvent(mouseEventSource: CGEventSource(stateID: .privateState), mouseType: type, mouseCursorPosition: p, mouseButton: button)
    e?.setIntegerValueField(.mouseEventClickState, value: Int64(clicks))
    if type == .leftMouseDown || type == .leftMouseDragged || type == .rightMouseDown { e?.setDoubleValueField(.mouseEventPressure, value: 1) }
    let number = sharedLock.withLock { mouseEventNumber += type == .leftMouseDown || type == .rightMouseDown ? 1 : 0; return mouseEventNumber }
    e?.setIntegerValueField(.mouseEventNumber, value: number)  // a drag and its release carry the press's number
    e?.flags = flags
    postMouse(e, p, pid, window)
}

/// Wait for a pause in the person's typing. macOS brings its record of the last key press up to date only now and then,
/// so one look can call someone who is mid-word quiet for a second: the pause has to hold while we watch.
/// False if there was none in time. `sure`: quiet for this long needs no watching.
func typingPause(within limit: Double, sure: Double) -> Bool {
    let stop = CACurrentMediaTime() + limit
    var calm: CFTimeInterval?
    while true {
        let quiet = CGEventSource.secondsSinceLastEventType(.hidSystemState, eventType: .keyDown), now = CACurrentMediaTime()
        if quiet > sure { return true }
        if quiet < 0.6 { calm = nil } else if let since = calm { if now - since > 0.7 { return true } } else { calm = now }
        if now > stop { return false }
        nap(0.03)
    }
}

/// Work behind leaves a person's typing alone, with one exception: an open menu takes the whole keyboard, whoever
/// opened it. UserKeys sends what they type meanwhile where it belongs. Where it cannot, because they are in this very app or
/// somebody asks for a password, open a menu only in a pause.
func beforeMenu(_ pid: pid_t) throws {
    if !isFront(pid), userKeys.guarding { return userKeys.menuComes() }
    if !typingPause(within: 8, sure: 3) { throw CUError("the user is typing, and opening a menu now would take their keys: try again in a moment") }
}

/// `unraised`: with cmd held as the button goes down, no window comes up. Only for what does not care, such as a slider.
func clickAt(_ p: CGPoint, _ pid: pid_t, _ window: AppWindow?, right: Bool = false, count: Int = 1, flags: CGEventFlags = [], unraised: Bool = false) {
    let press = unraised && !isFront(pid) ? flags.union(.maskCommand) : flags
    quiet.keepBehind(pid)
    mouse(.mouseMoved, p, pid, window)
    for n in 1...max(1, count) {
        mouse(right ? .rightMouseDown : .leftMouseDown, p, pid, window, button: right ? .right : .left, clicks: n, flags: press)
        mouse(right ? .rightMouseUp : .leftMouseUp, p, pid, window, button: right ? .right : .left, clicks: n, flags: flags)
    }
}

func hoverAt(_ p: CGPoint, _ pid: pid_t, _ window: AppWindow?) { mouse(.mouseMoved, p, pid, window) }

/// Press, move, release. Apps start a drag only after real movement, and drop targets need time to react.
/// A row, a file or a card is carried by the system from then on, and in a window behind the others that ends at once: macOS sees that no
/// button is really down, and drops where the next mouse event says. If there is none waiting, it takes the place of the real
/// pointer, and what is carried slides back. So for what is `carried` the end of the way is said over and over from the first
/// movement on. Anything else, a slider or a line that is drawn, is taken there in small steps.
/// (That such a drag can be dropped from behind at all was found by Cua: cua-driver, MIT.)
func dragMouse(_ a: CGPoint, _ b: CGPoint, _ pid: pid_t, _ window: AppWindow?, flags: CGEventFlags = [], carried: Bool) {
    let number = sharedLock.withLock { mouseEventNumber += 1; return mouseEventNumber }
    func send(_ type: CGEventType, _ p: CGPoint) {
        guard let e = CGEvent(mouseEventSource: CGEventSource(stateID: .privateState), mouseType: type, mouseCursorPosition: p, mouseButton: .left) else { return }
        if type != .mouseMoved { e.setIntegerValueField(.mouseEventClickState, value: 1) }
        if type != .mouseMoved, type != .leftMouseUp { e.setDoubleValueField(.mouseEventPressure, value: 1) }
        e.setIntegerValueField(.mouseEventNumber, value: number)
        e.setIntegerValueField(CGEventField(rawValue: 58)!, value: number)  // all of one movement
        e.flags = flags
        postMouse(e, p, pid, window)
    }
    let before = pictures(pid)
    func carrying() -> Bool { !pictures(pid).isSubset(of: before) }
    /// Until it is dropped, and for `atLeast` so long.
    func stay(atLeast: Double) {
        let began = CACurrentMediaTime()
        var on = carrying()
        while case let gone = CACurrentMediaTime() - began, gone < atLeast || on && gone < 1.5 {
            send(.leftMouseDragged, b)
            usleep(2000)
            let now = carrying()
            if on, !now { return }
            on = now
        }
    }
    quiet.keepBehind(pid, for: 2)
    send(.mouseMoved, a); nap(0.01)
    send(.leftMouseDown, a); nap(0.03)
    let way = hypot(b.x - a.x, b.y - a.y)
    if carried, way > 8 {
        send(.leftMouseDragged, CGPoint(x: a.x + (b.x - a.x) * 6 / way, y: a.y + (b.y - a.y) * 6 / way))
        stay(atLeast: 0.12)
    } else {
        let steps = 12
        for i in 1...steps {
            let t = CGFloat(i) / CGFloat(steps)
            send(.leftMouseDragged, CGPoint(x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t)); nap(0.008)
            if i % 4 == 0, carrying() { stay(atLeast: 0); break }
        }
        nap(0.04)
    }
    send(.leftMouseUp, b)
}

/// The pictures of what the system carries out of this app just now.
private func pictures(_ pid: pid_t) -> Set<UInt32> {
    Set((CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? [])
        .filter { ($0[kCGWindowOwnerPID as String] as? pid_t) == pid && ($0[kCGWindowLayer as String] as? Int) == Int(CGWindowLevelForKey(.draggingWindow)) }
        .compactMap { $0[kCGWindowNumber as String] as? UInt32 })
}

/// Two processes of one app: a browser's pages belong to helpers.
private func sameApp(_ a: pid_t, _ b: pid_t) -> Bool {
    func top(_ p: pid_t) -> String? { NSRunningApplication(processIdentifier: p)?.bundleURL?.path.components(separatedBy: ".app/").first.map { $0.hasSuffix(".app") ? $0 : $0 + ".app" } }
    guard let x = top(a), let y = top(b) else { return false }
    return x == y
}

/// Whose window the pointer would touch at `p`, if not this app's, or not `window` of it. Asked of the screen and not of the order of windows: some of
/// those are invisible, and Stage Manager lies over the edge of the screen unseen.
func cover(at p: CGPoint, _ pid: pid_t, _ window: CGWindowID? = nil) -> pid_t? {
    var hit: AXUIElement?, owner: pid_t = 0
    guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(p.x), Float(p.y), &hit) == .success, let hit else { return nil }
    AXUIElementGetPid(hit, &owner)
    if owner == pid, let window, case let other = windowID(hit), other != 0, other != window { return pid }
    guard owner != 0, owner != pid, NSRunningApplication(processIdentifier: owner)?.bundleIdentifier != "com.apple.WindowManager", !sameApp(owner, pid) else { return nil }
    return owner
}

/// The shortest way for the window `own` at `frame` to go so that none of `points` in it is under a window of `owners`, or under any
/// other that lies over it.
func wayOut(_ points: [CGPoint], _ frame: CGRect, from owners: Set<pid_t>, except own: CGWindowID) -> CGVector? {
    let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []  // from the top down
    let over = list.prefix { $0[kCGWindowNumber as String] as? UInt32 != own }
        .filter { ($0[kCGWindowOwnerPID as String] as? pid_t).map(owners.contains) ?? false || $0[kCGWindowLayer as String] as? Int == 0 && $0[kCGWindowAlpha as String] as? Double != 0 }
        .compactMap { ($0[kCGWindowBounds as String] as? NSDictionary).flatMap { CGRect(dictionaryRepresentation: $0) }?.insetBy(dx: -8, dy: -8) }
    // Accessibility counts from the top of the first screen, AppKit from its bottom.
    guard let top = NSScreen.screens.first?.frame.maxY else { return nil }
    let screens = NSScreen.screens.map { s in CGRect(x: s.visibleFrame.minX, y: top - s.visibleFrame.maxY, width: s.visibleFrame.width, height: s.visibleFrame.height) }
    var ways: [CGVector] = []
    for x in stride(from: -1600.0, through: 1600, by: 40) { for y in stride(from: -1000.0, through: 1000, by: 40) { ways.append(CGVector(dx: x, dy: y)) } }
    return ways.sorted { hypot($0.dx, $0.dy) < hypot($1.dx, $1.dy) }.first { w in
        // Its title bar stays below the menu bar, or the system puts it somewhere else.
        screens.contains { s in frame.minY + w.dy >= s.minY && points.allSatisfy { s.insetBy(dx: 10, dy: 10).contains(CGPoint(x: $0.x + w.dx, y: $0.y + w.dy)) } }
            && points.allSatisfy { p in !over.contains { $0.contains(CGPoint(x: p.x + w.dx, y: p.y + w.dy)) } }
    }
}

/// The same with the real pointer, which is put back afterwards. The system itself carries a card of a web page or a file
/// and follows nothing else. Only for an act that asked for the front.
func dragPointer(_ a: CGPoint, _ b: CGPoint, _ pid: pid_t, flags: CGEventFlags = []) throws {
    // A window that has just come to the front can still be flying in. Its place on screen has to be the one it says, and stay.
    let stop = CACurrentMediaTime() + 1.5
    var still = 0
    while still < 4, CACurrentMediaTime() < stop {
        let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
        let shown = list.filter { ($0[kCGWindowOwnerPID as String] as? pid_t) == pid }.compactMap { ($0[kCGWindowBounds as String] as? NSDictionary).flatMap { CGRect(dictionaryRepresentation: $0) } }
        let real = appWindows(pid).filter { !$0.parked && $0.bounds.contains(a) }.map(\.bounds)
        still = real.contains { r in shown.contains { abs($0.minX - r.minX) < 2 && abs($0.minY - r.minY) < 2 && abs($0.width - r.width) < 2 } } ? still + 1 : 0
        nap(0.05)
    }
    guard isFront(pid) else { throw CUError("the app did not stay in front") }
    for (p, end) in [(a, "from"), (b, "to")] { if let who = cover(at: p, pid) { throw CUError("\(NSRunningApplication(processIdentifier: who)?.localizedName ?? "another window") covers the place to drag \(end)") } }
    let home = CGEvent(source: nil)?.location
    func send(_ type: CGEventType, _ p: CGPoint) {
        let e = CGEvent(mouseEventSource: CGEventSource(stateID: .hidSystemState), mouseType: type, mouseCursorPosition: p, mouseButton: .left)
        e?.flags = flags
        if type != .mouseMoved { e?.setIntegerValueField(.mouseEventClickState, value: 1) }
        e?.post(tap: .cghidEventTap)
    }
    // What is carried by the system (a file, a card on a page) is put on the drag pasteboard once the app has understood that a
    // drag begins, and until then it must not be let go. A slider or a drawing never does that.
    let carried = NSPasteboard(name: .drag), before = carried.changeCount
    send(.mouseMoved, a); nap(0.05)
    send(.leftMouseDown, a); nap(0.12)
    let way = hypot(b.x - a.x, b.y - a.y), begin = CACurrentMediaTime()
    var t: CGFloat = 0, taken = false
    for i in 1...20 {
        t = CGFloat(i) / 20
        send(.leftMouseDragged, CGPoint(x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t)); nap(0.012)
        if !taken, t * way > 12 { while !taken, CACurrentMediaTime() - begin < 0.4 { taken = carried.changeCount != before; if !taken { nap(0.02) } } }
    }
    if ProcessInfo.processInfo.environment["CU_TRACE"] != nil { fputs("drag \(a) -> \(b), carried: \(taken)\n", stderr) }
    nap(0.12)  // the place to drop on has to notice
    send(.leftMouseDragged, b); nap(taken ? 0.25 : 0.05)
    send(.leftMouseUp, b); nap(0.08)
    if let home { CGWarpMouseCursorPosition(home); CGAssociateMouseAndMouseCursorPosition(1) }
}

func scrollAt(_ p: CGPoint, _ pid: pid_t, _ window: AppWindow?, dx: Int32, dy: Int32) {
    let e = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0)
    postMouse(e, p, pid, window)
}
