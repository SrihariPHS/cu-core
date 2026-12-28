// The five tools: what each one does with its arguments and what it answers.
import AppKit
import ApplicationServices
import Foundation
import QuartzCore

struct Reply {
    var text: String
    var picture: Picture?
}

// MARK: - state

func state(_ args: [String: Any]) throws -> Reply {
    let app = try appFor(args)
    let pid = app.processIdentifier
    Session.current.host?.pid = pid
    if let path = args["menu"] as? String { return Reply(text: try listMenu(pid, path)) }
    if let title = args["window"] as? String, !title.isEmpty { memory(pid).window = try withTurn(pid) { try window(titled: title, pid) } }
    if let id = args["read"] as? String, !id.isEmpty { return Reply(text: try fullText(pid, id)) }
    let find = (args["find"] as? String ?? "").lowercased().trimmingCharacters(in: .whitespacesAndNewlines)
    var options = ReadOptions(allWindows: (args["all"] as? Bool) ?? false, frames: (args["frames"] as? Bool) ?? false)
    if !find.isEmpty { options.words = wordsFor(find) }
    var snap = snapshot(pid, options)
    _ = watch(pid)
    // An app that is only just starting has no window yet.
    let starting = (app.launchDate ?? .distantPast).addingTimeInterval(3)
    while Date() < starting, snap.elementCount == 0 { nap(0.08); snap = snapshot(pid, options) }
    let loading = CACurrentMediaTime() + 4
    snap = loaded(pid, snap, by: loading) { snapshot(pid, options) }
    func hits() -> [Entry] { snap.entries.filter { $0.id != nil && $0.says(find) } }
    // Words drawn in a picture are found much sooner than the end of a long table, so look there first.
    var spots: [Entry]?
    if !find.isEmpty && hits().isEmpty { spots = try? withTurn(pid) { try ocr(pid) } }
    let drawn = (spots ?? []).contains { $0.label.lowercased().contains(find) }
    // Text typed into a search field is not what was asked for.
    if !drawn, !find.isEmpty && hits().allSatisfy({ ["TextField", "SearchField"].contains($0.role) }) { options.search = find; options.budget = 7; snap = snapshot(pid, options) }

    if options.frames { Session.current.screenPixel = nil }  // the places given now are of this app's picture
    let place = options.frames ? pixels(pid) : nil
    func line(_ e: Entry) -> String {
        // Found past where the line is cut short: show it with some of what is around it.
        var said = e.line
        if !find.isEmpty, !e.text.lowercased().contains(find), let r = [e.value, e.label].lazy.compactMap({ s in s.range(of: find.replacingOccurrences(of: "⏎", with: "\n"), options: .caseInsensitive).map { (s, $0) } }).first {
            said += " (has \"" + String(r.0[(r.0.index(r.1.lowerBound, offsetBy: -40, limitedBy: r.0.startIndex) ?? r.0.startIndex)..<(r.0.index(r.1.upperBound, offsetBy: 40, limitedBy: r.0.endIndex) ?? r.0.endIndex)]).replacingOccurrences(of: "\n", with: "⏎") + "\")"
        }
        guard let r = e.place.flatMap({ f in place.map { $0(f) } }) else { return said }
        return said + " @\(Int(r.minX)),\(Int(r.minY)),\(Int(r.width))x\(Int(r.height))"
    }
    var lines = (find.isEmpty ? snap.entries : snap.entries.filter { $0.text.hasPrefix("# window") } + hits()).map(line)
    if (args["ocr"] as? Bool) == true || (find.isEmpty && snap.elementCount < 3 && !snap.entries.contains { $0.text.hasPrefix("# sheet") }) || (!find.isEmpty && hits().isEmpty) {
        if let spots = try? spots ?? withTurn(pid, { try ocr(pid) }) {
            let shown = find.isEmpty ? spots : spots.filter { $0.label.lowercased().contains(find) }
            if !shown.isEmpty { lines += ["# text read from the picture (click an id to press at that spot)"] + shown.map(line) }
        }
    }
    if options.frames, place == nil { lines.append("# no places: this window has no picture they could be in" + (windowInfo(pid)?.parked == true ? " (Stage Manager has parked it as a thumbnail); act [{\"focus\":true}] brings it back" : "")) }
    if find.isEmpty, snap.elementCount >= 3, !snap.unreadablePage, let window = memory(pid).window, memory(pid).examined.insert(ElementKey(window)).inserted, hasDrawing(pid, snap) {
        // Not where: a model that has seen no picture yet takes such numbers for a place to click.
        lines.append("# part of this window has no elements (a canvas or picture?): a screenshot shows it; words in it can be clicked by name")
    }
    var more = snap.partial ? "\n(app answered slowly: list may be partial; a dialog or busy app can cause this)" : ""
    if lines.count > maxLines {
        more += "\n(+\(lines.count - maxLines) more lines: pass find to narrow)"
        lines = Array(lines.prefix(maxLines))
    }
    let head = "\(app.localizedName ?? "?") pid=\(pid)\(isFront(pid) ? " front" : "")"
    let warning = neighbours(pid).map { "\n" + $0 } ?? ""
    notePresence(pid)
    return Reply(text: head + warning + "\n" + lines.joined(separator: "\n") + more)
}

