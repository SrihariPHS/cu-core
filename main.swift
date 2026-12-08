// cu-core: fast computer use for agents on macOS.
//
// One long-lived daemon keeps the Accessibility channel warm and answers on a
// Unix socket. It speaks MCP (JSON-RPC) directly, so `cu mcp` is a ~1 ms pipe,
// plus a tab-separated line protocol for the `cu` CLI. See DESIGN.md.
import AppKit
import ApplicationServices
import Foundation
import Vision
import Darwin

// MARK: - Small helpers

struct CUError: Error, CustomStringConvertible {
    let description: String
    init(_ message: String) { description = message }
}

func json(_ object: Any) -> String {
    let data = (try? JSONSerialization.data(withJSONObject: object)) ?? Data("{}".utf8)
    return String(decoding: data, as: UTF8.self)
}

func attr(_ element: AXUIElement, _ name: String) -> AnyObject? {
    var value: CFTypeRef?
    return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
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
    if let pid = Int32(query) { return NSRunningApplication(processIdentifier: pid) }
    // Same name again (the common case): ~0 ms instead of a ~15 ms pid scan.
    if let cached = appCache[query], !cached.isTerminated { return cached }
    let apps = liveApps()
    let q = query.lowercased()
    let found = apps.first { $0.bundleIdentifier?.lowercased() == q }
        ?? apps.first { ($0.localizedName ?? "").lowercased() == q }
        ?? apps.first { $0.bundleURL?.deletingPathExtension().lastPathComponent.lowercased() == q }  // "Visual Studio Code" -> Code
        ?? apps.first { $0.activationPolicy == .regular && ($0.localizedName ?? "").lowercased().contains(q) }
    appCache[query] = found
    return found
}

func appFor(_ args: [String: Any]) throws -> NSRunningApplication {
    let name = args["app"] as? String ?? ""
    guard !name.isEmpty, let app = runningApp(name) else { throw CUError("no running app matching \"\(name)\" (see apps)") }
    return app
}

func frame(_ element: AXUIElement) -> CGRect? {
    guard let p = attr(element, kAXPositionAttribute), let s = attr(element, kAXSizeAttribute) else { return nil }
    var point = CGPoint.zero, size = CGSize.zero
    AXValueGetValue(p as! AXValue, .cgPoint, &point)
    AXValueGetValue(s as! AXValue, .cgSize, &size)
    return CGRect(origin: point, size: size)
}

// MARK: - Snapshot

/// What an id points at: an AX element, or a screen point from text recognition.
enum Target { case element(AXUIElement), point(CGPoint) }

final class Snapshot {
    var lines: [String] = []        // printed lines, with ids
    var keys: [String] = []         // same lines without ids, for diffing
    var targets: [String: Target] = [:]
    var hidden = 0                  // elements past maxLines
    var partial = false             // app too slow to read in time
    var busy = false                // a spinner / indeterminate progress bar is showing
}

var latest: [pid_t: Snapshot] = [:]
var manualAXDone = Set<pid_t>()
// Stable ids: an element that looks the same as in the last read keeps its id,
// so an agent can keep acting on ids it already has after the screen changes.
var lastIds: [pid_t: [String: [String]]] = [:]   // key -> ids (by occurrence) in the last read
var nextId: [pid_t: Int] = [:]

let skipRoles: Set<String> = ["ScrollBar", "ValueIndicator", "MenuBar", "Splitter", "GrowArea", "Ruler", "RulerMarker"]
let layoutRoles: Set<String> = ["Group", "SplitGroup", "ScrollArea", "LayoutArea", "LayoutItem", "Unknown", "Image", "Matte", "Toolbar", "Window", "Column", "Grid"]
let actionable: Set<String> = [
    "Button", "TextField", "TextArea", "CheckBox", "RadioButton", "PopUpButton", "MenuButton", "MenuItem", "Link",
    "Tab", "Slider", "ComboBox", "SearchField", "Row", "Cell", "Incrementor", "DisclosureTriangle", "ColorWell",
    "DateField", "TimeField", "Stepper", "SegmentedControl", "Switch", "Toggle", "Heading",
]
let names: [String] = [
    kAXRoleAttribute, kAXSubroleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute,
    kAXPlaceholderValueAttribute, kAXFocusedAttribute, kAXEnabledAttribute, kAXChildrenAttribute,
    kAXMinValueAttribute, kAXMaxValueAttribute, kAXSelectedAttribute,
]

func text(_ value: AnyObject?) -> String {
    switch value {
    case let s as String: return s
    case let n as NSNumber: return n.stringValue
    default: return ""
    }
}

func clip(_ s: String, _ n: Int = 160) -> String {
    let flat = s.replacingOccurrences(of: "\n", with: "⏎")
    return flat.count > n ? String(flat.prefix(n)) + "…" : flat
}

/// Electron and Chromium apps ship "<Name> Framework.framework" (Electron Framework, Google Chrome Framework...).
func isChromium(_ pid: pid_t) -> Bool {
    guard let url = NSRunningApplication(processIdentifier: pid)?.bundleURL?.appendingPathComponent("Contents/Frameworks"),
          let items = try? FileManager.default.contentsOfDirectory(atPath: url.path) else { return false }
    return items.contains { $0.hasSuffix(" Framework.framework") }
}

let maxLines = 300

