import AppKit
import ApplicationServices
import Foundation

// MARK: - Shared action helpers

func centerPoint(of frame: CGRect) -> CGPoint {
    CGPoint(x: frame.origin.x + frame.width / 2, y: frame.origin.y + frame.height / 2)
}
func liveCenter(_ el: AXUIElement, meta: ElementMeta) -> CGPoint? {
    if let f = AX.frame(el) ?? meta.frame { return centerPoint(of: f) }
    return nil
}
func bundleOfPid(_ pid: pid_t) -> String? {
    AppLifecycle.runningApp(pid: pid)?.bundleIdentifier
}
func denyCheck(_ a: [String: Any], pid: pid_t, meta: ElementMeta? = nil) throws {
    let bundle = meta?.bundleId ?? bundleOfPid(pid)
    try Safety.checkNotDenied(bundleId: bundle, allowOverride: a.bool("allow_denied_app"))
}

/// Default target pid: explicit arg, else the session's working app (last
/// snapshot), else frontmost. (Frontmost-only defaults sent keys to the user's
/// app whenever the agent hadn't activated the target.)
func workingPid(_ a: [String: Any], session: SessionState) -> pid_t {
    if let p = a.int("pid") { return pid_t(p) }
    if session.lastPid > 0 { return session.lastPid }
    return AppLifecycle.frontmostPid()
}

/// Resolve an action target from element_id (snapshot id) or match {query, role?, subrole?, index?}.
/// Returns nil when neither is present. Match resolution takes a fresh snapshot
/// server-side (ids stored in the session, so follow-up id calls stay coherent).
func resolveTarget(_ a: [String: Any], session: SessionState) throws -> (String, AXUIElement, ElementMeta)? {
    if let eid = a.str("element_id") {
        let (el, m) = try session.lookup(eid)
        return (eid, el, m)
    }
    guard let m = a.dict("match") else { return nil }
    let q = m.str("query") ?? ""
    let roleFilter = m.str("role")?.lowercased()
    let subroleFilter = m.str("subrole")?.lowercased()
    guard !q.isEmpty || roleFilter != nil || subroleFilter != nil else {
        throw Err.invalidParams("match needs a non-empty query, or a role/subrole (role-only matching).")
    }
    let app: ResolvedApp
    if a["app"] != nil || a["pid"] != nil || a["bundle_id"] != nil {
        app = try resolveAppArg(a)
    } else if session.lastPid > 0, let rna = AppLifecycle.runningApp(pid: session.lastPid) {
        app = AppLifecycle.describe(rna)
    } else {
        throw Err.invalidParams("match needs app/pid/bundle_id, or a prior get_app_state in this session to target its app.")
    }
    var snapArgs: [String: Any] = ["max_elements": a.int("max_elements") ?? 800]
    if !q.isEmpty { snapArgs["query"] = q }
    let snap = snapshotObject(session: session, app: app, a: snapArgs, forceFresh: true)
    let elems = (snap["elements"] as? [[String: Any]]) ?? []
    func hay(_ e: [String: Any]) -> [String] {
        [e["role"] as? String ?? "", e["title"] as? String ?? "",
         e["description"] as? String ?? "", e["value"] as? String ?? ""]
    }
    var cands: [(idx: Int, tier: Int, e: [String: Any])] = []
    for (i, e) in elems.enumerated() {
        let role = e["role"] as? String ?? ""
        if let rf = roleFilter, !role.lowercased().contains(rf) { continue }
        if let sf = subroleFilter, !(e["subrole"] as? String ?? "").lowercased().contains(sf) { continue }
        if !q.isEmpty {
            guard hay(e).contains(where: { $0.localizedCaseInsensitiveContains(q) }) else { continue }
        }
        let label = (e["title"] as? String) ?? (e["description"] as? String) ?? (e["value"] as? String) ?? ""
        let exact = !q.isEmpty && label.caseInsensitiveCompare(q) == .orderedSame
        let interactive = AXWalk.interactiveRoles.contains(role)
        let tier = (exact ? 0 : 2) + (interactive ? 0 : 1)
        cands.append((i, tier, e))
    }
    guard !cands.isEmpty else {
        throw ToolFailure("ELEMENT_NOT_FOUND",
            "No element matching query '\(q)' in \(app.name) (fresh snapshot \(session.snapshotId)).",
            details: ["snapshot_id": session.snapshotId, "query": q])
    }
    cands.sort { ($0.tier, $0.idx) < ($1.tier, $1.idx) }
    let pick: [String: Any]
    if let want = m.int("index") {
        guard cands.indices.contains(want) else {
            throw ToolFailure("ELEMENT_NOT_FOUND", "match.index \(want) out of range (\(cands.count) matches).",
                              details: ["matches": cands.map { $0.e["id"] ?? "" }])
        }
        pick = cands[want].e
    } else {
        let topTier = cands[0].tier
        let top = cands.filter { $0.tier == topTier }
        if top.count > 1 {
            throw ToolFailure("MATCH_AMBIGUOUS",
                "\(top.count) equally good matches for '\(q)'; pass match.index (0 = \(top[0].e["id"] ?? "?")).",
                details: ["candidates": top.map { e -> [String: Any] in
                    ["id": e.e["id"] ?? "", "role": e.e["role"] ?? "",
                     "label": (e.e["title"] as? String) ?? (e.e["description"] as? String) ?? ""] }])
        }
        pick = cands[0].e
    }
    guard let eid = pick["id"] as? String else { throw ToolFailure("INTERNAL", "match pick missing id") }
    let (el, meta) = try session.lookup(eid)
    return (eid, el, meta)
}

