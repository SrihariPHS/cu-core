import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

# ---------- KeyCodes: uppercase detection on RAW token ----------
patch("KeyCodes.swift", [(
"""        let parts = raw.split(separator: "+", omittingEmptySubsequences: false)
            .map { $0.trimmingCharacters(in: .whitespaces).lowercased() }
            .filter { !$0.isEmpty }""",
"""        let rawParts = raw.split(separator: "+", omittingEmptySubsequences: false)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        let parts = rawParts.map { $0.lowercased() }"""),
(
"""        var flags: CGEventFlags = []
        var keyToken: String? = nil
        for p in parts {""",
"""        var flags: CGEventFlags = []
        var keyToken: String? = nil
        var keyTokenRaw: String? = nil
        for (pi, p) in parts.enumerated() {"""),
(
"""            default:
                guard keyToken == nil else { return nil }
                keyToken = p
            }""",
"""            default:
                guard keyToken == nil else { return nil }
                keyToken = p
                keyTokenRaw = rawParts[pi]
            }"""),
(
"""        if tok.count == 1, let c = tok.first {
            if let vk = letters[c] ?? digits[c] ?? punct[c] {
                var f = flags
                if c.isUppercase { f.insert(.maskShift) }
                return (vk, f)
            }
            return nil
        }""",
"""        if tok.count == 1, let c = tok.first {
            if let vk = letters[c] ?? digits[c] ?? punct[c] {
                var f = flags
                // Uppercase detection must use the RAW token (parts are lowercased).
                if (keyTokenRaw ?? "").contains(where: { $0.isUppercase }) { f.insert(.maskShift) }
                return (vk, f)
            }
            return nil
        }""")])

# ---------- AXClient: windows[] index+window_id, truncated_reason ----------
patch("AXClient.swift", [(
"""struct WalkOutput {
    var records: [ElementRecord] = []
    var windows: [[String: Any]] = []
    var truncated: Bool = false
    var dropped: Int = 0     // queued-but-unvisited lower bound when truncated
    var matched: Int = 0     // filter matches seen during walk
}""",
"""struct WalkOutput {
    var records: [ElementRecord] = []
    var windows: [[String: Any]] = []
    var truncated: Bool = false
    var truncatedReason: String? = nil // scan_cap | match_limit | walk_timeout
    var dropped: Int = 0     // queued-but-unvisited lower bound when truncated
    var matched: Int = 0     // filter matches seen during walk
}"""),
(
"""        var out = WalkOutput()
        for w in roots {""",
"""        var out = WalkOutput()
        for (wi, w) in roots.enumerated() {"""),
(
"""            if let main = AX.copyAttr(w, kAXMainAttribute) as? NSNumber { win["main"] = main.boolValue }
            out.windows.append(win)""",
"""            if let main = AX.copyAttr(w, kAXMainAttribute) as? NSNumber { win["main"] = main.boolValue }
            win["index"] = wi
            let wid = Background.windowID(of: w)
            if wid > 0 { win["window_id"] = Int(wid) }
            out.windows.append(win)"""),
(
"""            if seq >= scanCap {
                out.truncated = true; out.dropped = frontier.count; break
            }
            if filterActive && matches >= matchLimit {
                out.truncated = true; out.dropped = frontier.count; break
            }
            if seq > 0 && Date() > deadline {
                out.truncated = true; out.dropped = frontier.count; break
            }""",
"""            if seq >= scanCap {
                out.truncated = true; out.truncatedReason = "scan_cap"; out.dropped = frontier.count; break
            }
            if filterActive && matches >= matchLimit {
                out.truncated = true; out.truncatedReason = "match_limit"; out.dropped = frontier.count; break
            }
            if seq > 0 && Date() > deadline {
                out.truncated = true; out.truncatedReason = "walk_timeout"; out.dropped = frontier.count; break
            }"""),
(
"""            if aborted {
                out.truncated = true; out.dropped = frontier.count; break
            }""",
"""            if aborted {
                out.truncated = true; out.truncatedReason = "walk_timeout"; out.dropped = frontier.count; break
            }"""),
(
"""            if !consumedAll {
                out.truncated = true
                out.dropped = next.count
                break
            }""",
"""            if !consumedAll {
                out.truncated = true
                out.truncatedReason = out.truncatedReason ?? "scan_cap"
                out.dropped = next.count
                break
            }""")])