func snapshot(_ pid: pid_t, all: Bool = false) -> Snapshot {
    let snap = Snapshot()
    let app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 0.5)
    if !manualAXDone.contains(pid) {
        manualAXDone.insert(pid)
        if isChromium(pid) {
            // Chromium/Electron build their web tree only when asked, and a
            // moment later (the set call itself reports an error but works).
            for name in ["AXManualAccessibility", "AXEnhancedUserInterface"] {
                AXUIElementSetAttributeValue(app, name as CFString, kCFBooleanTrue)
            }
            Thread.sleep(forTimeInterval: 0.3)
        }
    }
    let deadline = CACurrentMediaTime() + 2.0
    var visited = 0
    var lastLabel = ""
    let previous = lastIds[pid] ?? [:]
    let focusedElement = attr(app, kAXFocusedUIElementAttribute)
    var seen: [String: Int] = [:]
    var current: [String: [String]] = [:]
    var counter = nextId[pid] ?? 0

    func emit(_ key: String, _ target: Target) {
        if snap.targets.count >= 4000 { snap.hidden += 1; return }
        let n = seen[key, default: 0]
        seen[key] = n + 1
        let id: String
        if let old = previous[key], n < old.count { id = old[n] } else { counter += 1; id = "e\(counter)" }
        current[key, default: []].append(id)
        snap.targets[id] = target
        snap.lines.append("\(id) \(key)")
        snap.keys.append(key)
    }
    func note(_ line: String) { snap.lines.append(line); snap.keys.append(line) }

    func walk(_ element: AXUIElement, depth: Int, cell: String) {
        visited += 1
        if depth > 48 || visited > 6000 { return }
        // A busy app (open save panel, beachball) answers each call slowly: stop on time, every visit.
        if CACurrentMediaTime() > deadline { snap.partial = true; return }
        var raw: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(element, names as CFArray, AXCopyMultipleAttributeOptions(rawValue: 0), &raw) == .success,
              let v = raw as? [AnyObject], v.count == names.count else { return }
        let role = text(v[0]).replacingOccurrences(of: "AX", with: "")
        if skipRoles.contains(role) { return }
        if role == "BusyIndicator" || (role == "ProgressIndicator" && text(v[4]).isEmpty) { snap.busy = true }
        let subrole = text(v[1]).replacingOccurrences(of: "AX", with: "")
        let label = [text(v[2]), text(v[3]), text(v[5])].first { !$0.isEmpty } ?? ""
        var value = text(v[4])
        if value == label { value = "" }
        let children = (v[8] as? [AXUIElement]) ?? []

        let shownRole = subrole == "Switch" || subrole == "SearchField" ? subrole : role
        let interesting = role != "Window" && (actionable.contains(role) || !label.isEmpty || !value.isEmpty)
        let duplicateText = !actionable.contains(role) && (label.isEmpty ? value : label) == lastLabel
        if interesting && !(layoutRoles.contains(role) && label.isEmpty && value.isEmpty) && !duplicateText && role != "Row" {
            var key = shownRole + cell
            if !label.isEmpty { key += " \"\(clip(label))\"" }
            if !value.isEmpty { key += " = \"\(clip(value, 300))\"" }
            if role == "Slider" || role == "Incrementor" || role == "Stepper" {
                let lo = text(v[9]), hi = text(v[10])
                if !lo.isEmpty || !hi.isEmpty { key += " [\(lo)..\(hi)]" }
            }
            if (v[6] as? Bool) == true || (focusedElement.map { CFEqual($0, element) } ?? false) {
                key += " *focused"
                // Show a text selection: it is otherwise invisible, and agents need it to verify select/replace.
                if let r = attr(element, kAXSelectedTextRangeAttribute) {
                    var range = CFRange()
                    if AXValueGetValue(r as! AXValue, .cfRange, &range), range.length > 0 { key += " (selected \(range.length) chars)" }
                }
            }
            if (v[11] as? Bool) == true { key += " *selected" }
            if (v[7] as? Bool) == false { key += " (disabled)" }
            emit(key, .element(element))
            lastLabel = label.isEmpty ? value : label
        }
        if role == "Table" || role == "Outline" {
            if let header = attr(element, "AXHeader") {
                let titles = ((attr(header as! AXUIElement, kAXChildrenAttribute) as? [AXUIElement]) ?? []).map {
                    (attr($0, kAXTitleAttribute) as? String) ?? (attr($0, kAXDescriptionAttribute) as? String) ?? ""
                }
                if titles.contains(where: { !$0.isEmpty }) { note("# columns: " + titles.enumerated().map { "c\($0.offset + 1) \($0.element)" }.joined(separator: " | ")) }
            }
            var row = 0
            for child in children.prefix(400) {
                guard let cr = attr(child, kAXRoleAttribute) as? String else { continue }
                if cr == "AXRow" {
                    row += 1
                    // Selecting a row is how tables are driven: give the row an id too.
                    if (attr(child, kAXSelectedAttribute) as? Bool) == true { emit("Row[r\(row)] *selected", .element(child)) }
                    for (col, c) in ((attr(child, kAXChildrenAttribute) as? [AXUIElement]) ?? []).prefix(60).enumerated() {
                        walk(c, depth: depth + 2, cell: "[r\(row),c\(col + 1)]")
                    }
                } else if cr != "AXColumn" {
                    walk(child, depth: depth + 1, cell: "")
                }
            }
            return
        }
        for child in children.prefix(300) { walk(child, depth: depth + 1, cell: cell) }
    }

    // Main window first: helper windows (e.g. Writing Tools) must not come first.
    let allWindows = ((attr(app, kAXWindowsAttribute) as? [AXUIElement]) ?? [])
        .sorted { ((attr($0, kAXMainAttribute) as? Bool) == true ? 0 : 1) < ((attr($1, kAXMainAttribute) as? Bool) == true ? 0 : 1) }
    // By default read only the window the user/agent is working in plus any dialogs: far fewer
    // tokens and AX calls than every window. Others are named so the agent can ask for them.
    let focusedWindow = attr(app, kAXFocusedWindowAttribute).map { $0 as! AXUIElement }
    var windows = allWindows
    if !all, allWindows.count > 1 {
        let keep = allWindows.filter { w in
            (focusedWindow.map { CFEqual($0, w) } ?? false) || (attr(w, kAXModalAttribute) as? Bool) == true
                || ["AXDialog", "AXSystemDialog", "AXFloatingWindow"].contains((attr(w, kAXSubroleAttribute) as? String) ?? "")
        }
        if !keep.isEmpty {
            windows = keep
            let others = allWindows.filter { w in !keep.contains { CFEqual($0, w) } }.map { "\"" + clip((attr($0, kAXTitleAttribute) as? String) ?? "", 40) + "\"" }
            if !others.isEmpty { note("# other windows (state all:true to read): " + others.joined(separator: ", ")) }
        }
    }
    for window in windows {
        let title = (attr(window, kAXTitleAttribute) as? String) ?? ""
        let modal = (attr(window, kAXModalAttribute) as? Bool) == true ? " (modal: answer it first)" : ""
        note("# window \"\(clip(title, 80))\"" + modal)
        walk(window, depth: 0, cell: "")
    }
    // Sheets/popovers/menus opened from the app hang off the app, not a window.
    if let focused = attr(app, kAXFocusedUIElementAttribute), windows.isEmpty {
        walk(focused as! AXUIElement, depth: 0, cell: "")
    }
    if windows.isEmpty && snap.lines.isEmpty { note("(no windows)") }
    lastIds[pid] = current
    nextId[pid] = counter
    latest[pid] = snap
    return snap
}

// MARK: - Text recognition fallback (apps that expose no AX tree)

func windowInfo(_ pid: pid_t) -> (id: CGWindowID, bounds: CGRect)? {
    guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else { return nil }
    for w in list where (w[kCGWindowOwnerPID as String] as? pid_t) == pid && (w[kCGWindowLayer as String] as? Int) == 0 {
        guard let id = w[kCGWindowNumber as String] as? CGWindowID,
              let b = w[kCGWindowBounds as String] as? [String: CGFloat] else { continue }
        return (id, CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0))
    }
    return nil
}

func capture(_ windowID: CGWindowID?) throws -> String {
    let path = NSTemporaryDirectory() + "cu-\(UInt32.random(in: 0...UInt32.max)).png"
    // posix_spawn + waitpid: Foundation's Process.waitUntilExit hangs on a GCD thread with no run loop.
    let args = ["screencapture"] + (windowID.map { ["-x", "-o", "-l", "\($0)", path] } ?? ["-x", path])
    var cargs = args.map { strdup($0) } + [nil]
    defer { cargs.forEach { free($0) } }
    var child: pid_t = 0
    guard posix_spawn(&child, "/usr/sbin/screencapture", nil, nil, &cargs, environ) == 0 else { throw CUError("cannot run screencapture") }
    var status: Int32 = 0
    waitpid(child, &status, 0)
    guard FileManager.default.fileExists(atPath: path) else { throw CUError("screen capture failed: grant Screen Recording to CuCore") }
    return path
}