func frameObj(_ f: CGRect?) -> [String: Any]? {
    guard let f else { return nil }
    return ["x": f.origin.x, "y": f.origin.y, "w": f.width, "h": f.height]
}

/// Select a row (or a control inside one) via AXSelected — the accessibility
/// way, works in the background where a coordinate click may not land
/// (lists/tables in Notes, Finder, Mail...). Walks up to 4 parents.
func selectRowAX(_ el: AXUIElement) -> Bool {
    var node: AXUIElement? = el
    for _ in 0..<4 {
        guard let n = node else { return false }
        if (AX.str(n, kAXRoleAttribute) ?? "") == "AXRow" {
            return AX.setAttr(n, kAXSelectedAttribute, kCFBooleanTrue) == .success
        }
        guard let parent = AX.copyAttr(n, kAXParentAttribute) else { return false }
        node = unsafeBitCast(parent, to: AXUIElement.self)
    }
    return false
}

// MARK: - click / right_click

func handleClick(_ a: [String: Any], forceButton: String?) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    let buttonRaw = (forceButton ?? a.str("button") ?? "left").lowercased()
    guard ["left", "right", "middle"].contains(buttonRaw) else {
        throw Err.invalidParams("button must be left|right|middle.")
    }
    let clickCount = a.int("click_count") ?? (a.bool("double") ? 2 : 1)
    var obj: [String: Any] = ["clicked": true, "button": buttonRaw,
                              "snapshot_id": session.snapshotId, "generation": session.generation]
    var pidForState: pid_t = 0
    var bundleForState: String? = nil

    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        try denyCheck(a, pid: meta.pid, meta: meta)
        try Safety.requireConfirmIfDestructive(title: meta.title, confirm: a.bool("confirm"))
        if !AX.boolAttr(el, kAXEnabledAttribute, default: true) {
            throw ToolFailure("ACTION_UNSUPPORTED", "Element '\(eid)' is disabled.", details: ["element_id": eid])
        }
        pidForState = meta.pid
        bundleForState = meta.bundleId
        obj["element_id"] = eid
        let liveFrame = AX.frame(el) ?? meta.frame
        if let liveFrame { obj["frame"] = frameObj(liveFrame) as Any }

        var via: String? = nil
        let liveActions = meta.actions.isEmpty ? AX.actionNames(el) : meta.actions
        if buttonRaw == "right", liveActions.contains("AXShowMenu") {
            if AX.perform(el, kAXShowMenuAction) == .success { via = "ax-menu" }
        } else if buttonRaw == "left", clickCount == 1, liveActions.contains("AXPress") {
            let beforeToggle = (meta.role == "AXCheckBox" || meta.role == "AXRadioButton") ? AX.valueString(el) : nil
            if AX.perform(el, kAXPressAction) == .success {
                via = "ax-press"
                if meta.role == "AXCheckBox" || meta.role == "AXRadioButton" {
                    let afterToggle = AX.valueString(el)
                    obj["toggle_before"] = beforeToggle ?? NSNull()
                    obj["toggle_after"] = afterToggle ?? NSNull()
                    let alreadyOn = ["1", "true", "True"].contains(beforeToggle ?? "")
                    if beforeToggle != nil, afterToggle == beforeToggle, !alreadyOn {
                        throw ToolFailure("TOGGLE_UNCHANGED",
                            "Pressed '\(eid)' but its toggle state did not change (\(afterToggle ?? "?")). The press may have been swallowed — re-snapshot and check before retrying.",
                            details: ["element_id": eid, "role": meta.role])
                    }
                }
            }
        }
        if via == nil, selectRowAX(el) {
            via = "ax-select-row"
        }
        if via == nil {
            guard let c = liveCenter(el, meta: meta) else {
                throw ToolFailure("ELEMENT_STALE", "Element '\(eid)' has no live frame to click. Re-snapshot with get_app_state.")
            }
            EventPoster.click(at: c, pid: meta.pid, button: buttonRaw, count: clickCount)
            via = "events"
        }
        obj["via"] = via as Any
    } else {
        guard let x = a.double("x"), let y = a.double("y") else {
            throw Err.invalidParams("click needs element_id/match, or x and y in points.")
        }
        let pid = workingPid(a, session: session)
        try denyCheck(a, pid: pid)
        pidForState = pid
        bundleForState = bundleOfPid(pid)
        EventPoster.click(at: CGPoint(x: x, y: y), pid: pid, button: buttonRaw, count: clickCount)
        obj["via"] = "events"
        obj["x"] = x; obj["y"] = y
    }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pidForState, bundleId: bundleForState)
    return outcome
}

