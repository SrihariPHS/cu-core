// cu-core: a persistent, streamlined computer-use daemon.
//
// Why: the per-call CLIs (safari-use, cliclick, osascript) pay a process
// spawn on every action (~150+ ms). This daemon keeps the channels warm:
// one long-lived process answers JSON lines on a Unix socket, and a tiny
// client pays only a socket round trip.
//
// Surfaces:
//   safari.*  - Safari via NSAppleScript ("do JavaScript", tabs)
//   ax.*      - any app via the Accessibility API (snapshot, click, type, key)
//   screen.*  - screenshots
//
// Protocol: one JSON object per line over ~/.cu/core.sock
//   request  {"id":1,"op":"safari.js","args":{"code":"1+1"}}
//   response {"id":1,"ok":true,"result":"2"}
import Foundation
import ApplicationServices
import AppKit

// MARK: - JSON plumbing

func encode(_ object: Any) -> String {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data("{}".utf8)
    return String(decoding: data, as: UTF8.self)
}

func reply(id: Any?, ok: Bool, result: Any? = nil, error: String? = nil) -> String {
    var out: [String: Any] = ["id": id ?? NSNull(), "ok": ok]
    if let result { out["result"] = result }
    if let error { out["error"] = error }
    return encode(out)
}

// MARK: - Accessibility helpers

func axAttr(_ element: AXUIElement, _ name: String) -> AnyObject? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success else { return nil }
    return value
}

func axString(_ element: AXUIElement, _ name: String) -> String? {
    axAttr(element, name) as? String
}

func axChildren(_ element: AXUIElement) -> [AXUIElement] {
    (axAttr(element, kAXChildrenAttribute) as? [AXUIElement]) ?? []
}

func pidOf(_ bundleOrName: String) -> pid_t? {
    let apps = NSWorkspace.shared.runningApplications
    if let match = apps.first(where: { $0.bundleIdentifier == bundleOrName }) { return match.processIdentifier }
    if let match = apps.first(where: { ($0.localizedName ?? "").lowercased().contains(bundleOrName.lowercased()) }) { return match.processIdentifier }
    return nil
}

/// One snapshot's worth of elements, addressable by stable ids like e12.
final class Snapshot {
    var elements: [String: AXUIElement] = [:]
    var lines: [String] = []
    static var latest: [pid_t: Snapshot] = [:]
    static var byId: [String: (pid: pid_t, element: AXUIElement)] = [:]
    static var nextId = 1
}

func roleName(_ element: AXUIElement) -> String {
    axString(element, kAXRoleAttribute)?.replacingOccurrences(of: "AX", with: "") ?? "?"
}

func labelOf(_ element: AXUIElement) -> String {
    for key in [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXPlaceholderValueAttribute] {
        if let value = axString(element, key), !value.isEmpty { return value }
    }
    return ""
}

/// One IPC for role, label and children instead of four.
func axBatch(_ element: AXUIElement) -> (role: String, label: String, children: [AXUIElement]) {
    let names: [String] = [
        kAXRoleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute, kAXPlaceholderValueAttribute, kAXChildrenAttribute,
    ]
    var values: CFArray?
    let error = AXUIElementCopyMultipleAttributeValues(element, names as CFArray, AXCopyMultipleAttributeOptions(rawValue: 0), &values)
    guard error == .success, let list = values as? [AnyObject], list.count == names.count else {
        return ("?", "", [])
    }
    let text = { (value: AnyObject?) -> String in
        guard let value, !(value is NSNull) else { return "" }
        return (value as? String) ?? ""
    }
    let role = text(list[0]).replacingOccurrences(of: "AX", with: "")
    let label = [text(list[1]), text(list[2]), text(list[3]), text(list[4])].first { !$0.isEmpty } ?? ""
    let children = (list[5] as? [AXUIElement]) ?? []
    return (role, label, children)
}