func ocr(_ pid: pid_t, into snap: Snapshot) throws {
    guard let win = windowInfo(pid) else { throw CUError("no on-screen window to read") }
    let path = try capture(win.id)
    defer { try? FileManager.default.removeItem(atPath: path) }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(url: URL(fileURLWithPath: path)).perform([request])
    snap.lines.append("# text recognized on screen (click ids to press at that spot)")
    snap.keys.append("# ocr")
    for obs in request.results ?? [] {
        guard let s = obs.topCandidates(1).first?.string else { continue }
        let b = obs.boundingBox  // normalized, origin bottom-left
        let point = CGPoint(x: win.bounds.minX + b.midX * win.bounds.width, y: win.bounds.minY + (1 - b.midY) * win.bounds.height)
        let id = "t\(snap.targets.count + 1)"  // t = text spot, clicked by position
        snap.targets[id] = .point(point)
        snap.lines.append("\(id) Text \"\(clip(s))\"")
        snap.keys.append("Text \"\(clip(s))\"")
    }
}

// MARK: - Menus

func menuChildren(_ element: AXUIElement) -> [AXUIElement] {
    let kids = (attr(element, kAXChildrenAttribute) as? [AXUIElement]) ?? []
    // A menu bar item / menu item with a submenu holds one AXMenu whose children are the items.
    if kids.count == 1, (attr(kids[0], kAXRoleAttribute) as? String) == "AXMenu" {
        return (attr(kids[0], kAXChildrenAttribute) as? [AXUIElement]) ?? []
    }
    return kids
}

func shortcut(_ item: AXUIElement) -> String {
    guard let char = attr(item, "AXMenuItemCmdChar") as? String, !char.isEmpty else { return "" }
    let mods = (attr(item, "AXMenuItemCmdModifiers") as? Int) ?? 0
    var s = ""
    if mods & 4 != 0 { s += "ctrl+" }
    if mods & 2 != 0 { s += "alt+" }
    if mods & 1 != 0 { s += "shift+" }
    if mods & 8 == 0 { s += "cmd+" }
    return s + char.lowercased()
}

func resolveMenu(_ pid: pid_t, _ path: String) throws -> AXUIElement {
    let app = AXUIElementCreateApplication(pid)
    guard let bar = attr(app, kAXMenuBarAttribute) else { throw CUError("app has no menu bar") }
    var node = bar as! AXUIElement
    for part in path.split(separator: ">").map({ $0.trimmingCharacters(in: .whitespaces).lowercased() }) where !part.isEmpty {
        let items = menuChildren(node)
        let titles = items.map { ((attr($0, kAXTitleAttribute) as? String) ?? "").lowercased() }
        guard let i = titles.firstIndex(of: part) ?? titles.firstIndex(where: { $0.hasPrefix(part) }) ?? titles.firstIndex(where: { $0.contains(part) }) else {
            throw CUError("no menu item \"\(part)\"; have: \(titles.filter { !$0.isEmpty }.prefix(30).joined(separator: ", "))")
        }
        node = items[i]
    }
    return node
}

func listMenu(_ pid: pid_t, _ path: String) throws -> String {
    let node = try resolveMenu(pid, path)
    var out: [String] = []
    for item in menuChildren(node) {
        let title = (attr(item, kAXTitleAttribute) as? String) ?? ""
        if title.isEmpty { continue }
        var line = title
        let key = shortcut(item)
        if !key.isEmpty { line += "  (\(key))" }
        if (attr(item, kAXEnabledAttribute) as? Bool) == false { line += " (disabled)" }
        if !menuChildren(item).isEmpty && (attr(item, kAXRoleAttribute) as? String) == "AXMenuItem" { line += " >" }
        out.append(line)
    }
    return out.joined(separator: "\n")
}

// MARK: - Input (never the global stream unless the app is in front)

let keyCodes: [String: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14,
    "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27,
    "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36, "enter": 36, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
    "delete": 51, "backspace": 51, "escape": 53, "esc": 53, "f5": 96, "f6": 97, "f7": 98, "f3": 99, "f8": 100, "f9": 101,
    "f11": 103, "f10": 109, "f12": 111, "home": 115, "pageup": 116, "forwarddelete": 117, "f4": 118, "end": 119,
    "f2": 120, "pagedown": 121, "f1": 122, "left": 123, "right": 124, "down": 125, "up": 126,
]

func isFront(_ pid: pid_t) -> Bool { NSWorkspace.shared.frontmostApplication?.processIdentifier == pid }

/// All synthetic input is addressed to the target app's process only, never the global HID
/// stream: it works with the app in the background and never touches the user's mouse or keyboard.
func post(_ event: CGEvent?, _ pid: pid_t, window: CGWindowID? = nil) {
    guard let event else { return }
    if let window {
        // Route mouse events to that window even though it is not under the real pointer.
        event.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(window))
        event.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(window))
    }
    event.postToPid(pid)
    postedEvents = true
}

/// Posted events are delivered asynchronously while AX calls run at once; before the next
/// step, let the app drain them so steps always happen in the order given.
var postedEvents = false
func syncEvents() {
    if postedEvents { Thread.sleep(forTimeInterval: 0.03); postedEvents = false }
}

func parseCombo(_ combo: String) -> (flags: CGEventFlags, key: String) {
    var flags: CGEventFlags = []
    var keyName = ""
    for part in combo.lowercased().split(separator: "+").map(String.init) {
        switch part {
        case "cmd", "command", "super_l": flags.insert(.maskCommand)
        case "shift", "shift_l": flags.insert(.maskShift)
        case "alt", "opt", "option", "alt_l": flags.insert(.maskAlternate)
        case "ctrl", "control", "control_l": flags.insert(.maskControl)
        case "fn": flags.insert(.maskSecondaryFn)
        default: keyName = part
        }
    }
    return (flags, keyName)
}

/// The app's own menu item for a shortcut (cmd+s -> File > Save), found by walking its menu bar.
func menuItemFor(_ combo: String, _ pid: pid_t) -> AXUIElement? {
    let (flags, key) = parseCombo(combo)
    guard flags.contains(.maskCommand) || flags.contains(.maskControl), key.count == 1 else { return nil }
    var want = flags.contains(.maskCommand) ? 0 : 8
    if flags.contains(.maskShift) { want |= 1 }
    if flags.contains(.maskAlternate) { want |= 2 }
    if flags.contains(.maskControl) { want |= 4 }
    let app = AXUIElementCreateApplication(pid)
    guard let bar = attr(app, kAXMenuBarAttribute) else { return nil }
    var found: AXUIElement?
    func scan(_ node: AXUIElement, _ depth: Int) {
        if found != nil || depth > 4 { return }
        for item in menuChildren(node) {
            if let ch = attr(item, "AXMenuItemCmdChar") as? String, ch.lowercased() == key,
               ((attr(item, "AXMenuItemCmdModifiers") as? Int) ?? 0) == want {
                found = item; return
            }
            scan(item, depth + 1)
        }
    }
    scan(bar as! AXUIElement, 0)
    return found
}