// MARK: - hover

func handleHover(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    var obj: [String: Any] = ["hovered": true, "snapshot_id": session.snapshotId]
    var pidForState: pid_t = 0
    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        EventPoster.move(to: c, pid: meta.pid)
        obj["element_id"] = eid; obj["x"] = c.x; obj["y"] = c.y
        obj["pid"] = Int(meta.pid)
        pidForState = meta.pid
    } else {
        guard let x = a.double("x"), let y = a.double("y") else {
            throw Err.invalidParams("hover needs element_id/match, or x and y.")
        }
        let pid = workingPid(a, session: session)
        EventPoster.move(to: CGPoint(x: x, y: y), pid: pid)
        obj["x"] = x; obj["y"] = y; obj["pid"] = Int(pid)
        pidForState = pid
    }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pidForState, bundleId: nil)
    return outcome
}

// MARK: - drag

func dragPoint(elementId: String?, x: Double?, y: Double?, session: SessionState) throws -> (CGPoint, ElementMeta?) {
    if let eid = elementId {
        let (el, meta) = try session.lookup(eid)
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        return (c, meta)
    }
    guard let x, let y else {
        throw Err.invalidParams("drag needs element ids/matches or coordinate pairs (x,y start; x1,y1 or to_element_id/to_match end).")
    }
    return (CGPoint(x: x, y: y), nil)
}