/// Everything written in one element (a document, a message list, a web page), not clipped to a line.
func fullText(_ pid: pid_t, _ id: String) throws -> String {
    if memory(pid).latest == nil { _ = snapshot(pid) }
    let asked = id.split(separator: "+"), skip = asked.count == 2 ? max(0, Int(asked[1]) ?? 0) : 0, id = String(asked.first ?? "")
    guard case .element(let e) = try Act(NSRunningApplication(processIdentifier: pid)!).resolve(.name(id)) else { throw CUError("\(id) is a spot on screen") }
    var out: [String] = []
    if let s = attrString(e, kAXValueAttribute), !s.isEmpty { out = [s] } else {
        let stop = CACurrentMediaTime() + 4
        func walk(_ n: AXUIElement, _ depth: Int) {
            if depth > 40 || CACurrentMediaTime() > stop { return }
            let s = attrString(n, kAXValueAttribute) ?? ""
            if !s.isEmpty { if out.last != s { out.append(s) }; return }
            let kids = attrList(n, kAXChildrenAttribute)
            if kids.isEmpty { let t = attrString(n, kAXTitleAttribute) ?? attrString(n, kAXDescriptionAttribute) ?? ""; if !t.isEmpty { out.append(t) } }
            kids.forEach { walk($0, depth + 1) }
        }
        walk(e, 0)
    }
    let all = out.joined(separator: "\n")
    if all.isEmpty { return "(no text in \(id))" }
    let from = min(skip, all.count), part = all.dropFirst(from).prefix(40000), end = from + part.count
    return part + (end < all.count ? "\n(characters \(from)-\(end) of \(all.count); read \"\(id)+\(end)\" goes on from there)" : "")
}

// MARK: - act

let tracing = ProcessInfo.processInfo.environment["CU_TRACE"] != nil  // step times on stderr

func describe(_ step: Step, _ mem: AppMemory) -> String {
    func name(_ r: Ref) -> String {
        guard case .name(let s) = r else { return r.description }
        guard let e = mem.targets[s] else { return "\"\(clip(s, 40))\"" }
        return "\(s) \(e.role)" + (e.label.isEmpty ? "" : " \"\(clip(e.label, 40))\"")
    }
    switch step {
    case .click(let r, let right, let count, let times, _): return (right ? "right-click " : count > 1 ? "double-click " : "click ") + name(r) + (times > 1 ? " x\(times)" : "")
    case .hover(let r): return "hover " + name(r)
    case .drag(let a, let b, _, let place): return "drag \(name(a)) \(place ?? "to") \(name(b))"
    // Not what was typed: it can be a password, and this line ends up in logs. What a field reads now is in the change.
    case .set(let r, _): return "set " + name(r)
    case .type(let s, let into): return "type \(s.count) character\(s.count == 1 ? "" : "s")" + (into.map { " into " + name($0) } ?? "")
    case .key(let k, let n): return "key \(k)" + (n > 1 ? " x\(n)" : "")
    case .replace(let r, _, _, _): return "replace in " + name(r)
    case .select(let r, let f): return "select " + (f.map { "\"\(clip($0, 40))\" in " } ?? "") + name(r)
    case .menu(let m): return "menu " + m
    case .scroll: return "scroll"
    case .scrollTo(let r): return "scroll to " + name(r)
    case .waitFor(let t, let gone, _): return (gone ? "wait until gone " : "wait for ") + "\"\(t)\""
    case .wait: return "wait"
    case .expect(let r, let v, let gone, _): return "expect " + name(r) + (gone ? " gone" : v.map { " = \"\($0)\"" } ?? "")
    case .window(let w): return "window " + w
    case .app(let a): return "app " + a
    case .move: return "move"
    case .size: return "size"
    case .focus: return "focus"
    case .quit: return "quit"
    }
}