func pressKey(_ combo: String, _ pid: pid_t) throws {
    let (flags, keyName) = parseCombo(combo)
    // 1. A menu shortcut: press the menu item itself (works in the background, any app).
    if let item = menuItemFor(combo, pid), AXUIElementPerformAction(item, kAXPressAction as CFString) == .success { return }
    // 2. Return/Escape on the focused element: its own confirm/cancel action.
    if flags.isEmpty, let focused = attr(AXUIElementCreateApplication(pid), kAXFocusedUIElementAttribute) {
        let action: String? = ["return": "AXConfirm", "enter": "AXConfirm", "escape": "AXCancel", "esc": "AXCancel"][keyName]
        if let action {
            var names: CFArray?
            AXUIElementCopyActionNames(focused as! AXUIElement, &names)
            if ((names as? [String]) ?? []).contains(action),
               AXUIElementPerformAction(focused as! AXUIElement, action as CFString) == .success { return }
        }
    }
    // 3. Otherwise a key event addressed to the app's process.
    guard let code = keyCodes[keyName] else { throw CUError("unknown key \"\(keyName)\"") }
    let chars: String? = ["return": "\r", "enter": "\r", "tab": "\t", "space": " ", "escape": "\u{1b}", "esc": "\u{1b}",
                          "delete": "\u{7f}", "backspace": "\u{7f}"][keyName] ?? (keyName.count == 1 ? keyName : nil)
    postKey(code, flags, pid, chars: chars)
}

let textRoles: Set<String> = ["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"]

var preferKeyEvents = false  // set while an act runs with the app's window key: real keystrokes then work

func typeText(_ string: String, _ pid: pid_t) {
    if preferKeyEvents { return typeKeys(string, pid) }
    // Text fields: insert at the caret through accessibility. Instant, any length, background-safe,
    // and the user's keyboard is never involved.
    if let f = attr(AXUIElementCreateApplication(pid), kAXFocusedUIElementAttribute) {
        let focused = f as! AXUIElement
        var settable = DarwinBoolean(false)
        if textRoles.contains((attr(focused, kAXRoleAttribute) as? String) ?? ""),
           AXUIElementIsAttributeSettable(focused, kAXSelectedTextAttribute as CFString, &settable) == .success, settable.boolValue,
           AXUIElementSetAttributeValue(focused, kAXSelectedTextAttribute as CFString, string as CFString) == .success {
            return
        }
    }
    typeKeys(string, pid)
}

/// Keystrokes addressed to the app's process (apps see real typing: SwiftUI bindings, autocomplete...).
func typeKeys(_ string: String, _ pid: pid_t) {
    for ch in string {
        let s = String(ch)
        if s == "\n" { postKey(36, [], pid, chars: "\r"); continue }
        postKey(0, [], pid, chars: s)
    }
}

/// A key event stamped with the app's focused window number (as AppKit's own events are), sent to the
/// app's process only: AppKit then delivers it to that window even while the app is in the background.
func postKey(_ code: CGKeyCode, _ flags: CGEventFlags, _ pid: pid_t, chars: String? = nil) {
    let window = Int(focusedWindowID(pid))
    for type in [NSEvent.EventType.keyDown, .keyUp] {
        var mods: NSEvent.ModifierFlags = []
        if flags.contains(.maskCommand) { mods.insert(.command) }
        if flags.contains(.maskShift) { mods.insert(.shift) }
        if flags.contains(.maskAlternate) { mods.insert(.option) }
        if flags.contains(.maskControl) { mods.insert(.control) }
        let c = chars ?? ""
        if let ns = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: mods, timestamp: ProcessInfo.processInfo.systemUptime,
                                     windowNumber: window, context: nil, characters: c, charactersIgnoringModifiers: c,
                                     isARepeat: false, keyCode: UInt16(code)), let cg = ns.cgEvent {
            if chars == nil { cg.flags = flags }
            post(cg, pid)
        }
    }
}

func clickAt(_ point: CGPoint, _ pid: pid_t, count: Int = 1) {
    let src = CGEventSource(stateID: .privateState)
    let window = windowAt(point, pid)
    for n in 1...max(1, count) {
        for type in [CGEventType.leftMouseDown, .leftMouseUp] {
            let e = CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: point, mouseButton: .left)
            e?.setIntegerValueField(.mouseEventClickState, value: Int64(n))
            post(e, pid, window: window)
        }
    }
}

/// The app's on-screen window containing a point (for routing background clicks).
func windowAt(_ point: CGPoint, _ pid: pid_t) -> CGWindowID? {
    guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else { return nil }
    for w in list where (w[kCGWindowOwnerPID as String] as? pid_t) == pid {
        if let b = w[kCGWindowBounds as String] as? [String: CGFloat],
           CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0).contains(point) {
            return w[kCGWindowNumber as String] as? CGWindowID
        }
    }
    return nil
}

// MARK: - act

func target(_ id: Any?, _ pid: pid_t) throws -> Target {
    if let xy = id as? [Any], xy.count == 2, let x = (xy[0] as? NSNumber)?.doubleValue, let y = (xy[1] as? NSNumber)?.doubleValue {
        return .point(CGPoint(x: x, y: y))
    }
    let key = id as? String ?? ""
    if let t = latest[pid]?.targets[key] { return t }
    // Not an id: treat it as a label ("All Clear", "Save"), exact match first, then contains.
    if let snap = latest[pid], !key.isEmpty, key.range(of: #"^[et]\d+$"#, options: .regularExpression) == nil {
        let quoted = "\"\(key)\""
        // Prefer controls over text that merely mentions the label (a note titled "New Note" vs the New Note button).
        func control(_ l: String) -> Bool { let r = l.split(separator: " ").dropFirst().first.map(String.init) ?? ""; return actionable.contains(r.components(separatedBy: "[").first ?? r) && !r.hasPrefix("Row") && !r.hasPrefix("Cell") }
        let candidates = snap.lines.filter { $0.contains(quoted) && !$0.hasPrefix("#") }
        let hit = candidates.first(where: control) ?? candidates.first
            ?? snap.lines.first { $0.lowercased().contains(key.lowercased()) && !$0.hasPrefix("#") }
        if let hit, let sp = hit.firstIndex(of: " "), let t = snap.targets[String(hit[..<sp])] { return t }
        throw CUError("nothing labelled \"\(key)\": call state")
    }
    throw CUError("unknown id \(key): call state again")
}

func element(_ id: Any?, _ pid: pid_t) throws -> AXUIElement {
    guard case .element(let e) = try target(id, pid) else { throw CUError("\(id ?? "") is a screen spot, not an element") }
    return e
}

func replaceText(_ e: AXUIElement, find: String, with: String, _ pid: pid_t) throws {
    guard let whole = attr(e, kAXValueAttribute) as? String else { throw CUError("element has no text") }
    let range = (whole as NSString).range(of: find)
    guard range.location != NSNotFound else { throw CUError("\"\(clip(find, 60))\" not found in text") }
    var cf = CFRange(location: range.location, length: range.length)
    guard let value = AXValueCreate(.cfRange, &cf) else { throw CUError("bad range") }
    AXUIElementSetAttributeValue(e, kAXFocusedAttribute as CFString, kCFBooleanTrue)
    guard AXUIElementSetAttributeValue(e, kAXSelectedTextRangeAttribute as CFString, value) == .success else {
        throw CUError("text range is not selectable here")
    }
    // Replacing the selection keeps the surrounding formatting; typing is the fallback.
    if AXUIElementSetAttributeValue(e, kAXSelectedTextAttribute as CFString, with as CFString) != .success {
        typeText(with, pid)
    }
}