func handleDrag(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    let fromId = a.str("from_element_id") ?? a.str("element_id")
    let toId = a.str("to_element_id")
    var fromMeta: ElementMeta? = nil
    var from: CGPoint
    if fromId == nil, a.dict("match") != nil, let r = try resolveTarget(a, session: session) {
        guard let c = liveCenter(r.1, meta: r.2) else { throw ToolFailure("ELEMENT_STALE", "Drag-from match has no live frame.") }
        from = c; fromMeta = r.2
    } else {
        (from, fromMeta) = try dragPoint(elementId: fromId, x: a.double("x") ?? a.double("from_x"), y: a.double("y") ?? a.double("from_y"), session: session)
    }
    var to: CGPoint
    if toId == nil, a.dict("to_match") != nil {
        var sub = a; sub["match"] = a["to_match"]
        guard let r = try resolveTarget(sub, session: session), let c = liveCenter(r.1, meta: r.2) else {
            throw ToolFailure("ELEMENT_STALE", "Drag-to match has no live frame.")
        }
        to = c
    } else {
        (to, _) = try dragPoint(elementId: toId, x: a.double("x1") ?? a.double("to_x"), y: a.double("y1") ?? a.double("to_y"), session: session)
    }
    let pid = fromMeta?.pid ?? workingPid(a, session: session)
    try denyCheck(a, pid: pid, meta: fromMeta)
    EventPoster.drag(from: from, to: to, pid: pid)
    var obj: [String: Any] = ["dragged": true,
                              "from": ["x": from.x, "y": from.y], "to": ["x": to.x, "y": to.y],
                              "snapshot_id": session.snapshotId]
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pid, bundleId: fromMeta?.bundleId)
    return outcome
}

// MARK: - scroll

func handleScroll(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    var pt: CGPoint
    var pid: pid_t
    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        pt = c; pid = meta.pid
    } else if let x = a.double("x"), let y = a.double("y") {
        pt = CGPoint(x: x, y: y)
        pid = workingPid(a, session: session)
    } else {
        pid = workingPid(a, session: session)
        let f = NSScreen.main?.frame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        pt = CGPoint(x: f.origin.x + f.width / 2, y: f.origin.y + f.height / 2)
    }
    let direction = (a.str("direction") ?? "down").lowercased()
    let lines = min(max(Int(a.double("lines") ?? a.double("amount") ?? 5), 1), 100)
    var dx = 0, dy = 0
    switch direction {
    case "down": dy = -lines
    case "up": dy = lines
    case "left": dx = -lines
    case "right": dx = lines
    default: throw Err.invalidParams("direction must be up|down|left|right.")
    }
    EventPoster.scroll(at: pt, pid: pid, dxLines: dx, dyLines: dy)
    var outcome = ToolOutcome(object: ["scrolled": true, "direction": direction, "lines": lines,
                                "x": pt.x, "y": pt.y, "pid": Int(pid), "snapshot_id": session.snapshotId])
    appendReturnState(a, session: session, into: &outcome, pid: pid, bundleId: bundleOfPid(pid))
    return outcome
}

// MARK: - set_value

func handleSetValue(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    guard a["value"] != nil else { throw Err.invalidParams("set_value needs a value (string|number|boolean).") }
    guard let (eid, el, meta) = try resolveTarget(a, session: session) else {
        throw Err.invalidParams("set_value needs element_id or match.")
    }
    if meta.isSecure && !Safety.secureInputAllowed {
        throw ToolFailure("SAFETY_SECURE_FIELD", "Refusing to set a secure (password) field. (COREUSE_ALLOW_SECURE_FIELD_INPUT=1 overrides for throwaway credentials.)")
    }
    try denyCheck(a, pid: meta.pid, meta: meta)
    try Safety.requireConfirmIfDestructive(title: meta.title, confirm: a.bool("confirm"))

    let raw = a["value"]!
    var via = "ax"
    do {
        var err: AXError = .actionUnsupported
        if let b = raw as? Bool, meta.role == "AXCheckBox" {
            err = AX.setAttr(el, kAXValueAttribute, NSNumber(value: b) as CFTypeRef)
        } else if let n = raw as? NSNumber {
            err = AX.setAttr(el, kAXValueAttribute, n as CFTypeRef)
        } else if let s = raw as? String {
            err = AX.setAttr(el, kAXValueAttribute, s as CFString)
        } else {
            throw Err.invalidParams("value must be a string, number, or boolean.")
        }
        if err != .success {
            // Fallback for text-like fields: focus + select-all + unicode type.
            guard let s = raw as? String else {
                throw ToolFailure("ACTION_UNSUPPORTED",
                    "AX value-set failed (\(err.rawValue)) for role \(meta.role) and the value is not text to fall back to typing.",
                    details: ["element_id": eid, "role": meta.role])
            }
            _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
            _ = AppLifecycle.activate(pid: meta.pid, waitMs: 150)
            EventPoster.pressKey(vk: 0, flags: [.maskCommand], pid: meta.pid) // Cmd+A
            EventPoster.typeUnicode(s, pid: meta.pid)
            via = "focused-type"
        }
    }

    var valueChars = -1
    if let s = raw as? String { valueChars = s.count }
    var obj: [String: Any] = ["set": true, "via": via, "element_id": eid,
                              "value_chars": valueChars, "snapshot_id": session.snapshotId,
                              "generation": session.generation]
    if a.bool("submit") {
        let liveActions = meta.actions.isEmpty ? AX.actionNames(el) : meta.actions
        if via == "ax", liveActions.contains("AXConfirm") {
            _ = AX.perform(el, kAXConfirmAction)
        } else {
            EventPoster.pressKey(vk: 36, flags: [], pid: meta.pid) // Return
        }
        obj["submitted"] = true as Any
    }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: meta.pid, bundleId: meta.bundleId)
    return outcome
}

