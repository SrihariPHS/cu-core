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
}

var latest: [pid_t: Snapshot] = [:]
var manualAXDone = Set<pid_t>()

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

func snapshot(_ pid: pid_t, find: String = "") -> Snapshot {
    let snap = Snapshot()
    let app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 1.5)
    if !manualAXDone.contains(pid) {
        manualAXDone.insert(pid)
        if isChromium(pid) {
            // Chromium/Electron build their web tree only when asked, and a
            // moment later (the set call itself reports an error but works).
            for name in ["AXManualAccessibility", "AXEnhancedUserInterface"] {
                AXUIElementSetAttributeValue(app, name as CFString, kCFBooleanTrue)
            }
            Thread.sleep(forTimeInterval: 0.6)
        }
    }
    let deadline = Date().addingTimeInterval(2.5)
    var visited = 0
    var lastLabel = ""
    let needle = find.lowercased()

    func emit(_ key: String, _ target: Target) {
        if !needle.isEmpty && !key.lowercased().contains(needle) { return }
        if snap.targets.count >= maxLines { snap.hidden += 1; return }
        let id = "e\(snap.targets.count + 1)"
        snap.targets[id] = target
        snap.lines.append("\(id) \(key)")
        snap.keys.append(key)
    }

    func walk(_ element: AXUIElement, depth: Int, cell: String) {
        visited += 1
        if depth > 48 || visited > 6000 || (visited & 63 == 0 && Date() > deadline) { return }
        var raw: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(element, names as CFArray, AXCopyMultipleAttributeOptions(rawValue: 0), &raw) == .success,
              let v = raw as? [AnyObject], v.count == names.count else { return }
        let role = text(v[0]).replacingOccurrences(of: "AX", with: "")
        if skipRoles.contains(role) { return }
        let subrole = text(v[1]).replacingOccurrences(of: "AX", with: "")
        let label = [text(v[2]), text(v[3]), text(v[5])].first { !$0.isEmpty } ?? ""
        var value = text(v[4])
        if value == label { value = "" }
        let children = (v[8] as? [AXUIElement]) ?? []

        let shownRole = subrole == "Switch" || subrole == "SearchField" ? subrole : role
        let interesting = role != "Window" && (actionable.contains(role) || !label.isEmpty || !value.isEmpty)
        let duplicateText = role == "StaticText" && (label.isEmpty ? value : label) == lastLabel
        if interesting && !(layoutRoles.contains(role) && label.isEmpty && value.isEmpty) && !duplicateText && role != "Row" {
            var key = shownRole + cell
            if !label.isEmpty { key += " \"\(clip(label))\"" }
            if !value.isEmpty { key += " = \"\(clip(value, 300))\"" }
            if role == "Slider" || role == "Incrementor" || role == "Stepper" {
                let lo = text(v[9]), hi = text(v[10])
                if !lo.isEmpty || !hi.isEmpty { key += " [\(lo)..\(hi)]" }
            }
            if (v[6] as? Bool) == true { key += " *focused" }
            if (v[11] as? Bool) == true { key += " *selected" }
            if (v[7] as? Bool) == false { key += " (disabled)" }
            emit(key, .element(element))
            lastLabel = label.isEmpty ? value : label
        }
        if role == "Table" || role == "Outline" {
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

    let windows = (attr(app, kAXWindowsAttribute) as? [AXUIElement]) ?? []
    for window in windows {
        let title = (attr(window, kAXTitleAttribute) as? String) ?? ""
        snap.lines.append("# window \"\(clip(title, 80))\"")
        snap.keys.append("# window \"\(clip(title, 80))\"")
        walk(window, depth: 0, cell: "")
    }
    // Sheets/popovers/menus opened from the app hang off the app, not a window.
    if let focused = attr(app, kAXFocusedUIElementAttribute), windows.isEmpty {
        walk(focused as! AXUIElement, depth: 0, cell: "")
    }
    if windows.isEmpty && snap.lines.isEmpty {
        snap.lines.append("(no windows)")
        snap.keys.append("(no windows)")
    }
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
        let id = "e\(snap.targets.count + 1)"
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

func post(_ event: CGEvent?, _ pid: pid_t) {
    guard let event else { return }
    // The front app gets real HID events (most reliable); background apps get
    // events addressed to them only, so the user's own typing is never touched.
    if isFront(pid) { event.post(tap: .cghidEventTap) } else { event.postToPid(pid) }
}

func pressKey(_ combo: String, _ pid: pid_t) throws {
    var flags: CGEventFlags = []
    var keyName = ""
    for part in combo.lowercased().split(separator: "+").map(String.init) {
        switch part {
        case "cmd", "command": flags.insert(.maskCommand)
        case "shift": flags.insert(.maskShift)
        case "alt", "opt", "option": flags.insert(.maskAlternate)
        case "ctrl", "control": flags.insert(.maskControl)
        case "fn": flags.insert(.maskSecondaryFn)
        default: keyName = part
        }
    }
    guard let code = keyCodes[keyName] else { throw CUError("unknown key \"\(keyName)\"") }
    let src = CGEventSource(stateID: .privateState)
    for down in [true, false] {
        let e = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: down)
        e?.flags = flags
        post(e, pid)
    }
}

func typeText(_ string: String, _ pid: pid_t) {
    let src = CGEventSource(stateID: .privateState)
    // Chunks of up to 20 UTF-16 units per event: far fewer events than one per character.
    var units = Array(string.utf16)[...]
    while !units.isEmpty {
        var chunk = Array(units.prefix(20))
        units = units.dropFirst(chunk.count)
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: down)
            e?.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: &chunk)
            post(e, pid)
        }
    }
}