/// Only for the explicit {focus:true} step: cu-core otherwise never takes the screen.
func bringToFront(_ app: NSRunningApplication) {
    if isFront(app.processIdentifier) { return }
    app.activate()
    let stop = Date().addingTimeInterval(0.5)
    while !isFront(app.processIdentifier) && Date() < stop { Thread.sleep(forTimeInterval: 0.01) }
}

/// A list/table/outline row (or something inside one) is selected the accessibility way, which works
/// in the background; a click is only the fallback.
func selectRow(_ element: AXUIElement) -> Bool {
    var node: AXUIElement? = element
    for _ in 0..<4 {
        guard let n = node else { return false }
        if (attr(n, kAXRoleAttribute) as? String) == "AXRow" {
            return AXUIElementSetAttributeValue(n, kAXSelectedAttribute as CFString, kCFBooleanTrue) == .success
        }
        node = attr(n, kAXParentAttribute).map { $0 as! AXUIElement }
    }
    return false
}

func runStep(_ step: [String: Any], _ app: NSRunningApplication) throws {
    let pid = app.processIdentifier
    defer { syncEvents() }
    if let id = step["click"] {
        switch try target(id, pid) {
        case .point(let p): clickAt(p, pid)
        case .element(let e):
            if AXUIElementPerformAction(e, kAXPressAction as CFString) != .success && !selectRow(e) {
                guard let f = frame(e) else { throw CUError("cannot press or locate \(id)") }
                clickAt(CGPoint(x: f.midX, y: f.midY), pid)
            }
        }
    } else if let id = step["set"] {
        let e = try element(id, pid)
        let v: CFTypeRef = (step["value"] as? NSNumber) ?? ((step["value"] as? String ?? "") as CFString)
        AXUIElementSetAttributeValue(e, kAXFocusedAttribute as CFString, kCFBooleanTrue)  // so a following Return goes here
        let r = AXUIElementSetAttributeValue(e, kAXValueAttribute as CFString, v)
        guard r == .success else { throw CUError("value not settable (\(r.rawValue)); try click + type") }
        // A search field searches when confirmed, as if Return was pressed.
        if (attr(e, kAXSubroleAttribute) as? String) == "AXSearchField" || (attr(e, kAXRoleAttribute) as? String) == "AXSearchField" {
            AXUIElementPerformAction(e, "AXConfirm" as CFString)
        }
    } else if let s = step["type"] as? String {
        typeText(s, pid)
    } else if let k = step["key"] as? String {
        try pressKey(k, pid)
    } else if let id = step["replace"] {
        try replaceText(try element(id, pid), find: step["find"] as? String ?? "", with: step["with"] as? String ?? "", pid)
    } else if let path = step["menu"] as? String {
        let item = try resolveMenu(pid, path)
        let r = AXUIElementPerformAction(item, kAXPressAction as CFString)
        guard r == .success else { throw CUError("menu item did not press (\(r.rawValue))") }
    } else if let id = step["scroll"] {
        let dy = (step["dy"] as? NSNumber)?.int32Value ?? -3
        var point = CGPoint.zero
        switch try target(id, pid) {
        case .point(let p): point = p
        case .element(let e): if let f = frame(e) { point = CGPoint(x: f.midX, y: f.midY) }
        }
        let e = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1, wheel1: dy, wheel2: 0, wheel3: 0)
        e?.location = point
        post(e, pid)
    } else if let ms = (step["wait"] as? NSNumber)?.doubleValue {
        Thread.sleep(forTimeInterval: min(ms, 10000) / 1000)
    } else if step["quit"] != nil {
        let r = AXUIElementPerformAction(try quitItem(pid), kAXPressAction as CFString)
        guard r == .success else { throw CUError("Quit did not press (\(r.rawValue))") }
    } else if step["focus"] != nil {
        bringToFront(app)
    } else if step["move"] != nil || step["size"] != nil {
        let ax = AXUIElementCreateApplication(pid)
        guard let w = attr(ax, kAXFocusedWindowAttribute) ?? (attr(ax, kAXWindowsAttribute) as? [AnyObject])?.first else { throw CUError("no window") }
        let window = w as! AXUIElement
        if let m = step["move"] as? [NSNumber], m.count == 2 {
            var p = CGPoint(x: m[0].doubleValue, y: m[1].doubleValue)
            AXUIElementSetAttributeValue(window, kAXPositionAttribute as CFString, AXValueCreate(.cgPoint, &p)!)
        }
        if let s = step["size"] as? [NSNumber], s.count == 2 {
            var z = CGSize(width: s[0].doubleValue, height: s[1].doubleValue)
            AXUIElementSetAttributeValue(window, kAXSizeAttribute as CFString, AXValueCreate(.cgSize, &z)!)
        }
    } else {
        throw CUError("unknown step \(json(step))")
    }
}

/// Lines that changed between two snapshots, compared without ids.
func diff(_ before: Snapshot, _ after: Snapshot) -> String {
    var old: [String: Int] = [:]
    for k in before.keys { old[k, default: 0] += 1 }
    var added: [String] = []
    for (i, k) in after.keys.enumerated() {
        if let n = old[k], n > 0 { old[k] = n - 1 } else { added.append("+ " + after.lines[i]) }
    }
    let removed = before.keys.filter { k in
        if let n = old[k], n > 0 { old[k] = n - 1; return true }
        return false
    }.map { "- " + $0 }
    if added.isEmpty && removed.isEmpty { return "(no visible change)" }
    if added.count + removed.count > 80 {
        let shown = after.lines.prefix(120)
        let rest = after.lines.count > shown.count ? "\n(+\(after.lines.count - shown.count) more lines: state with find to narrow)" : ""
        return "(large change: new state)\n" + shown.joined(separator: "\n") + rest
    }
    return (removed + added).joined(separator: "\n")
}

/// One line naming what each step acted on, so the agent can verify without cross-referencing ids.
func describe(_ steps: [[String: Any]], _ snap: Snapshot) -> String {
    var byId: [String: String] = [:]
    for line in snap.lines { if let sp = line.firstIndex(of: " ") { byId[String(line[..<sp])] = String(line[line.index(after: sp)...]) } }
    func name(_ id: Any?) -> String {
        if let s = id as? String { return byId[s].map { String($0.prefix(60)) } ?? s }
        if let xy = id as? [NSNumber] { return "[" + xy.map { "\(Int($0.doubleValue))" }.joined(separator: ",") + "]" }
        return "\(id ?? "")"
    }
    let parts: [String] = steps.map { st in
        if let id = st["click"] { return "click " + name(id) }
        if let id = st["set"] { return "set " + name(id) }
        if let id = st["replace"] { return "replace in " + name(id) }
        if let t = st["type"] as? String { return "type \"" + clip(t, 40) + "\"" }
        if let k = st["key"] as? String { return "key " + k }
        if let m = st["menu"] as? String { return "menu " + m }
        return st.keys.sorted().joined(separator: ",")
    }
    if parts.count > 6 { return "did: \(parts.count) steps (\(parts.prefix(2).joined(separator: "; ")); ... \(parts.last!))\n" }
    return "did: " + parts.joined(separator: "; ") + "\n"
}