// MARK: - select_text

func handleSelectText(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    guard let (eid, el, meta) = try resolveTarget(a, session: session) else {
        throw Err.invalidParams("select_text needs element_id or match.")
    }
    _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
    var obj: [String: Any] = ["selected": true, "element_id": eid, "snapshot_id": session.snapshotId]
    if let start = a.int("start") {
        let valueLen = AX.valueString(el)?.count ?? 0
        let len = a.int("length") ?? max(0, valueLen - start)
        var range = CFRange(location: start, length: len)
        var done = false
        withUnsafeMutablePointer(to: &range) { p in
            if let axv = AXValueCreate(.cfRange, UnsafeRawPointer(p)) {
                done = AX.setAttr(el, kAXSelectedTextRangeAttribute, axv) == .success
            }
        }
        if done {
            obj["via"] = "ax-range"; obj["start"] = start; obj["length"] = len
            var outcome = ToolOutcome(object: obj)
            appendReturnState(a, session: session, into: &outcome, pid: meta.pid, bundleId: meta.bundleId)
            return outcome
        }
        obj["note"] = "AX range selection unsupported for this element; fell back to select-all."
    }
    _ = AppLifecycle.activate(pid: meta.pid, waitMs: 150)
    EventPoster.pressKey(vk: 0, flags: [.maskCommand], pid: meta.pid) // Cmd+A
    obj["via"] = "cmd+a"
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: meta.pid, bundleId: meta.bundleId)
    return outcome
}

// MARK: - close_window