func clickAt(_ point: CGPoint, _ pid: pid_t) {
    let src = CGEventSource(stateID: .privateState)
    if isFront(pid) {
        let saved = CGEvent(source: nil)?.location
        for type in [CGEventType.leftMouseDown, .leftMouseUp] {
            CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: point, mouseButton: .left)?.post(tap: .cghidEventTap)
        }
        if let saved { CGWarpMouseCursorPosition(saved) }
    } else {
        for type in [CGEventType.leftMouseDown, .leftMouseUp] {
            CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: point, mouseButton: .left)?.postToPid(pid)
        }
    }
}

// MARK: - act

func target(_ id: Any?, _ pid: pid_t) throws -> Target {
    if let xy = id as? [Any], xy.count == 2, let x = (xy[0] as? NSNumber)?.doubleValue, let y = (xy[1] as? NSNumber)?.doubleValue {
        return .point(CGPoint(x: x, y: y))
    }
    let key = id as? String ?? ""
    guard let t = latest[pid]?.targets[key] else { throw CUError("unknown id \(key): call state again") }
    return t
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

func runStep(_ step: [String: Any], _ app: NSRunningApplication) throws {
    let pid = app.processIdentifier
    if let id = step["click"] {
        switch try target(id, pid) {
        case .point(let p): clickAt(p, pid)
        case .element(let e):
            if AXUIElementPerformAction(e, kAXPressAction as CFString) != .success {
                guard let f = frame(e) else { throw CUError("cannot press or locate \(id)") }
                clickAt(CGPoint(x: f.midX, y: f.midY), pid)
            }
        }
    } else if let id = step["set"] {
        let e = try element(id, pid)
        let v: CFTypeRef = (step["value"] as? NSNumber) ?? ((step["value"] as? String ?? "") as CFString)
        let r = AXUIElementSetAttributeValue(e, kAXValueAttribute as CFString, v)
        guard r == .success else { throw CUError("value not settable (\(r.rawValue)); try click + type") }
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
    } else if step["focus"] != nil {
        app.activate()
        Thread.sleep(forTimeInterval: 0.05)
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
        return "(large change: new state)\n" + after.lines.joined(separator: "\n")
    }
    return (removed + added).joined(separator: "\n")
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
    for (i, step) in steps.enumerated() {
        do { try runStep(step, app) } catch {
            failure = "step \(i + 1) failed: \(error)\n"
            break
        }
    }
    if !returnState { if failure.isEmpty { return "ok" } else { throw CUError(failure) } }
    // Settle: re-read until two reads agree (the app finished reacting), max ~300 ms.
    var prev = snapshot(pid)
    let stop = Date().addingTimeInterval(0.3)
    while Date() < stop {
        Thread.sleep(forTimeInterval: 0.015)
        let next = snapshot(pid)
        if next.keys == prev.keys { prev = next; break }
        prev = next
    }
    if !failure.isEmpty { throw CUError(failure + diff(before, prev)) }
    return diff(before, prev)
}

func state(_ args: [String: Any]) throws -> String {
    let app = try appFor(args)
    let pid = app.processIdentifier
    if let path = args["menu"] as? String { return try listMenu(pid, path) }
    guard AXIsProcessTrusted() else {
        throw CUError("cu-core has no Accessibility permission: System Settings > Privacy & Security > Accessibility > enable CuCore")
    }
    let snap = snapshot(pid, find: args["find"] as? String ?? "")
    let wantOCR = (args["ocr"] as? Bool) ?? false
    let real = snap.lines.filter { !$0.hasPrefix("#") }.count
    if wantOCR || real < 3 { try? ocr(pid, into: snap) }
    let name = app.localizedName ?? "?"
    let more = snap.hidden > 0 ? "\n(+\(snap.hidden) more elements: pass find to narrow)" : ""
    return "\(name) pid=\(pid)\(isFront(pid) ? " front" : "")\n" + snap.lines.joined(separator: "\n") + more
}

// MARK: - Safari (AppleScript; must run on the main thread)

var scriptCache: [String: NSAppleScript] = [:]

func appleScript(_ source: String) throws -> String {
    let script = scriptCache[source] ?? NSAppleScript(source: source)
    guard let script else { throw CUError("could not compile AppleScript") }
    if scriptCache.count > 100 { scriptCache.removeAll() }
    scriptCache[source] = script
    var error: NSDictionary?
    let out = script.executeAndReturnError(&error)
    if let error { throw CUError((error[NSAppleScript.errorMessage] as? String) ?? "AppleScript failed") }
    return out.stringValue ?? ""
}

func quoted(_ s: String) -> String {
    "\"" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
}

func safariJS(_ code: String) throws -> String {
    try appleScript("tell application \"Safari\" to do JavaScript \(quoted(code)) in current tab of front window")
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
    case "safari_js", "js", "safari.js": return try safariJS(args["code"] as? String ?? "")
    case "safari.title": return try safariJS("document.title")
    case "safari.tabs": return try appleScript("tell application \"Safari\" to get URL of every tab of front window")
    case "safari.goto":
        _ = try appleScript("tell application \"Safari\" to set URL of current tab of front window to \(quoted(args["url"] as? String ?? ""))")
        return "ok"
    case "safari.batch":
        let codes = (args["codes"] as? [String]) ?? []
        return try safariJS("JSON.stringify([" + codes.map { "(()=>{try{return \($0)}catch(e){return 'ERROR: '+e}})()" }.joined(separator: ",") + "])")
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
        "menu": ["type": "string"], "ocr": ["type": "boolean"]]]],
    ["name": "act", "description": "Run steps on an app in order, then return only what changed on screen (+ new line, - gone line). Steps: {click:id or [x,y]}, {set:id,value}, {type:text}, {key:\"cmd+shift+t\"}, {replace:id,find,with} (edit text in place), {menu:\"Format > Bold\"}, {scroll:id,dy}, {wait:ms}, {focus:true}, {move:[x,y]}, {size:[w,h]}.",
     "inputSchema": ["type": "object", "required": ["app", "steps"], "properties": [
        "app": ["type": "string"], "steps": ["type": "array", "items": ["type": "object"]], "return_state": ["type": "boolean"]]]],
    ["name": "screenshot", "description": "PNG of an app's front window (or the whole screen); returns path and window origin.",
     "inputSchema": ["type": "object", "properties": ["app": ["type": "string"]]]],
    ["name": "safari_js", "description": "Run JavaScript in Safari's current tab and return the result.",
     "inputSchema": ["type": "object", "required": ["code"], "properties": ["code": ["type": "string"]]]],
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
    let onMain = tool.hasPrefix("safari") || tool == "js"
    let done = DispatchSemaphore(value: 0)
    var outcome: (Bool, String) = (false, "timed out")
    (onMain ? DispatchQueue.main : engine).async {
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
    case "js", "safari.js": args["code"] = rest.joined(separator: "\t")
    case "safari.batch": args["codes"] = rest
    case "safari.goto": args["url"] = rest.joined()
    case "shot", "screen.shot", "screenshot", "window.bounds": args["app"] = rest.first ?? ""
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