/// Wait until the app has finished reacting, then read it once (waits out spinners up to 4 s).
func settle(_ pid: pid_t) -> Snapshot {
    if watch(pid) {
        let start = CACurrentMediaTime()
        while CACurrentMediaTime() - start < 0.4 {
            Thread.sleep(forTimeInterval: 0.01)
            let now = CACurrentMediaTime()
            if now - start > 0.01 && now - lastChange(pid) > 0.025 { break }
        }
        var snap = snapshot(pid)
        let spin = CACurrentMediaTime()
        while snap.busy && CACurrentMediaTime() - spin < 4 {
            Thread.sleep(forTimeInterval: 0.15)
            snap = snapshot(pid)
        }
        return snap
    }
    // No notifications: re-read until two reads agree, max ~300 ms.
    var prev = snapshot(pid)
    let stop = Date().addingTimeInterval(0.3)
    while Date() < stop {
        Thread.sleep(forTimeInterval: 0.015)
        let next = snapshot(pid)
        if next.keys == prev.keys { return next }
        prev = next
    }
    return prev
}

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

func moveKeyFocus(from: pid_t, to: pid_t) {
    record(from, focusedWindowID(from), type: 0x0d, focus: 0x02)
    let w = focusedWindowID(to)
    record(to, w, type: 0x0d, focus: 0x01)
    record(to, w, type: 0x01, focus: 0)
    record(to, w, type: 0x02, focus: 0)
}

/// Run a step with the app's window key but the user's app still in front; then hand key focus back.
func withKeyWindow(_ app: NSRunningApplication, _ body: () throws -> Void) throws {
    guard postRecord != nil, let user = NSWorkspace.shared.frontmostApplication, user.processIdentifier != app.processIdentifier else {
        return try body()
    }
    moveKeyFocus(from: user.processIdentifier, to: app.processIdentifier)
    Thread.sleep(forTimeInterval: 0.02)
    preferKeyEvents = true
    defer { preferKeyEvents = false; moveKeyFocus(from: app.processIdentifier, to: user.processIdentifier) }
    try body()
}

func act(_ args: [String: Any]) throws -> String {
    let app = try appFor(args)
    let pid = app.processIdentifier
    let steps: [[String: Any]]
    if let list = args["steps"] as? [[String: Any]] {
        steps = list
    } else if let s = args["steps"] as? String, let data = s.data(using: .utf8),
              let list = (try? JSONSerialization.jsonObject(with: data)) as? [[String: Any]] {
        steps = list
    } else {
        throw CUError("steps must be a list like [{\"click\":\"e3\"}]")
    }
    let returnState = (args["return_state"] as? Bool) ?? true
    let before = latest[pid] ?? snapshot(pid)
    var failure = ""
    // Keys, Return, window commands (Save, Select All...) and clicks only reach a window that is key, and
    // macOS gives a key window only to the active app. So the whole act runs with the app's window made key
    // without activating or raising it (SkyLight focus-without-raise): the user's app stays in front and no
    // window moves. cu-core never takes the front by itself; {focus:true} does, if a step asks for it.
    let run = { (body: () throws -> Void) throws in
        if isFront(pid) || steps.allSatisfy({ $0["wait"] != nil }) { try body() } else { try withKeyWindow(app, body) }
    }
    try run {
        for (i, step) in steps.enumerated() {
            do { try runStep(step, app) } catch {
                failure = "step \(i + 1) failed: \(error)\n"
                break
            }
        }
    }
    if !returnState { if failure.isEmpty { return "ok" } else { throw CUError(failure) } }
    let after = settle(pid)
    var change = describe(steps, before) + diff(before, after)
    if change.hasSuffix("(no visible change)") {
        change += steps.contains(where: { $0["key"] != nil || $0["type"] != nil })
            ? " (keys go to the focused element: click the target field first if this was unexpected)"
            : " (if you expected one, the action did not take effect: check the id or try another element; add {focus:true} first only if the app truly needs to be in front)"
    }
    if !failure.isEmpty { throw CUError(failure + change) }
    return change
}

// MARK: - Change notifications (AXObserver on a run-loop thread)

let changeLock = NSLock()
var changedAt: [pid_t: CFTimeInterval] = [:]
var observers: [pid_t: AXObserver] = [:]
var observerLoop: CFRunLoop?

func lastChange(_ pid: pid_t) -> CFTimeInterval {
    changeLock.lock(); defer { changeLock.unlock() }
    return changedAt[pid] ?? 0
}

let onChange: AXObserverCallback = { _, _, _, refcon in
    let pid = pid_t(Int(bitPattern: refcon))
    changeLock.lock(); changedAt[pid] = CACurrentMediaTime(); changeLock.unlock()
}

/// Subscribe to the app's UI-change notifications once. Returns false if the app does not support them.
func watch(_ pid: pid_t) -> Bool {
    if observers[pid] != nil { return true }
    guard let loop = observerLoop else { return false }
    var observer: AXObserver?
    guard AXObserverCreate(pid, onChange, &observer) == .success, let observer else { return false }
    let app = AXUIElementCreateApplication(pid)
    let refcon = UnsafeMutableRawPointer(bitPattern: Int(pid))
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
    observers[pid] = observer
    return true
}

func state(_ args: [String: Any]) throws -> String {
    let app = try appFor(args)
    let pid = app.processIdentifier
    if let path = args["menu"] as? String { return try listMenu(pid, path) }
    guard AXIsProcessTrusted() else {
        throw CUError("cu-core has no Accessibility permission: System Settings > Privacy & Security > Accessibility > enable CuCore")
    }
    let firstLook = !manualAXDone.contains(pid)
    let all = (args["all"] as? Bool) ?? false
    var snap = snapshot(pid, all: all)
    _ = watch(pid)
    func real() -> Int { snap.lines.filter { !$0.hasPrefix("#") }.count }
    if firstLook && isChromium(pid) {
        // Electron/Chromium fill their tree in over the first second or two.
        let stop = Date().addingTimeInterval(2)
        while real() < 8 && Date() < stop { Thread.sleep(forTimeInterval: 0.15); snap = snapshot(pid, all: all) }
    }
    let find = (args["find"] as? String ?? "").lowercased()
    if (args["ocr"] as? Bool) == true || (find.isEmpty && real() < 3) { try? ocr(pid, into: snap) }
    var lines = find.isEmpty ? snap.lines : snap.lines.filter { $0.hasPrefix("# window") || $0.lowercased().contains(find) }
    var more = snap.partial ? "\n(app answered slowly: list may be partial; a dialog or busy app can cause this)" : ""
    if lines.count > maxLines {
        more = "\n(+\(lines.count - maxLines) more lines: pass find to narrow)"
        lines = Array(lines.prefix(maxLines))
    }
    let name = app.localizedName ?? "?"
    let focus = snap.lines.first { $0.hasSuffix("*focused") || $0.contains("*focused ") }.map { "\n# focus: " + $0.replacingOccurrences(of: " *focused", with: "") } ?? ""
    return "\(name) pid=\(pid)\(isFront(pid) ? " front" : "")" + focus + "\n" + lines.joined(separator: "\n") + more
}