# ---------- Tools: stamp helper, truncated_reason in result, window_index validation, activate throw, wait clamp, schema texts ----------
patch("Tools.swift", [(
"""func handleGetAppState(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let app = try resolveAppArg(a)
    let session = sessionOf(a)
    return ToolOutcome(object: snapshotObject(session: session, app: app, a: a, forceFresh: a.bool("force_fresh")))
}""",
"""func handleGetAppState(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let app = try resolveAppArg(a)
    if let wi = a.int("window_index") ?? a.int("window") {
        let wc = AX.elements(AX.copyAttr(AX.appElement(pid: app.pid), kAXWindowsAttribute)).count
        if wc > 0 && (wi < 0 || wi >= wc) {
            throw ToolFailure("WINDOW_NOT_FOUND",
                "window_index \\(wi) out of range for \\(app.name) (\\(wc) window(s)).",
                details: ["window_index": wi, "window_count": wc])
        }
    }
    let session = sessionOf(a)
    return ToolOutcome(object: snapshotObject(session: session, app: app, a: a, forceFresh: a.bool("force_fresh")))
}

/// Stamp post-action snapshot identity onto an outcome (top-level snapshot_id
/// always reflects the LATEST snapshot, incl. match/return_state internals).
func stampOutcome(_ outcome: inout ToolOutcome, session: SessionState) {
    if session.generation > 0 {
        outcome.object["snapshot_id"] = session.snapshotId
        outcome.object["generation"] = session.generation
    }
}"""),
(
"""    let result: [String: Any] = [""",
"""    var result: [String: Any] = ["""),
(
"""    session.snapCache[cacheKey] = SnapCacheEntry(object: result, elements: session.elements,""",
"""    if walk.truncated, let reason = walk.truncatedReason { result["truncated_reason"] = reason }
    session.snapCache[cacheKey] = SnapCacheEntry(object: result, elements: session.elements,"""),
(
"""func handleActivateApp(_ a: [String: Any]) throws -> ToolOutcome {
    let r = try resolveAppArg(a)
    try denyCheck(a, pid: r.pid)
    let active = AppLifecycle.activate(pid: r.pid, waitMs: a.int("wait_ms") ?? 150)""",
"""func handleActivateApp(_ a: [String: Any]) throws -> ToolOutcome {
    let r = try resolveAppArg(a)
    try denyCheck(a, pid: r.pid)
    let active = AppLifecycle.activate(pid: r.pid, waitMs: a.int("wait_ms") ?? 150)
    if !active {
        throw ToolFailure("TIMEOUT", "\\(r.name) did not become frontmost within wait_ms.", details: ["pid": Int(r.pid), "is_active": false])
    }"""),
(
"""    if let ms = a.int("ms") {
        seconds = min(Double(ms) / 1000.0, 30.0)""",
"""    if let ms = a.int("ms") {
        seconds = min(max(Double(ms) / 1000.0, 0), 30.0)"""),
# per-step stamp in run_steps
(
"""            let outcome = try dispatchTool(tool, stepArgs)""",
"""            var outcome = try dispatchTool(tool, stepArgs)
            stampOutcome(&outcome, session: serverState.session(sessionId))"""),
# screenshot format validation + display_id + bundle gate
(
"""    let format = (a.str("format") ?? "png").lowercased()
    var img: CGImage
    var meta: [String: Any]
    if let wid = a.int("window_id") {
        (img, meta) = try Screenshotter.captureWindow(windowID: UInt32(max(wid, 0)), maxDimension: maxDim)
    } else if a["app"] != nil || a.int("pid") != nil {""",
"""    let format = (a.str("format") ?? "png").lowercased()
    guard format == "png" || format == "jpeg" else { throw Err.invalidParams("format must be png or jpeg.") }
    var img: CGImage
    var meta: [String: Any]
    if let wid = a.int("window_id") {
        (img, meta) = try Screenshotter.captureWindow(windowID: UInt32(max(wid, 0)), maxDimension: maxDim)
    } else if let did = a.int("display_id") {
        let displays = listDisplays()
        guard let di = displays.firstIndex(where: { ($0["display_id"] as? NSNumber)?.intValue == did }) else {
            throw ToolFailure("DISPLAY_NOT_FOUND", "No display with display_id \\(did). Use list_displays.")
        }
        (img, meta) = try Screenshotter.captureDisplay(index: di, maxDimension: maxDim)
    } else if a["app"] != nil || a.int("pid") != nil || a["bundle_id"] != nil {"""),
])
print("batch C3a done")