/// Walk an app's windows and record interactive elements with ids.
func snapshotApp(_ pid: pid_t, maxDepth: Int = 18) -> Snapshot {
    let snap = Snapshot()
    let app = AXUIElementCreateApplication(pid)
    // Never let one unresponsive element stall the whole snapshot.
    AXUIElementSetMessagingTimeout(app, 2.0)
    let deadline = Date().addingTimeInterval(3)
    var counter = 0
    var visited = 0
    func walk(_ element: AXUIElement, depth: Int) {
        visited += 1
        if depth > maxDepth || counter > 700 || visited > 4000 || Date() > deadline { return }
        let (role, label, children) = axBatch(element)
        if role == "WebArea" {
            snap.lines.append(String(repeating: "  ", count: min(depth, 12)) + "(web content: use safari.js)")
            return
        }
        let interactive = ["Button", "TextField", "TextArea", "CheckBox", "RadioButton", "PopUpButton", "MenuItem", "Link", "Tab", "Slider", "ComboBox", "SearchField", "Row", "Cell", "StaticText"].contains(role)
        var line = String(repeating: "  ", count: min(depth, 12)) + role
        if !label.isEmpty { line += " \"\(label.prefix(120))\"" }
        if interactive || !label.isEmpty {
            let id = "e\(Snapshot.nextId)"
            Snapshot.nextId += 1
            snap.elements[id] = element
            Snapshot.byId[id] = (pid, element)
            line = String(repeating: "  ", count: min(depth, 12)) + "[\(id)] " + role
            if !label.isEmpty { line += " \"\(label.prefix(120))\"" }
            counter += 1
        }
        snap.lines.append(line)
        for child in children.prefix(120) { walk(child, depth: depth + 1) }
    }
    for window in (axAttr(app, kAXWindowsAttribute) as? [AXUIElement]) ?? [] { walk(window, depth: 0) }
    Snapshot.latest[pid] = snap
    return snap
}

// MARK: - Safari through AppleScript

// Compiled AppleScripts, keyed by source: compiling is a real cost per call,
// and agent workloads repeat the same scripts (snapshots, evaluate wrappers).
var scriptCache: [String: NSAppleScript] = [:]

func appleScript(_ source: String) throws -> String {
    let script: NSAppleScript
    if let cached = scriptCache[source] {
        script = cached
    } else {
        guard let compiled = NSAppleScript(source: source) else { throw CUError("could not compile AppleScript") }
        if scriptCache.count > 200 { scriptCache.removeAll() }
        scriptCache[source] = compiled
        script = compiled
    }
    var errorInfo: NSDictionary?
    let output = script.executeAndReturnError(&errorInfo)
    if let errorInfo {
        let message = (errorInfo[NSAppleScript.errorMessage] as? String) ?? "AppleScript failed"
        throw CUError(message)
    }
    return output.stringValue ?? ""
}

func appleScriptLiteral(_ text: String) -> String {
    "\"" + text.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
}

func safariJS(_ code: String) throws -> String {
    try appleScript("tell application \"Safari\" to do JavaScript \(appleScriptLiteral(code)) in current tab of front window")
}

// MARK: - Errors

struct CUError: Error, CustomStringConvertible {
    let message: String
    init(_ message: String) { self.message = message }
    var description: String { message }
}

// MARK: - Operations

let scriptLane = DispatchQueue(label: "cu-core.applescript")
let axLane = DispatchQueue(label: "cu-core.ax", attributes: .concurrent)