// MARK: - Open / quit (LaunchServices and the app's own menu: no Apple Events, so no
// "wants to control <App>" prompts)

func findApp(_ name: String) -> URL? {
    if let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: name) { return url }
    let dirs = ["/Applications", "/System/Applications", "/System/Applications/Utilities", "/Applications/Utilities",
                NSHomeDirectory() + "/Applications"]
    let q = name.lowercased().replacingOccurrences(of: ".app", with: "")
    var prefixHit: URL?
    for dir in dirs {
        for item in (try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? [] where item.hasSuffix(".app") {
            let base = String(item.dropLast(4)).lowercased()
            if base == q { return URL(fileURLWithPath: dir + "/" + item) }
            if prefixHit == nil && base.hasPrefix(q) { prefixHit = URL(fileURLWithPath: dir + "/" + item) }
        }
    }
    return prefixHit
}

func openApp(_ args: [String: Any]) throws -> String {
    let name = args["app"] as? String ?? ""
    if runningApp(name) == nil {
        guard let url = findApp(name) else { throw CUError("no installed app matching \"\(name)\"") }
        let done = DispatchSemaphore(value: 0)
        var failure: Error?
        NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration()) { _, error in
            failure = error
            done.signal()
        }
        _ = done.wait(timeout: .now() + 10)
        if let failure { throw CUError("could not open: \(failure.localizedDescription)") }
        appCache.removeValue(forKey: name)
    }
    // Return the first useful state as soon as a window exists: saves the agent a call.
    let stop = Date().addingTimeInterval(6)
    while Date() < stop {
        if let app = runningApp(name), ((attr(AXUIElementCreateApplication(app.processIdentifier), kAXWindowsAttribute) as? [AnyObject]) ?? []).count > 0 { break }
        Thread.sleep(forTimeInterval: 0.05)
    }
    return try state(args)
}

func quitItem(_ pid: pid_t) throws -> AXUIElement {
    let app = AXUIElementCreateApplication(pid)
    guard let bar = attr(app, kAXMenuBarAttribute) else { throw CUError("app has no menu bar") }
    let top = menuChildren(bar as! AXUIElement)
    guard top.count > 1 else { throw CUError("app menu not found") }
    // Index 0 is the Apple menu, 1 is the app's own menu.
    guard let item = menuChildren(top[1]).first(where: { ((attr($0, kAXTitleAttribute) as? String) ?? "").hasPrefix("Quit") }) else {
        throw CUError("no Quit item")
    }
    return item
}

// MARK: - Dispatch

func apps() -> String {
    liveApps().filter { $0.activationPolicy == .regular }
        .map { "\($0.localizedName ?? "?") [\($0.bundleIdentifier ?? "?")]\($0.isActive ? " front" : "")" }
        .joined(separator: "\n")
}

func screenshot(_ args: [String: Any]) throws -> String {
    if let name = args["app"] as? String, !name.isEmpty {
        let app = try appFor(args)
        guard let win = windowInfo(app.processIdentifier) else { throw CUError("no on-screen window") }
        let path = try capture(win.id)
        return "\(path) origin=\(Int(win.bounds.minX)),\(Int(win.bounds.minY)) size=\(Int(win.bounds.width))x\(Int(win.bounds.height))"
    }
    return try capture(nil)
}

/// Every tool and CLI op lands here. Returns text or throws.
func call(_ tool: String, _ args: [String: Any]) throws -> String {
    switch tool {
    case "ping": return "pong"
    case "apps", "ax.apps": return apps()
    case "state", "ax.state": return try state(args)
    case "act": return try act(args)
    case "screenshot", "shot", "screen.shot": return try screenshot(args)
    case "open": return try openApp(args)
    case "quit": return try act(["app": args["app"] ?? "", "steps": [["quit": true]]])
    // v1 single-action ops, kept for existing scripts.
    case "ax.click":
        guard let pid = latest.first(where: { $0.value.targets[args["id"] as? String ?? ""] != nil })?.key,
              let app = NSRunningApplication(processIdentifier: pid) else { throw CUError("unknown id \(args["id"] ?? ""): call state again") }
        try runStep(["click": args["id"] as Any], app)
        return "pressed"
    case "ax.key":
        guard let app = NSWorkspace.shared.frontmostApplication else { throw CUError("no front app") }
        try pressKey(args["key"] as? String ?? "return", app.processIdentifier)
        return "pressed"
    case "ax.type":
        let app = try appFor(args)
        typeText(args["text"] as? String ?? "", app.processIdentifier)
        return "typed"
    case "window.bounds":
        let app = try appFor(args)
        let ax = AXUIElementCreateApplication(app.processIdentifier)
        guard let w = attr(ax, kAXFocusedWindowAttribute) ?? (attr(ax, kAXWindowsAttribute) as? [AnyObject])?.first,
              let f = frame(w as! AXUIElement) else { throw CUError("no window") }
        return "\(Int(f.minX)),\(Int(f.minY)) \(Int(f.width))x\(Int(f.height))"
    case "window.set":
        let app = try appFor(args)
        var step: [String: Any] = [:]
        if let x = args["x"], let y = args["y"] { step["move"] = [x, y] }
        if let w = args["w"], let h = args["h"] { step["size"] = [w, h] }
        try runStep(step, app)
        return "ok"
    default: throw CUError("unknown tool \(tool)")
    }
}

// MARK: - MCP

let tools: [[String: Any]] = [
    ["name": "apps", "description": "List running apps.", "inputSchema": ["type": "object", "properties": [:]]],
    ["name": "state", "description": "Read an app's UI. One line per element: `id Role \"label\" = \"value\"`; table cells carry [row,col]. Ids stay valid until the next state/act. Use find to filter, menu to list a menu (\"\" = top level, \"Format > Table\"), ocr:true to read on-screen text of apps with no UI tree.",
     "inputSchema": ["type": "object", "required": ["app"], "properties": [
        "app": ["type": "string", "description": "name, bundle id or pid"], "find": ["type": "string"],
        "menu": ["type": "string"], "ocr": ["type": "boolean"], "all": ["type": "boolean"]]]],
    ["name": "act", "description": "Run steps on an app in order, in the background (the user keeps their mouse, keyboard and screen), then return `did:` plus only what changed on screen (+ new line, - gone line); that is your verification, so batch every step you can predict into one act. Steps: {click:id, label or [x,y]}, {set:id,value} (a search field also searches), {type:text} (inserted into the focused field), {key:\"cmd+s\"} (menu shortcuts run the menu item), {replace:id,find,with} (edit text in place), {menu:\"Format > Bold\"}, {scroll:id,dy}, {wait:ms}, {move:[x,y]}, {size:[w,h]}, {quit:true}, {focus:true} (bring to front, only if a step truly needs it).",
     "inputSchema": ["type": "object", "required": ["app", "steps"], "properties": [
        "app": ["type": "string"], "steps": ["type": "array", "items": ["type": "object"]], "return_state": ["type": "boolean"]]]],
    ["name": "screenshot", "description": "PNG of an app's front window (or the whole screen); returns path and window origin.",
     "inputSchema": ["type": "object", "properties": ["app": ["type": "string"]]]],
    ["name": "open", "description": "Open (launch or switch to) an app by name or bundle id and return its state.",
     "inputSchema": ["type": "object", "required": ["app"], "properties": ["app": ["type": "string"]]]],
]