func handleCloseWindow(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    let app = try resolveAppArg(a)
    let appEl = AX.appElement(pid: app.pid)
    let windows = AX.elements(AX.copyAttr(appEl, kAXWindowsAttribute))
    guard !windows.isEmpty else {
        throw ToolFailure("WINDOW_NOT_FOUND", "\(app.name) has no AX windows to close.")
    }
    var idx = a.int("window_index") ?? windows.firstIndex(where: { AX.boolAttr($0, kAXMainAttribute, default: false) }) ?? 0
    if idx < 0 || idx >= windows.count { idx = 0 }
    let win = windows[idx]
    let title = AX.str(win, kAXTitleAttribute) ?? ""
    let targetFrame = AX.frame(win)
    func windowGone() -> Bool {
        Thread.sleep(forTimeInterval: 0.2)
        let now = AX.elements(AX.copyAttr(appEl, kAXWindowsAttribute))
        if now.count < windows.count { return true }
        for w in now {
            let t = AX.str(w, kAXTitleAttribute) ?? ""
            if t == title, let f = AX.frame(w), let tf = targetFrame,
               abs(f.origin.x - tf.origin.x) < 2, abs(f.origin.y - tf.origin.y) < 2 { return false }
        }
        return true
    }
    var via: String? = nil
    // Strategy 1: the window's own AXClose action (verified: presses that are
    // ignored in the background must not report success).
    if AX.actionNames(win).contains("AXClose") {
        if AX.perform(win, "AXClose") == .success, windowGone() { via = "ax-close" }
    }
    // Strategy 2: close-button candidates in the window subtree (BFS depth 10):
    // subrole AXCloseButton, then description "close", then traffic-light geometry.
    if via == nil {
        struct Item { let el: AXUIElement; let depth: Int }
        var queue: [Item] = AX.children(win).map { Item(el: $0, depth: 1) }
        var head = 0
        var subroleBtns: [AXUIElement] = []
        var descBtns: [AXUIElement] = []
        var cornerBtns: [(Double, AXUIElement)] = []
        while head < queue.count {
            let item = queue[head]; head += 1
            if (AX.str(item.el, kAXRoleAttribute) ?? "") == "AXButton" {
                let sub = AX.str(item.el, kAXSubroleAttribute) ?? ""
                if sub == "AXCloseButton" { subroleBtns.append(item.el) }
                else {
                    let d = (AX.str(item.el, kAXDescriptionAttribute) ?? "").lowercased()
                    if d == "close" || d.contains("close") { descBtns.append(item.el) }
                    else if let wf = targetFrame, let f = AX.frame(item.el),
                            f.minX >= wf.minX, f.minX < wf.minX + 28,
                            f.minY >= wf.minY, f.minY < wf.minY + 28,
                            f.width <= 32, f.height <= 32, f.width > 0 {
                        cornerBtns.append((f.minX + f.minY, item.el))
                    }
                }
            }
            if item.depth < 10 {
                for kid in AX.children(item.el) { queue.append(Item(el: kid, depth: item.depth + 1)) }
            }
        }
        cornerBtns.sort { $0.0 < $1.0 }
        let attempts: [(AXUIElement, String)] =
            subroleBtns.map { ($0, "ax-close-button") } +
            descBtns.map { ($0, "ax-close-desc-button") } +
            cornerBtns.prefix(4).map { ($0.1, "ax-close-corner-button") }
        for (btn, kind) in attempts {
            if AX.perform(btn, kAXPressAction) == .success, windowGone() { via = kind; break }
        }
    }
    guard let how = via else {
        throw ToolFailure("ACTION_UNSUPPORTED",
            "Window \(idx) of \(app.name) did not close: AXClose/close-button presses were ignored (the app may need to be key — see background-operation work). Nothing was closed.",
            details: ["window_index": idx, "title": title])
    }
    let obj: [String: Any] = ["closed": true, "via": how, "window_index": idx,
                              "title": title, "pid": Int(app.pid), "snapshot_id": session.snapshotId]
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: app.pid, bundleId: app.bundleId)
    return outcome
}

// MARK: - type_text

func handleTypeText(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    guard let text = a.str("text") else { throw Err.invalidParams("type_text needs text.") }

    if a.bool("replace"), a.str("element_id") != nil || a.dict("match") != nil {
        var sub = a
        sub["value"] = text
        return try handleSetValue(sub)
    }

    var pid: pid_t
    var meta: ElementMeta? = nil
    if let (eid, el, m) = try resolveTarget(a, session: session) {
        _ = eid
        if m.isSecure && !Safety.secureInputAllowed { throw ToolFailure("SAFETY_SECURE_FIELD", "Refusing to type into a secure (password) field. (COREUSE_ALLOW_SECURE_FIELD_INPUT=1 overrides for throwaway credentials.)") }
        try denyCheck(a, pid: m.pid, meta: m)
        _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
        meta = m
        pid = m.pid
    } else if a["pid"] != nil || a["app"] != nil {
        let app = try resolveAppArg(a)
        try denyCheck(a, pid: app.pid)
        pid = app.pid
        if let fel = AX.focusedElement(pid: pid),
           (AX.str(fel, kAXSubroleAttribute) ?? "") == "AXSecureTextFieldSubrole" {
            throw ToolFailure("SAFETY_SECURE_FIELD", "The focused element in '\(app.name)' looks like a secure field. Refusing to type; pass element_id for a normal field.")
        }
    } else {
        pid = workingPid(a, session: session)
    }

    if a.bool("activate") { _ = AppLifecycle.activate(pid: pid, waitMs: 150) }
    EventPoster.typeUnicode(text, pid: pid)
    if a.bool("submit") {
        EventPoster.pressKey(vk: 36, flags: [], pid: pid)
    }
    var obj: [String: Any] = ["typed": true, "chars": text.count, "via": "events",
                              "pid": Int(pid), "snapshot_id": session.snapshotId]
    if let eid = a.str("element_id") { obj["element_id"] = eid }
    if a.bool("submit") { obj["submitted"] = true as Any }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pid, bundleId: meta?.bundleId ?? bundleOfPid(pid))
    return outcome
}