func act(_ args: [String: Any]) throws -> Reply {
    let steps = try Step.parse(args["steps"])
    if steps.count == 1, case .quit = steps[0], let name = args["app"] as? String, !name.isEmpty, runningApp(name) == nil { return Reply(text: "\(name) is not running") }
    let app = try launch(args["app"] as? String ?? "", nil)
    if (args["foreground"] as? Bool) == true {
        // Some boxes close when their app is no longer in front.
        let pid = app.processIdentifier
        var box: (window: AXUIElement, title: String)?
        var reply = try inFront(app) {
            let reply = try act(app, steps, args)
            if let w = memory(pid).window, attrString(w, kAXSubroleAttribute) != "AXStandardWindow" { box = (w, title(w)) }
            return reply
        }
        if let box, !isFront(pid) {
            nap(0.15)
            if attr(box.window, kAXRoleAttribute) == nil { reply.text += "\nnote: \"\(box.title)\" closed as this act ended and the app went behind again: open it and use it in one act" }
        }
        return reply
    }
    // Behind means behind: a browser comes to the front by itself when its page asks something.
    if !isFront(app.processIdentifier), let url = app.bundleURL { frontGuard.keepBehind(url, 30, start: true) }
    defer { if let url = app.bundleURL { frontGuard.keepBehind(url, 3, start: false) } }
    return try act(app, steps, args)
}

private func act(_ app: NSRunningApplication, _ steps: [Step], _ args: [String: Any]) throws -> Reply {
    let first = app.processIdentifier
    let before = memory(first).latest.flatMap { $0.narrowed ? nil : $0 } ?? snapshot(first)
    let run = Act(app, before: before)
    var done: [String] = []
    var failure = ""
    let host = Session.current.host
    host?.of = steps.count; host?.pid = first
    for (i, step) in steps.enumerated() {
        let began = CACurrentMediaTime()
        defer { if tracing { fputs("\(Int((CACurrentMediaTime() - began) * 1000)) ms  \(describe(step, memory(run.app.processIdentifier)))\n", stderr) } }
        do { try run.carryOut(step); done.append(describe(step, memory(run.app.processIdentifier))); host?.ran = done.count } catch {
            if let stop = error as? NeedsYes { host?.held = (i + 1, stop.label) }
            let left = steps.count - i - 1
            failure = "step \(i + 1) (\(describe(step, memory(run.app.processIdentifier)))) failed: \(error)" + (left > 0 ? "\n\(left) later step\(left == 1 ? "" : "s") not run" : "") + "\n"
            break
        }
    }
    defer { run.leave(); notePresence(run.app.processIdentifier) }
    let pid = run.app.processIdentifier
    host?.pid = pid
    if (args["return_state"] as? Bool) == false {
        if host?.data == true, !run.app.isTerminated { _ = run.settle(comparedTo: before) }  // the data is about now, not about before
        let notes = run.notes.map { "note: \($0)\n" }.joined()
        if failure.isEmpty { return Reply(text: notes.isEmpty ? "ok" : "ok\n" + notes) } else { throw CUError(failure + notes) }
    }
    var out = failure
    if quiet.fails, !Session.current.toldSeen, !isFront(pid) { Session.current.toldSeen = true; out += "note: this Mac does not let cu-core hide menus and clicks from the user: a window you work in may come up for a moment. The steps themselves are not affected\n" }
    if done.count > 6 { out += "did: \(done.count) steps (\(done.prefix(2).joined(separator: "; ")); ... \(done.last!))\n" }
    else if !done.isEmpty { out += "did: " + done.joined(separator: "; ") + "\n" }
    if let warning = neighbours(pid) { out += warning + "\n" }
    out += run.notes.map { "note: \($0)\n" }.joined()
    var wantsPicture = (args["screenshot"] as? Bool) ?? false
    let quit = "\(run.app.localizedName ?? "app") has quit"
    // One that is frozen has nothing to come to rest from.
    let mute = !failure.isEmpty && !hasQuit(run.app) && !answers(pid, within: 1.5)
    let after = hasQuit(run.app) || mute ? before : run.settle(comparedTo: pid == first ? before : Snapshot())
    if hasQuit(run.app) { out += quit } else if mute { out += "(the app is not answering, so what it shows now is not known)" } else {
        var change = pid == first ? diff(before, after) : "(now in \(run.app.localizedName ?? "?"))\n" + after.lines.prefix(120).joined(separator: "\n")
        // A card that was carried, a list that was sorted: the same lines, elsewhere.
        if change.isEmpty {
            let ids = { (s: Snapshot) in s.entries.compactMap(\.id) }
            if ids(before) != ids(after), Set(ids(before)) == Set(ids(after)) { change = "(the same things in a new order:)\n" + after.lines.prefix(80).joined(separator: "\n") }
        }
        // Changes that carry no content ("the field area moved") do not answer what the agent wants to know.
        let says = change.split(separator: "\n").contains { l in !l.hasPrefix("~ ") || [" = \"", "Text", " on", " off", "*", "expanded", "disabled"].contains { l.contains($0) } }
        if !change.isEmpty { out += change }
        let drew = run.lookBefore.flatMap { was in thumbnail(pid).map { looksDifferent(was, $0) } }
        if change.isEmpty, drew == true {
            out += "(the UI tree did not change but the picture did: see it below)"
            wantsPicture = true
        } else if !says {
            // The steps may well have worked and ended where they began (the same sum again), so show what is there.
            let there = after.entries.filter { $0.role == "Text" || $0.focused }.prefix(8).map(\.line)
            out += (change.isEmpty ? "(looks the same as before" + (drew == false ? ", the picture too" : "") + (after.long ? ", as far as it is in view on this long page" : "") : "\n(nothing else changed") + (there.isEmpty ? ")" : "; now on screen:)\n" + there.joined(separator: "\n"))
        }
    }
    var shot: Picture?
    if wantsPicture { do { shot = try withTurn(pid) { try picture(pid, longest: 1024) } } catch { out += "\n(no picture: \(error))" } }
    if !failure.isEmpty { throw CUError(out) }
    return Reply(text: out, picture: shot)
}