func run(op: String, args: [String: Any]) throws -> Any {
    switch op {
    case "ping":
        return "pong"
    case "safari.js":
        return try safariJS(args["code"] as? String ?? "")
    case "safari.open":
        let url = args["url"] as? String ?? "about:blank"
        _ = try appleScript("tell application \"Safari\" to make new tab at end of tabs of front window with properties {URL:\(appleScriptLiteral(url))}")
        _ = try appleScript("tell application \"Safari\" to set current tab of front window to last tab of front window")
        return "ok"
    case "safari.goto":
        let url = args["url"] as? String ?? "about:blank"
        _ = try appleScript("tell application \"Safari\" to set URL of current tab of front window to \(appleScriptLiteral(url))")
        return "ok"
    case "safari.batch":
        let codes = (args["codes"] as? [Any])?.compactMap { $0 as? String } ?? []
        let body = codes.map { "(() => { try { return \($0) } catch (e) { return 'ERROR: ' + e } })()" }.joined(separator: ", ")
        return try safariJS("JSON.stringify([\(body)])")
    case "safari.title":
        return try safariJS("document.title")
    case "safari.tabs":
        return try appleScript("tell application \"Safari\" to get URL of every tab of front window")
    case "ax.apps":
        let apps = NSWorkspace.shared.runningApplications.filter { $0.activationPolicy == .regular }
        return apps.map { "\($0.localizedName ?? "?") [\($0.bundleIdentifier ?? "?")] pid=\($0.processIdentifier)" }.joined(separator: "\n")
    case "ax.state":
        guard let pid = pidOf(args["app"] as? String ?? "") else { throw CUError("no running app matching \(args["app"] ?? "")") }
        let snap = snapshotApp(pid)
        return snap.lines.joined(separator: "\n")
    case "ax.click":
        guard let id = args["id"] as? String, let entry = Snapshot.byId[id] else { throw CUError("unknown element id \(args["id"] ?? "")") }
        let result = AXUIElementPerformAction(entry.element, kAXPressAction as CFString)
        if result != .success {
            // Some elements only take focus + a click through their window.
            throw CUError("press failed (\(result.rawValue))")
        }
        return "pressed \(id)"
    case "ax.type":
        guard let pid = pidOf(args["app"] as? String ?? "") else { throw CUError("no running app") }
        let app = AXUIElementCreateApplication(pid)
        guard let focused = axAttr(app, kAXFocusedUIElementAttribute) else { throw CUError("no focused element") }
        let text = args["text"] as? String ?? ""
        let setResult = AXUIElementSetAttributeValue(focused as! AXUIElement, kAXValueAttribute as CFString, text as CFString)
        if setResult == .success { return "set value" }
        // Fall back to typing through the system.
        for ch in text {
            let src = CGEventSource(stateID: .hidSystemState)
            let down = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: true)
            let up = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: false)
            var utf16 = Array(String(ch).utf16)
            down?.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: &utf16)
            up?.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: &utf16)
            down?.post(tap: .cghidEventTap)
            up?.post(tap: .cghidEventTap)
        }
        return "typed"
    case "ax.key":
        let key = args["key"] as? String ?? "return"
        let codes: [String: CGKeyCode] = ["return": 36, "enter": 36, "tab": 48, "escape": 53, "space": 49, "delete": 51, "up": 126, "down": 125, "left": 123, "right": 124]
        guard let code = codes[key] else { throw CUError("unknown key \(key)") }
        let src = CGEventSource(stateID: .hidSystemState)
        CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: true)?.post(tap: .cghidEventTap)
        CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: false)?.post(tap: .cghidEventTap)
        return "pressed \(key)"
    case "screen.shot":
        let path = args["path"] as? String ?? NSTemporaryDirectory() + "cu-shot-\(Int(Date().timeIntervalSince1970)).png"
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        task.arguments = ["-x", path]
        try task.run()
        task.waitUntilExit()
        return path
    case "window.bounds":
        guard let pid = pidOf(args["app"] as? String ?? "") else { throw CUError("no running app") }
        let app = AXUIElementCreateApplication(pid)
        guard let window = (axAttr(app, kAXFocusedWindowAttribute) ?? axAttr(app, kAXWindowsAttribute)) else { throw CUError("no window") }
        var position = CGPoint.zero
        var size = CGSize.zero
        if let p = axAttr(window as! AXUIElement, kAXPositionAttribute) { AXValueGetValue(p as! AXValue, .cgPoint, &position) }
        if let s = axAttr(window as! AXUIElement, kAXSizeAttribute) { AXValueGetValue(s as! AXValue, .cgSize, &size) }
        return "\(Int(position.x)),\(Int(position.y)) \(Int(size.width))x\(Int(size.height))"
    case "window.set":
        guard let pid = pidOf(args["app"] as? String ?? "") else { throw CUError("no running app") }
        let app = AXUIElementCreateApplication(pid)
        guard let window = axAttr(app, kAXFocusedWindowAttribute) as! AXUIElement? else { throw CUError("no window") }
        if let x = args["x"] as? Double, let y = args["y"] as? Double {
            var point = CGPoint(x: x, y: y)
            if let value = AXValueCreate(.cgPoint, &point) { AXUIElementSetAttributeValue(window, kAXPositionAttribute as CFString, value) }
        }
        if let w = args["w"] as? Double, let h = args["h"] as? Double {
            var size = CGSize(width: w, height: h)
            if let value = AXValueCreate(.cgSize, &size) { AXUIElementSetAttributeValue(window, kAXSizeAttribute as CFString, value) }
        }
        return "ok"
    default:
        throw CUError("unknown op \(op)")
    }
}

// MARK: - Timeout box

/// Hands one result from a lane queue to the socket thread, or times out.
final class ResultBox {
    private let semaphore = DispatchSemaphore(value: 0)
    private var stored: Result<Any, Error>?

    func set(_ value: Result<Any, Error>) {
        stored = value
        semaphore.signal()
    }

    enum Outcome { case success(Any), failure(Error), timeout }

    func wait(seconds: Double) -> Outcome {
        if semaphore.wait(timeout: .now() + seconds) == .timedOut { return .timeout }
        switch stored {
        case .success(let value): return .success(value)
        case .failure(let error): return .failure(error)
        case nil: return .timeout
        }
    }
}

// MARK: - Server