// MARK: - press_key

func handlePressKey(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    if let keys = a["keys"] as? [String], !keys.isEmpty {
        let pid0: pid_t = (a["pid"] != nil || a["app"] != nil) ? try resolveAppArg(a).pid : workingPid(a, session: session)
        try denyCheck(a, pid: pid0)
        for k in keys {
            guard let p0 = KeyCodes.parse(k) else {
                throw ToolFailure("INVALID_PARAMS", "Unknown key '\(k)' in sequence. \(KeyCodes.supportedHint)")
            }
            if KeyCodes.isDestructiveChord(vk: p0.vk, flags: p0.flags), !a.bool("confirm") {
                throw ToolFailure("SAFETY_CONFIRM_REQUIRED", "'\(k)' is a quit/lock chord. Re-issue with confirm=true if intended.")
            }
            EventPoster.pressKey(vk: p0.vk, flags: p0.flags, pid: pid0)
        }
        var outcome = ToolOutcome(object: ["pressed": true, "sequence": keys, "count": keys.count, "pid": Int(pid0), "snapshot_id": session.snapshotId])
        appendReturnState(a, session: session, into: &outcome, pid: pid0, bundleId: bundleOfPid(pid0))
        return outcome
    }
    guard let key = a.str("key") else { throw Err.invalidParams("press_key needs key (or keys array).") }
    var parsedOpt = KeyCodes.parse(key)
    if let mods = a["modifiers"] as? [String], !mods.isEmpty {
        var extra: CGEventFlags = []
        for m in mods {
            switch m.lowercased() {
            case "cmd", "command", "meta": extra.insert(.maskCommand)
            case "ctrl", "control": extra.insert(.maskControl)
            case "alt", "option": extra.insert(.maskAlternate)
            case "shift": extra.insert(.maskShift)
            case "fn": extra.insert(.maskSecondaryFn)
            default: throw Err.invalidParams("Unknown modifier '\(m)'. Use cmd|shift|alt|ctrl|fn.")
            }
        }
        if let p = parsedOpt { parsedOpt = (p.vk, p.flags.union(extra)) }
    }
    guard let parsed = parsedOpt else {
        throw ToolFailure("INVALID_PARAMS", "Unknown key '\(key)'. \(KeyCodes.supportedHint)",
                          details: ["supported": KeyCodes.supportedHint])
    }
    if KeyCodes.isDestructiveChord(vk: parsed.vk, flags: parsed.flags), !a.bool("confirm") {
        throw ToolFailure("SAFETY_CONFIRM_REQUIRED",
            "'\(key)' is a quit/lock chord. Re-issue with confirm=true if intended.")
    }
    let pid: pid_t
    if a["pid"] != nil || a["app"] != nil {
        pid = try resolveAppArg(a).pid
    } else {
        pid = workingPid(a, session: session)
    }
    try denyCheck(a, pid: pid)
    EventPoster.pressKey(vk: parsed.vk, flags: parsed.flags, pid: pid)
    var obj: [String: Any] = ["pressed": true, "key": key, "vk": Int(parsed.vk),
                              "pid": Int(pid), "snapshot_id": session.snapshotId]
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pid, bundleId: bundleOfPid(pid))
    return outcome
}