// MARK: - open (LaunchServices and the app's own menu: no Apple Events, so no "wants to control <App>" prompts)

func findApp(_ name: String) -> URL? {
    if let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: name) { return url }
    if name.hasPrefix("/"), FileManager.default.fileExists(atPath: name) { return URL(fileURLWithPath: name) }
    let dirs = ["/Applications", "/System/Applications", "/System/Applications/Utilities", "/Applications/Utilities",
                NSHomeDirectory() + "/Applications", "/System/Library/CoreServices"]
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

private func fileURL(_ path: String) -> String? {
    let full = (path as NSString).expandingTildeInPath
    return FileManager.default.fileExists(atPath: full) ? URL(fileURLWithPath: full).absoluteString : nil
}

/// Chromium puts itself in front whenever macOS hands it a page, whatever it was asked, and with every empty tab. An address that is
/// entered with alt+return comes up in a tab of its own, behind the user's window. False if that is not possible: nothing has been opened then.
private func openTab(_ app: NSRunningApplication, _ page: String) -> Bool {
    let pid = app.processIdentifier, browsers = ["com.google.Chrome", "org.chromium.Chromium", "com.microsoft.edgemac", "com.brave.Browser"]
    guard let id = app.bundleIdentifier, browsers.contains(where: { id == $0 || id.hasPrefix($0 + ".") }), !isFront(pid),
          let window = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute)), attrString(window, kAXSubroleAttribute) == "AXStandardWindow", !attrBool(window, kAXMinimizedAttribute) else { return false }
    userKeys.begin(pid)
    let focus = KeyFocus(), tabs = windowTabs(window)
    defer { syncEvents(); focus.release(); userKeys.end(pid) }
    focus.take(pid, window)
    func onPage(_ e: AXUIElement) -> Bool { var node: AXUIElement? = e; for _ in 0..<60 { guard let n = node else { return false }; if roleOf(n) == "WebArea" { return true }; node = attrElement(n, kAXParentAttribute) }; return false }
    func within(_ seconds: Double, _ ok: () -> Bool) -> Bool { let stop = CACurrentMediaTime() + seconds; while !ok() { if CACurrentMediaTime() > stop { return false }; nap(0.005) }; return true }
    var box: AXUIElement?
    func key(_ k: String) -> Bool { do { _ = try pressKey(k, pid, keys: true); return true } catch { return false } }
    guard key("cmd+l"), within(0.8, { box = focusedElement(pid).flatMap { roleOf($0) == "TextField" && !onPage($0) ? $0 : nil }; return box != nil }), let box else { return false }
    let was = attrString(box, kAXValueAttribute) ?? ""
    guard setAttr(box, kAXValueAttribute, page as CFString), within(0.5, { let now = attrString(box, kAXValueAttribute) ?? ""; return now == page || now != was && !now.isEmpty }) else { return false }
    guard key("alt+return") else { return false }
    return within(1.5) { windowTabs(window) > tabs }
}
private func windowTabs(_ window: AXUIElement) -> Int {
    var level = [window]
    for _ in 0..<10 where !level.isEmpty {
        if let bar = level.first(where: { roleOf($0) == "TabGroup" }) {
            func count(_ e: AXUIElement, _ depth: Int) -> Int { attrList(e, kAXChildrenAttribute).reduce(0) { $0 + (["RadioButton", "Tab"].contains(roleOf($1)) ? 1 : depth > 0 ? count($1, depth - 1) : 0) } }
            return count(bar, 4)
        }
        level = level.flatMap { roleOf($0) == "WebArea" ? [] : attrList($0, kAXChildrenAttribute) }
    }
    return 0
}