let socketPath = NSHomeDirectory() + "/.cu/core.sock"
// A client that goes away mid-write must not take the daemon down with it.
signal(SIGPIPE, SIG_IGN)
try? FileManager.default.createDirectory(atPath: NSHomeDirectory() + "/.cu", withIntermediateDirectories: true)
unlink(socketPath)

let fd = socket(AF_UNIX, SOCK_STREAM, 0)
if fd < 0 { exit(1) }
var addr = sockaddr_un()
addr.sun_family = sa_family_t(AF_UNIX)
withUnsafeMutablePointer(to: &addr.sun_path) { ptr in
    ptr.withMemoryRebound(to: CChar.self, capacity: 104) { chars in
        _ = strcpy(chars, socketPath)
    }
}
let bindResult = withUnsafePointer(to: &addr) { pointer in
    pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
}
if bindResult != 0 { FileHandle.standardError.write(Data("bind failed\n".utf8)); exit(1) }
listen(fd, 16)

func handleLine(_ line: String) -> String {
    // Fast path: tab-separated text from the C client.
    if !line.hasPrefix("{") {
        let parts = line.split(separator: "\t", omittingEmptySubsequences: false).map(String.init)
        let op = parts.first ?? ""
        var args: [String: Any] = [:]
        switch op {
        case "safari.js": args["code"] = parts.dropFirst().joined(separator: "\t")
        case "safari.batch": args["codes"] = Array(parts.dropFirst())
        case "safari.open", "safari.goto": args["url"] = parts.dropFirst().joined(separator: "\t")
        case "ax.state", "window.bounds": args["app"] = parts.count > 1 ? parts[1] : ""
        case "ax.click": args["id"] = parts.count > 1 ? parts[1] : ""
        case "ax.type": args["app"] = parts.count > 1 ? parts[1] : ""; args["text"] = parts.dropFirst(2).joined(separator: " ")
        case "ax.key": args["key"] = parts.count > 1 ? parts[1] : "return"
        case "screen.shot": if parts.count > 1 { args["path"] = parts[1] }
        case "window.set":
            args["app"] = parts.count > 1 ? parts[1] : ""
            let nums = parts.dropFirst(2).compactMap { Double($0) }
            if nums.count == 4 { args["x"] = nums[0]; args["y"] = nums[1]; args["w"] = nums[2]; args["h"] = nums[3] }
        default: break
        }
        return perform(op: op, args: args) + "\n"
    }
    guard let data = line.data(using: .utf8),
          let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
        return reply(id: nil, ok: false, error: "invalid JSON") + "\n"
    }
    let id = object["id"]
    let op = object["op"] as? String ?? ""
    let args = object["args"] as? [String: Any] ?? [:]
    let outcome = perform(op: op, args: args)
    if outcome.hasPrefix("ERROR: ") {
        return reply(id: id, ok: false, error: String(outcome.dropFirst(7))) + "\n"
    }
    return reply(id: id, ok: true, result: outcome) + "\n"
}

/// Runs an op on its lane and waits, so a hung native call answers instead of blocking the socket.
func perform(op: String, args: [String: Any]) -> String {
    // NSAppleScript is not thread-safe and deadlocks when a cached script runs on
    // another thread: every AppleScript op runs on the main thread, where the run
    // loop lives. AX ops are thread-safe and stay on their own lane.
    let lane: DispatchQueue = op.hasPrefix("ax.") || op.hasPrefix("window.") ? axLane : DispatchQueue.main
    let box = ResultBox()
    lane.async {
        box.set(Result { try run(op: op, args: args) })
    }
    switch box.wait(seconds: op.hasPrefix("ax.") ? 6 : 12) {
    case .success(let result):
        return (result as? String) ?? "\(result)"
    case .failure(let error):
        return "ERROR: \(error)"
    case .timeout:
        return "ERROR: timed out (native call still running)"
    }
}

DispatchQueue.global().async {
    while true {
        let client = accept(fd, nil, nil)
        if client < 0 { continue }
        DispatchQueue.global().async {
            let handle = FileHandle(fileDescriptor: client, closeOnDealloc: true)
            var buffer = Data()
            while true {
                let chunk = handle.availableData
                if chunk.isEmpty { break }
                buffer.append(chunk)
                while let newline = buffer.firstIndex(of: 0x0A) {
                    let line = String(decoding: buffer[..<newline], as: UTF8.self)
                    buffer.removeSubrange(...newline)
                    if line.isEmpty { continue }
                    let response = handleLine(line)
                    handle.write(Data(response.utf8))
                }
            }
        }
    }
}

RunLoop.main.run()