func mcp(_ msg: [String: Any]) -> String? {
    let id = msg["id"]
    let method = msg["method"] as? String ?? ""
    guard id != nil else { return nil }  // notification
    var result: Any = [:] as [String: Any]
    switch method {
    case "initialize":
        let version = (msg["params"] as? [String: Any])?["protocolVersion"] as? String ?? "2025-06-18"
        result = ["protocolVersion": version, "capabilities": ["tools": [:] as [String: Any]],
                  "serverInfo": ["name": "cu-core", "version": "2.0.0"]]
    case "tools/list":
        result = ["tools": tools]
    case "tools/call":
        let params = msg["params"] as? [String: Any] ?? [:]
        let (ok, out) = perform(params["name"] as? String ?? "", params["arguments"] as? [String: Any] ?? [:])
        result = ["content": [["type": "text", "text": out]], "isError": !ok]
    case "ping":
        break
    default:
        return json(["jsonrpc": "2.0", "id": id!, "error": ["code": -32601, "message": "unknown method \(method)"]])
    }
    return json(["jsonrpc": "2.0", "id": id!, "result": result])
}

// MARK: - Execution lanes

let engine = DispatchQueue(label: "cu-core.engine")  // AX state is not thread-safe: one lane

func perform(_ tool: String, _ args: [String: Any]) -> (Bool, String) {
    // No AX involved: answer at once even while the engine is busy with a slow app.
    if tool == "ping" { return (true, "pong") }
    if tool == "apps" || tool == "ax.apps" { return (true, apps()) }
    let done = DispatchSemaphore(value: 0)
    var outcome: (Bool, String) = (false, "timed out")
    engine.async {
        do { outcome = (true, try call(tool, args)) } catch { outcome = (false, "\(error)") }
        done.signal()
    }
    let limit: Double = tool == "act" ? 30 : 10
    if done.wait(timeout: .now() + limit) == .timedOut { return (false, "timed out after \(Int(limit)) s (native call still running)") }
    return outcome
}

/// Legacy line protocol: `op\targ\targ`.
func legacy(_ line: String) -> String {
    let p = line.split(separator: "\t", omittingEmptySubsequences: false).map(String.init)
    let op = p[0]
    let rest = Array(p.dropFirst())
    var args: [String: Any] = [:]
    switch op {
    case "state", "ax.state": args["app"] = rest.first ?? ""; if rest.count > 1 { args["find"] = rest[1] }
    case "menu": args = ["app": rest.first ?? "", "menu": rest.count > 1 ? rest[1] : ""]
    case "act": args = ["app": rest.first ?? "", "steps": rest.dropFirst().joined(separator: "\t")]
    case "ax.click": args["id"] = rest.first ?? ""
    case "ax.key": args["key"] = rest.first ?? "return"
    case "ax.type": args = ["app": rest.first ?? "", "text": rest.dropFirst().joined(separator: " ")]
    case "shot", "screen.shot", "screenshot", "window.bounds", "open", "quit": args["app"] = rest.first ?? ""
    case "window.set":
        args["app"] = rest.first ?? ""
        let nums = rest.dropFirst().flatMap { $0.split(whereSeparator: { $0 == "," || $0 == " " }) }.compactMap { Double($0) }
        if nums.count >= 2 { args["x"] = nums[0]; args["y"] = nums[1] }
        if nums.count >= 4 { args["w"] = nums[2]; args["h"] = nums[3] }
    default: break
    }
    let (ok, out) = perform(op == "menu" ? "state" : op, args)
    return ok ? out : "ERROR: " + out
}

func handle(_ line: String) -> String? {
    guard line.hasPrefix("{") else { return legacy(line).replacingOccurrences(of: "\n", with: "\u{1e}") }
    guard let msg = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any] else {
        return json(["jsonrpc": "2.0", "id": NSNull(), "error": ["code": -32700, "message": "parse error"]])
    }
    return mcp(msg)
}

// MARK: - Socket server

signal(SIGPIPE, SIG_IGN)
let loopReady = DispatchSemaphore(value: 0)
Thread.detachNewThread {
    observerLoop = CFRunLoopGetCurrent()
    loopReady.signal()
    // Keep the loop alive with a port even before any observer is added.
    CFRunLoopAddSource(CFRunLoopGetCurrent(), CFMachPortCreateRunLoopSource(nil, CFMachPortCreate(nil, nil, nil, nil), 0), .defaultMode)
    CFRunLoopRun()
}
loopReady.wait()
let sockPath = ProcessInfo.processInfo.environment["CU_SOCK"] ?? NSHomeDirectory() + "/.cu/core.sock"
try? FileManager.default.createDirectory(atPath: (sockPath as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
unlink(sockPath)
let server = socket(AF_UNIX, SOCK_STREAM, 0)
var addr = sockaddr_un()
addr.sun_family = sa_family_t(AF_UNIX)
_ = withUnsafeMutableBytes(of: &addr.sun_path) { strlcpy($0.baseAddress!.assumingMemoryBound(to: CChar.self), sockPath, $0.count) }
let bound = withUnsafePointer(to: &addr) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(server, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
guard bound == 0, listen(server, 32) == 0 else { FileHandle.standardError.write(Data("cu-core: cannot bind \(sockPath)\n".utf8)); exit(1) }
chmod(sockPath, 0o600)

// Ask once (shows the system prompt naming CuCore when launched as the app).
// Every AX call anywhere gives up after 0.5 s instead of macOS's default 6 s.
AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.5)
_ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)

Thread.detachNewThread {
    while true {
        let client = accept(server, nil, nil)
        if client < 0 { continue }
        Thread.detachNewThread {
            var buffer = [UInt8]()
            var chunk = [UInt8](repeating: 0, count: 65536)
            while true {
                let n = read(client, &chunk, chunk.count)
                if n <= 0 { break }
                buffer.append(contentsOf: chunk[0..<n])
                while let nl = buffer.firstIndex(of: 0x0A) {
                    let line = String(decoding: buffer[..<nl], as: UTF8.self)
                    buffer.removeSubrange(...nl)
                    guard !line.isEmpty, let reply = handle(line) else { continue }
                    var out = Array((reply + "\n").utf8)[...]
                    while !out.isEmpty {
                        let w = out.withUnsafeBytes { write(client, $0.baseAddress, $0.count) }
                        if w <= 0 { break }
                        out = out.dropFirst(w)
                    }
                }
            }
            close(client)
        }
    }
}

// A real (invisible) app event loop: NSWorkspace only refreshes its running-app
// list, and AppleScript only works, when the main loop is an NSApplication's.
NSApplication.shared.setActivationPolicy(.prohibited)
NSApplication.shared.run()