/// The running app, started first if needed. `document` is a file path or URL to open in it. Never takes the front.
func launch(_ name: String, _ document: String?) throws -> NSRunningApplication {
    guard !name.isEmpty else { throw CUError("which app? pass app (name, bundle id or pid)") }
    let running = runningApp(name)
    if let running, document == nil {
        // Only an app that says it has no window is asked for one: one that is too busy to say may have many.
        var windows: CFTypeRef?
        let answer = AXUIElementCopyAttributeValue(appElement(running.processIdentifier), kAXWindowsAttribute as CFString, &windows)
        if answer == .cannotComplete || !orMain((windows as? [AXUIElement]) ?? [], appElement(running.processIdentifier)).isEmpty || running.activationPolicy != .regular { return running }
    }
    guard let url = running?.bundleURL ?? findApp(name) else { throw CUError("no installed app matching \"\(name)\" (see apps for running ones)") }
    if let running, let document, let page = document.contains("://") || document.hasPrefix("data:") ? document : fileURL(document), openTab(running, page) { return running }
    frontGuard.keepBehind(url, 20, start: true)
    defer { frontGuard.keepBehind(url, 4, start: false) }
    let config = NSWorkspace.OpenConfiguration()
    config.activates = false
    let done = DispatchSemaphore(value: 0)
    var app: NSRunningApplication?, failure: Error?
    let finish = { (a: NSRunningApplication?, e: Error?) in app = a; failure = e; done.signal() }
    if let document {
        let item: URL
        if document.contains("://") || document.hasPrefix("data:") { guard let u = URL(string: document) else { throw CUError("bad url \(document)") }; item = u }
        else {
            item = URL(fileURLWithPath: (document as NSString).expandingTildeInPath)
            guard FileManager.default.fileExists(atPath: item.path) else { throw CUError("no file at \(item.path)") }
        }
        NSWorkspace.shared.open([item], withApplicationAt: url, configuration: config, completionHandler: finish)
    } else {
        // Also right for a running app with no window: it is asked to reopen one, like clicking its Dock icon.
        NSWorkspace.shared.openApplication(at: url, configuration: config, completionHandler: finish)
    }
    _ = done.wait(timeout: .now() + 10)
    if let failure { throw CUError("could not open: \(failure.localizedDescription)") }
    guard let app = app ?? runningApp(name) else { throw CUError("\(name) did not start") }
    sharedLock.withLock { appCache[name] = app }
    let stop = Date().addingTimeInterval(running == nil ? 6 : 1.5)
    while Date() < stop, windowList(appElement(app.processIdentifier)).isEmpty { nap(0.03) }
    return app
}

func openApp(_ args: [String: Any]) throws -> Reply {
    let document = (args["file"] as? String) ?? (args["url"] as? String)
    let name = args["app"] as? String ?? ""
    // It is this agent's turn in the app until its document is there: another one waiting for a window of its own would
    // take this one for it, and type there.
    // A file "opened" in Finder is shown in its folder. Finder itself would hand it to the app it belongs to, or do nothing.
    if runningApp(name)?.bundleIdentifier == "com.apple.finder", let document, !document.contains("://") {
        let path = (document as NSString).expandingTildeInPath
        var folder: ObjCBool = false
        if FileManager.default.fileExists(atPath: path, isDirectory: &folder), !folder.boolValue || NSWorkspace.shared.isFilePackage(atPath: path) {
            var reply = try openApp(["app": name, "file": (path as NSString).deletingLastPathComponent])
            // Its folder can still be filling.
            let shown = FileManager.default.displayName(atPath: path)
            do { _ = try act(["app": name, "steps": [["click": shown]], "return_state": false]) } catch { reply.text = "note: its folder is open, but the file could not be chosen in it: \(error)\n" + reply.text; return reply }
            return try state(["app": name])
        }
    }
    let (app, note) = if document != nil, let app = runningApp(name) { try withTurn(app.processIdentifier) { try open(name, document, windowList(appElement(app.processIdentifier))) } } else { try open(name, document, []) }
    var reply = try state(["app": "\(app.processIdentifier)"])
    reply.text = note + reply.text
    return reply
}

/// Is this what the window shows? The app says it as a file url; the same name in another folder is another document.
private func shows(_ w: AXUIElement, _ document: String, local: Bool) -> Bool? {
    guard let said = attrString(w, kAXDocumentAttribute), !said.isEmpty else { return nil }
    guard local else { return said == document || said == document + "/" }
    guard let url = URL(string: said), url.isFileURL else { return said.hasPrefix("/") ? said == document : nil }
    let path = { (p: String) in URL(fileURLWithPath: p).resolvingSymlinksInPath().standardizedFileURL.path.precomposedStringWithCanonicalMapping.lowercased() }
    return path(url.path) == path((document as NSString).expandingTildeInPath)
}

private func open(_ name: String, _ document: String?, _ before: [AXUIElement]) throws -> (NSRunningApplication, note: String) {
    let asked = name, app = try launch(name, document), pid = app.processIdentifier
    if let document {
        // The document's own window becomes this agent's, even if the app was busy with others.
        waitQuiet(pid, atMost: 1)
        let name = URL(fileURLWithPath: document).lastPathComponent.lowercased(), bare = (name as NSString).deletingPathExtension
        // An app that is only starting first brings back every window it had when it was last closed.
        let starting = app.launchDate.map { Date().timeIntervalSince($0) < 10 } ?? false, local = !document.contains("://") && !document.hasPrefix("data:")
        let stop = Date().addingTimeInterval(starting ? 8 : 1.5)
        var found: AXUIElement?, note = ""
        // Not every app says which document a window shows: stop looking once it has a window and nothing happens any more.
        var opened = CACurrentMediaTime()
        while found == nil && Date() < stop {
            let windows = windowList(appElement(pid))
            // A window that does not say what it shows goes by its title: the new ones first, an old one only if there is no other like it.
            let mute = windows.filter { !bare.isEmpty && shows($0, document, local: local) == nil && title($0).lowercased().hasPrefix(bare) }
            let new = mute.filter { w in !before.contains { same($0, w) } }
            found = windows.first { shows($0, document, local: local) == true } ?? new.first ?? (mute.count == 1 && !local ? mute[0] : nil)
            // It was open already, in an app that does not say so.
            if found == nil, mute.count == 1, CACurrentMediaTime() - max(opened, lastChange(pid)) > 0.7 { found = mute[0]; note = "note: \"\(title(mute[0]))\" was open already and is taken for this file by its name: check that it is\n" }
            // It may have come as a tab behind another.
            if found == nil, local, let tab = windows.flatMap({ tabButtons($0) }).first(where: { title($0).lowercased() == name }) { _ = perform(tab, kAXPressAction) }
            if found != nil { break }
            if windows.isEmpty { opened = CACurrentMediaTime() } else if CACurrentMediaTime() - max(opened, lastChange(pid)) > (local ? 2 : 0.7) { break }
            nap(0.05)
        }
        memory(pid).window = found
        // Two copies of an app that run side by side are one to the system, which opens things in the one it likes.
        if let wanted = pid_t(asked), wanted != pid { return (app, "note: this opened in another running copy of the app, pid \(pid), and not in \(wanted)\n") }
        if !note.isEmpty { return (app, note) }
        if found == nil, local {
            return (app, "note: no window shows \(URL(fileURLWithPath: document).lastPathComponent) yet, and what follows is another one: call state again\n")
        }
    }
    return (app, "")
}

// MARK: - apps, screenshot, dispatch

func apps() -> String {
    let front = frontPid()
    return liveApps().filter { $0.activationPolicy == .regular }
        .map { "\($0.localizedName ?? "?") [\($0.bundleIdentifier ?? "?")]\($0.processIdentifier == front ? " front" : "")" }
        .joined(separator: "\n")
}

/// `cu doctor`: can it do its work here, and if not, what has to be done about it?
func doctor() -> (Bool, Reply) {
    let locked = (CGSessionCopyCurrentDictionary() as? [String: Any])?["CGSSessionScreenIsLocked"] as? Bool == true, trusted = AXIsProcessTrusted()
    func line(_ ok: Bool, _ what: String, _ otherwise: String, must: Bool = true) -> String { (ok ? "ok    " : must ? "NO    " : "minus ") + what + (ok ? "" : ": " + otherwise) }
    let settings = "System Settings > Privacy & Security > "
    let lines = ["cu-core \(appVersion), macOS \(ProcessInfo.processInfo.operatingSystemVersionString), \(Bundle.main.bundlePath)",
        line(trusted, "read and press (Accessibility)", settings + "Accessibility > enable CuCore. Nothing works without it"),
        line(CGPreflightScreenCaptureAccess(), "pictures, and the words in them (Screen Recording)", settings + "Screen Recording > enable CuCore. Everything else works without it", must: false),
        line(!quiet.fails, "menus and clicks stay out of the user's sight", "this macOS does not allow it: a window may come up for a moment", must: false),
        line(!locked, "the screen is unlocked", "apps show nothing until the user unlocks it")]
    return (trusted && !locked, Reply(text: lines.joined(separator: "\n")))
}

func screenshot(_ args: [String: Any]) throws -> Reply {
    let named = (args["app"] as? String).flatMap { $0.isEmpty ? nil : $0 }
    let pid = try named == nil ? nil : appFor(args).processIdentifier
    let p = try pid.map { pid in try withTurn(pid) { try picture(pid) } } ?? picture(nil)
    return Reply(text: "\(p.width)x\(p.height)" + (named == nil ? " whole screen" : "; act on this app with [x,y] = pixels of this picture"), picture: p)
}

/// Record a short QuickTime capture without taking the user's pointer or keyboard.
/// The system recorder uses the same Screen Recording permission as `screenshot`.
func record(_ args: [String: Any]) throws -> Reply {
    guard CGPreflightScreenCaptureAccess() else {
        throw CUError("screen recording needs Screen Recording permission for CuCore (System Settings > Privacy & Security)")
    }
    let requested = (args["duration"] as? NSNumber)?.doubleValue ?? (args["seconds"] as? NSNumber)?.doubleValue ?? 5
    guard requested.isFinite, requested >= 0.2, requested <= 600 else {
        throw CUError("record duration must be between 0.2 and 600 seconds")
    }
    let named = (args["app"] as? String).flatMap { $0.isEmpty ? nil : $0 }
    let windowID: CGWindowID?
    if let named {
        windowID = try visibleWindow(appFor(["app": named]).processIdentifier).id
    } else {
        windowID = nil
    }
    let supplied = (args["output"] as? String).flatMap { $0.isEmpty ? nil : $0 }
    let path = supplied.map { URL(fileURLWithPath: ($0 as NSString).expandingTildeInPath).path }
        ?? (NSTemporaryDirectory() + "cu-record-\(UUID().uuidString).mov")
    // A recording that fails is removed again, and that must never be somebody's file.
    guard !FileManager.default.fileExists(atPath: path) else { throw CUError("\(path) is there already: give a name that is not in use") }
    let parent = (path as NSString).deletingLastPathComponent
    try FileManager.default.createDirectory(atPath: parent, withIntermediateDirectories: true)
    var values = ["screencapture", "-v", "-V", String(format: "%.3f", requested), "-x"]
    if let windowID { values += ["-l", "\(windowID)"] }
    values.append(path)
    var cargs = values.map { strdup($0) } + [nil]
    defer { cargs.forEach { free($0) } }
    var child: pid_t = 0
    guard posix_spawn(&child, "/usr/sbin/screencapture", nil, nil, &cargs, environ) == 0 else {
        throw CUError("cannot start screen recorder")
    }
    let deadline = Date().addingTimeInterval(requested + 5)
    var status: Int32 = 0
    while waitpid(child, &status, WNOHANG) == 0 {
        if Date() >= deadline {
            kill(child, SIGKILL)  // it does not always go when asked
            _ = waitpid(child, &status, 0)
            try? FileManager.default.removeItem(atPath: path)
            throw CUError("nothing was recorded: macOS waits for something on the screen to move, and nothing did. Record while something happens, or take a screenshot")
        }
        usleep(50_000)
    }
    let size = (try? FileManager.default.attributesOfItem(atPath: path)[.size] as? NSNumber)?.intValue ?? 0
    // A zero wait status means the child exited normally with status 0 on Darwin.
    guard status == 0, size > 0 else {
        try? FileManager.default.removeItem(atPath: path)
        throw CUError("screen recording failed")
    }
    let target = named.map { " of \($0)" } ?? " of the screen"
    return Reply(text: "recorded \(String(format: "%.1f", requested)) seconds\(target): \(path)")
}

/// Every tool and CLI op lands here. Returns an answer or throws.
func call(_ tool: String, _ args: [String: Any]) throws -> Reply {
    // Before an app is started or touched. A picture needs another permission.
    guard AXIsProcessTrusted() || ["screenshot", "shot", "screen.shot", "record", "screen.record", "browser", "browser_prepare", "get_browser_state", "browser_cdp"].contains(tool) else {
        throw CUError("cu-core has no Accessibility permission, so nothing was done: System Settings > Privacy & Security > Accessibility > enable CuCore")
    }
    switch tool {
    case "state", "ax.state": return try state(args)
    case "act": return try act(args)
    case "screenshot", "shot", "screen.shot": return try screenshot(args)
    case "record", "screen.record": return try record(args)
    case "browser": return try browserBatch(args)
    case "browser_prepare": return try browserPrepare(args)
    case "get_browser_state": return try browserState(args)
    case "browser_cdp": return try browserCDP(args)
    case "open": return try openApp(args)
    case "test": return try runTests(args["file"] as? String ?? "")
    case "quit": return try act(["app": args["app"] ?? "", "steps": [["quit": true]]])
    // v1 single-action ops, kept for existing scripts.
    case "ax.click":
        guard let id = args["id"] as? String, let pid = Session.current.memories.first(where: { $0.value.targets[id] != nil })?.key else { throw CUError("unknown id \(args["id"] ?? ""): call state again") }
        return try act(["app": "\(pid)", "steps": [["click": id]], "return_state": false])
    case "ax.key":
        guard let app = frontPid().flatMap(NSRunningApplication.init(processIdentifier:)) else { throw CUError("no front app") }
        return try act(["app": "\(app.processIdentifier)", "steps": [["key": args["key"] ?? "return"]], "return_state": false])
    case "ax.type": return try act(["app": args["app"] ?? "", "steps": [["type": args["text"] ?? ""]], "return_state": false])
    case "window.bounds":
        let ax = appElement(try appFor(args).processIdentifier)
        guard let w = attrElement(ax, kAXFocusedWindowAttribute) ?? windowList(ax).first, let f = frame(w) else { throw CUError("no window") }
        return Reply(text: "\(Int(f.minX)),\(Int(f.minY)) \(Int(f.width))x\(Int(f.height))")
    case "window.set":
        var steps: [[String: Any]] = []
        if let x = args["x"], let y = args["y"] { steps.append(["move": [x, y]]) }
        if let w = args["w"], let h = args["h"] { steps.append(["size": [w, h]]) }
        return try act(["app": args["app"] ?? "", "steps": steps, "return_state": false])
    default: throw CUError("unknown tool \(tool)")
    }
}
