import AppKit
import ApplicationServices
import Foundation

// Tool registry + dispatch. Tool names/params follow the incumbent munim-computer-use
// conventions (app / element_id / x,y points / return_state) so agents transfer directly;
// semantics adopt browse/browser lessons: generation-stamped snapshots, stale-id errors,
// truncated/dropped honesty counters, errors-as-data, verify-after-act.

struct ToolSpec {
    let name: String
    let description: String
    let schema: [String: Any]
}

func objSchema(_ props: [String: Any], required: [String] = []) -> [String: Any] {
    var s: [String: Any] = ["type": "object", "properties": props, "additionalProperties": true]
    if !required.isEmpty { s["required"] = required }
    return s
}
func p(_ type: String, _ desc: String) -> [String: Any] { ["type": type, "description": desc] }

let appProp = p("string", "App name, bundle id, or pid exactly as reported by list_apps, or \"frontmost\"")
let pidProp = p("integer", "Process id (alternative to app)")
let sessionProp = p("string", "Stable task/session id isolating element snapshots (default \"default\")")
let returnStateProp = p("boolean", "After acting, append a fresh get_app_state of the affected app under \"state\" so you can verify the result (ids from it replace prior ids)")
let stateQueryProp = p("string", "With return_state: only return elements (plus ancestors) whose role/title/description/value contains this text; retries briefly until matched (result carries state_query_matched)")
let settleProp = p("number", "Settle wait before return_state snapshot in ms (default 80, max 2000)")
let maxElementsProp = p("integer", "Snapshot size cap for return_state/match snapshots (default 800)")
let allowDeniedProp = p("boolean", "Override deny-list for this call (audited)")
let matchProp: [String: Any] = ["type": "object", "description": "Resolve the target server-side from a fresh snapshot of the app (from app/pid args or this session's last snapshot): {query?: string — matched case-insensitively against role/title/description/value (optional when role given); role?: string role substring; subrole?: string subrole substring (e.g. CloseButton); index?: int 0-based among ranked matches}. Saves a separate get_app_state before clicking. Ambiguous top-tier matches (no index) fail with MATCH_AMBIGUOUS listing candidates. NOTE: match resolution takes a fresh snapshot and expires any ids you were holding."]

let toolSpecs: [ToolSpec] = [
    ToolSpec(name: "check_permissions",
        description: "Report Accessibility + Screen Recording trust for the coreuse binary, with fix URLs. Call this first when a tool fails with PERMISSION_*.",
        schema: objSchema(["prompt": p("boolean", "If true, trigger the Accessibility prompt once")], required: [])),
    ToolSpec(name: "list_apps",
        description: "List running regular apps (or all with include_background): pid, bundle_id, name, is_active, is_hidden. Active app first.",
        schema: objSchema(["include_background": p("boolean", "Include accessory/background apps (default false)")], required: [])),
    ToolSpec(name: "list_displays",
        description: "List displays: index, frame/visible_frame in points, backing scale, main flag. Screenshot display indices refer to this list.",
        schema: objSchema([:], required: [])),
    ToolSpec(name: "launch_app",
        description: "Launch an app by bundle_id, name, or absolute .app path via LaunchServices (never shell). Returns when running (default wait 10s).",
        schema: objSchema(["app": appProp, "bundle_id": p("string", "Bundle id to launch"),
                           "name": p("string", "App name to launch"), "path": p("string", "Absolute .app path"),
                           "wait_seconds": p("number", "Wait for running process (default 10, max 30; 0 = start and return)")], required: [])),
    ToolSpec(name: "activate_app",
        description: "Bring a running app's windows to the foreground and give it keyboard focus.",
        schema: objSchema(["app": appProp, "pid": pidProp, "bundle_id": p("string", "Bundle id"),
                           "wait_ms": p("integer", "Poll until active (default 150)"), "allow_denied_app": p("boolean", "Override deny-list"), "session_id": sessionProp], required: [])),
    ToolSpec(name: "get_app_state",
        description: "Snapshot an app's accessibility tree: flat elements with ephemeral ids (e12), roles, titles, values (secure fields redacted), frames in points, and AX actions. Defaults to interactive controls only (like munim's outline); pass full=true for every element, or query=<text> to scan the whole tree for matches (query searches past max_elements — the cap is max MATCHES returned, at most 200). Results may carry cached:true + cache_age_ms (4s snapshot cache; pass force_fresh to bypass). Ids are valid only until the NEXT snapshot in this session (match/return_state also snapshot internally) — re-snapshot after acting to verify. truncated/truncated_reason/dropped_queued say when the walk budget bit.",
        schema: objSchema(["app": appProp, "pid": pidProp, "bundle_id": p("string", "Bundle id"),
                           "session_id": sessionProp,
                           "max_elements": p("integer", "Walk budget (default 1000, max 5000)"),
                           "max_depth": p("integer", "Tree depth cap (default 14, max 20)"),
                           "query": p("string", "Only return elements (plus ancestors) whose role/title/description/value contains this text"),
                           "interactive_only": p("boolean", "Only return interactive controls (plus ancestors)"),
                           "prune_layout": p("boolean", "Hide pure-layout nodes (AXGroup with no title/actions/value)"),
                           "window_index": p("integer", "Limit to one window, 0-based"),
                           "window": p("integer", "Alias of window_index"),
                           "full": p("boolean", "Return every element (default false = interactive-only outline)"),
                           "detailed": p("boolean", "Include help/identifier/action attributes (slower walk)"),
                           "force_fresh": p("boolean", "Bypass the 4s snapshot cache and always re-walk")], required: [])),
    ToolSpec(name: "click",
        description: "Click by element_id (AXPress when available — background-safe, no focus theft) or screen x/y points. Falls back to synthetic mouse events at the element's live center. Destructive-titled elements require confirm=true. Add return_state to verify in the same call.",
        schema: objSchema(["element_id": p("string", "Element id from the latest get_app_state"), "x": p("number", "Screen x in points (with y, no element_id)"),
                           "y": p("number", "Screen y in points"), "pid": pidProp, "button": p("string", "left|right|middle (default left)"),
                           "double": p("boolean", "Double-click"), "confirm": p("boolean", "Confirm destructive action"),
                           "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp], required: [])),
    ToolSpec(name: "right_click",
        description: "Right-click by element_id (AXShowMenu when available) or x/y points.",
        schema: objSchema(["element_id": p("string", "Element id from get_app_state"), "x": p("number", "Screen x"), "y": p("number", "Screen y"),
                           "pid": pidProp, "confirm": p("boolean", "Confirm destructive action"), "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp], required: [])),
    ToolSpec(name: "hover",
        description: "Move the pointer over an element (or x/y point) without clicking — opens menus/tooltips; follow with get_app_state to see what appeared.",
        schema: objSchema(["element_id": p("string", "Element id"), "x": p("number", "Screen x"), "y": p("number", "Screen y"),
                           "pid": pidProp, "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp], required: [])),
    ToolSpec(name: "drag",
        description: "Drag from an element/coordinate to an element/coordinate (synthetic mouse drag with interpolated moves).",
        schema: objSchema(["element_id": p("string", "Start element id"), "from_element_id": p("string", "Start element id"),
                           "to_element_id": p("string", "End element id (or use x1/y1)"), "x": p("number", "Start x"), "y": p("number", "Start y"),
                           "x1": p("number", "End x"), "y1": p("number", "End y"), "pid": pidProp, "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp, "to_match": matchProp], required: [])),
    ToolSpec(name: "scroll",
        description: "Scroll with the wheel over an element/point/page. direction up|down|left|right (default down), lines default 5.",
        schema: objSchema(["element_id": p("string", "Element to scroll over"), "x": p("number", "Screen x"), "y": p("number", "Screen y"),
                           "direction": p("string", "up|down|left|right"), "lines": p("number", "Wheel lines (default 5)"),
                           "pid": pidProp, "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp], required: [])),
    ToolSpec(name: "set_value",
        description: "Set an element's value via AX (text fields, checkboxes 1/0, sliders). Replaces content — use type_text to append. Secure fields are refused. submit=true presses Return after.",
        schema: objSchema(["element_id": p("string", "Element id from get_app_state"), "value": ["description": "string|number|boolean value to set"],
                           "submit": p("boolean", "Press Return after setting"), "confirm": p("boolean", "Confirm destructive action"),
                           "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp], required: ["value"])),
    ToolSpec(name: "select_text",
        description: "Select text in a field: with start/length selects that character range via AX; otherwise selects all (Cmd+A) in the focused field.",
        schema: objSchema(["element_id": p("string", "Element id"), "start": p("integer", "0-based character offset"),
                           "length": p("integer", "Character count (default: to end of value)"), "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp], required: [])),
    ToolSpec(name: "type_text",
        description: "Type literal text into an element (focused first) or the focused field of pid/app. Background-first: AX caret insertion (verified by readback), else real keystrokes in a focus-without-raise window-key session — frontmost never changes unless activate:true. Appends; replace=true AX-sets instead. Secure fields refused. submit=true appends Return.",
        schema: objSchema(["text": p("string", "Text to type"), "element_id": p("string", "Element to focus first"),
                           "pid": pidProp, "replace": p("boolean", "AX-set (replace) instead of typing"),
                           "submit": p("boolean", "Press Return after"), "activate": p("boolean", "Bring app to front first (default false; AX focus + pid-posted typing usually suffices)"), "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp, "match": matchProp, "app": appProp, "bundle_id": p("string", "Bundle id (target app for match/element resolution)"), "allow_denied_app": allowDeniedProp], required: ["text"])),
    ToolSpec(name: "press_key",
        description: "Press a key or chord: single characters, named keys (return tab escape space delete backspace forwarddelete up/down/left/right home end pageup pagedown f1-f12), modifiers with '+' (cmd+shift+t). cmd+q requires confirm=true. Background-safe: window-stamped pid events inside a focus-without-raise session first, then the app's own menu item as fallback; Return/Escape may use the focused element's confirm/cancel. Window-creating chords (cmd+n/o/t) can transiently front the target app in AppKit — coreuse detects this and restores frontmost before returning (see via suffix +front-restored).",
        schema: objSchema(["key": p("string", "Key name or chord"), "keys": ["type": "array", "description": "Sequence of chords to press in order within this one call", "items": ["type": "string"]], "pid": pidProp, "app": appProp,
                           "confirm": p("boolean", "Confirm quit/lock chords"), "allow_denied_app": p("boolean", "Override deny-list"), "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp], required: [])),
    ToolSpec(name: "close_window",
        description: "Close one of an app's windows via its AXClose action (background-safe; prompts like Save remain the app's own dialog — follow with get_app_state). Falls back to pressing the window's close button. window_index 0-based (default: main window).",
        schema: objSchema(["app": appProp, "pid": pidProp, "bundle_id": p("string", "Bundle id"),
                           "window_index": p("integer", "Which window to close (default main/first)"), "activate": p("boolean", "Allow transient activate-restore last resort if background presses are ignored (frontmost restored before return)"), "strict_background": p("boolean", "Never transiently activate (default false; tier-3 also needs activate:true)"), "session_id": sessionProp, "return_state": returnStateProp, "state_query": stateQueryProp, "settle_ms": settleProp, "max_elements": maxElementsProp], required: [])),
    ToolSpec(name: "screenshot",
        description: "Capture a display (default), an app's largest window (app/pid), or a window_id, via ScreenCaptureKit. Requires Screen Recording permission. AX/CGEvent coordinates are points; this image is pixels — meta states both-relevant sizes. App/window captures of deny-listed apps (Settings/Keychain/password managers) require allow_denied_app=true.",
        schema: objSchema(["app": appProp, "pid": pidProp, "window_id": p("integer", "CG window id"),
                           "display": p("integer", "0-based display index from list_displays (default 0)"),
                           "format": p("string", "png (default) | jpeg"), "max_dimension": p("integer", "Cap longest side in pixels (default 1920)"), "allow_denied_app": allowDeniedProp], required: [])),
    ToolSpec(name: "zoom",
        description: "Capture a screen region (x0,y0)-(x1,y1 in points) and downscale to max_width pixels (default 1400). Region intersecting a deny-listed app's window requires allow_denied_app=true.",
        schema: objSchema(["x0": p("number", "Left edge"), "y0": p("number", "Top edge"), "x1": p("number", "Right edge"), "y1": p("number", "Bottom edge"),
                           "format": p("string", "png (default) | jpeg"), "max_width": p("integer", "Downscale width in pixels (default 1400)"), "allow_denied_app": allowDeniedProp], required: ["x0", "y0", "x1", "y1"])),
    ToolSpec(name: "wait",
        description: "Pause for seconds (default 1, max 30) or ms. Bounded sleep only — poll get_app_state for conditions (repeat polls hit the 4s cache unless force_fresh:true).",
        schema: objSchema(["seconds": p("number", "Seconds to wait (default 1, max 30)"), "ms": p("integer", "Milliseconds (overrides seconds)")], required: [])),
    ToolSpec(name: "run_steps",
        description: "Execute tool calls server-side in order (same safety gates per step), max 50, stop_on_error default true. Element ids stay coherent within the run if steps snapshot once. Images inside steps are summarized, not returned.",
        schema: objSchema(["steps": ["type": "array", "description": "Each: {tool, arguments}", "items": ["type": "object"]],
                           "stop_on_error": p("boolean", "Stop at first failing step (default true)"), "session_id": sessionProp], required: ["steps"])),
]

// MARK: - Dispatch

func dispatchTool(_ name: String, _ a: [String: Any]) throws -> ToolOutcome {
    switch name {
    case "check_permissions": return try handleCheckPermissions(a)
    case "list_apps": return ToolOutcome(object: ["apps": AppLifecycle.list(includeBackground: a.bool("include_background"))])
    case "list_displays": return ToolOutcome(object: ["displays": listDisplays()])
    case "launch_app": return try handleLaunchApp(a)
    case "activate_app": return try handleActivateApp(a)
    case "get_app_state": return try handleGetAppState(a)
    case "click": return try handleClick(a, forceButton: nil)
    case "right_click": return try handleClick(a, forceButton: "right")
    case "hover": return try handleHover(a)
    case "drag": return try handleDrag(a)
    case "scroll": return try handleScroll(a)
    case "set_value": return try handleSetValue(a)
    case "select_text": return try handleSelectText(a)
    case "type_text": return try handleTypeText(a)
    case "press_key": return try handlePressKey(a)
    case "screenshot": return try handleScreenshot(a)
    case "zoom": return try handleZoom(a)
    case "wait": return handleWait(a)
    case "close_window": return try handleCloseWindow(a)
    case "run_steps": return try handleRunSteps(a)
    default:
        throw ToolFailure("TOOL_NOT_FOUND", "Unknown tool '\(name)'.", details: ["tools": toolSpecs.map { $0.name }])
    }
}

func sessionOf(_ a: [String: Any]) -> SessionState {
    serverState.session(a.str("session_id") ?? "default")
}

func requireAX() throws {
    guard AXIsProcessTrusted() else { throw Err.accessibility() }
}

func resolveAppArg(_ a: [String: Any]) throws -> ResolvedApp {
    let pidArg: pid_t? = a.int("pid").map { pid_t($0) }
    return try AppLifecycle.resolve(appArg: a["app"], pidArg: pidArg, bundleArg: a.str("bundle_id"))
}

func listDisplays() -> [[String: Any]] {
    NSScreen.screens.enumerated().map { i, s in
        var o: [String: Any] = [
            "index": i,
            "name": s.localizedName,
            "frame": ["x": s.frame.origin.x, "y": s.frame.origin.y, "w": s.frame.width, "h": s.frame.height],
            "visible_frame": ["x": s.visibleFrame.origin.x, "y": s.visibleFrame.origin.y, "w": s.visibleFrame.width, "h": s.visibleFrame.height],
            "scale": s.backingScaleFactor,
            "main": s == NSScreen.main,
        ]
        if let n = s.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber {
            o["display_id"] = n.uint32Value
        }
        return o
    }
}

// MARK: - Lifecycle handlers

func handleCheckPermissions(_ a: [String: Any]) throws -> ToolOutcome {
    var trusted = AXIsProcessTrusted()
    if a.bool("prompt", default: false) && !trusted {
        let opts: [String: Any] = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true]
        trusted = AXIsProcessTrustedWithOptions(opts as CFDictionary)
    }
    var sr = Screenshotter.hasPermission()
    if !sr && a.bool("prompt", default: false) { sr = Screenshotter.requestPermission() }
    return ToolOutcome(object: [
        "accessibility": trusted,
        "screen_recording": sr,
        "binary": CommandLine.arguments.first ?? "coreuse",
        "accessibility_settings_url": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
        "screen_recording_settings_url": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
        "note": "Grants bind to this binary's code signature; ad-hoc rebuilds change the CDHash and require re-granting.",
    ])
}

func handleLaunchApp(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let wait = min(max(a.double("wait_seconds") ?? 10, 0), 30)
    let appStr = a.str("bundle_id") ?? a.str("name") ?? a.str("app")
    let isBundle = a.str("bundle_id") != nil || (appStr?.contains(".") ?? false)
    let r = try AppLifecycle.launch(bundleId: isBundle ? appStr : nil,
                                    name: isBundle ? nil : (a.str("path") == nil ? appStr : nil),
                                    path: a.str("path"), waitSeconds: wait, activate: a.bool("activate"),
                                    allowDenied: a.bool("allow_denied_app"))
    // Warm the snapshot cache ASYNC (munim builds its tree observer-side during
    // the launch wait; we mirror that off the caller's thread so launch_app
    // itself stays fast). snapshotObject is lock-serialized per session, so a
    // state call issued immediately after launch queues behind the warm walk
    // and then cache-hits.
    if wait > 0 {
        let sess = sessionOf(a)
        let appCopy = r
        DispatchQueue.global(qos: .utility).async {
            _ = snapshotObject(session: sess, app: appCopy, a: ["max_elements": 800])
        }
    }
    var o: [String: Any] = ["pid": Int(r.pid), "name": r.name, "is_active": r.isActive, "running": true,
                            "alreadyRunning": r.alreadyRunning, "windowSeen": r.windowSeen, "waitedMs": r.waitedMs]
    if let b = r.bundleId { o["bundle_id"] = b }
    return ToolOutcome(object: o)
}

func handleActivateApp(_ a: [String: Any]) throws -> ToolOutcome {
    let r = try resolveAppArg(a)
    try denyCheck(a, pid: r.pid)
    let active = AppLifecycle.activate(pid: r.pid, waitMs: a.int("wait_ms") ?? 150)
    if !active {
        throw ToolFailure("TIMEOUT", "\(r.name) did not become frontmost within wait_ms.", details: ["pid": Int(r.pid), "is_active": false])
    }
    var o: [String: Any] = ["pid": Int(r.pid), "name": r.name, "is_active": active]
    if let b = r.bundleId { o["bundle_id"] = b }
    return ToolOutcome(object: o)
}

// MARK: - Observation

/// Cache key for a snapshot of `pid` under args `a`. Shared by
/// snapshotObject and return_state preservation so the preserved key
/// always matches the key snapshotObject stored under.
func snapCacheKey(pid: pid_t, a: [String: Any]) -> String {
    let maxElements = min(max(a.int("max_elements") ?? 800, 1), 5000)
    let maxDepth = min(max(a.int("max_depth") ?? 14, 1), 20)
    let query0 = a.str("query")
    let interactiveOnly = a.bool("interactive_only") || (query0 == nil && !a.bool("full"))
    let rootIndex = a.int("window_index") ?? a.int("window") ?? -1
    return "\(pid)|\(rootIndex)|\(query0 ?? "")|\(interactiveOnly)|\(a.bool("detailed"))|\(a.bool("prune_layout"))|\(maxElements)|\(maxDepth)"
}

func snapshotObject(session: SessionState, app: ResolvedApp, a: [String: Any], forceFresh: Bool = false) -> [String: Any] {
    session.snapLock.lock(); defer { session.snapLock.unlock() }
    let maxElements = min(max(a.int("max_elements") ?? 800, 1), 5000)
    let maxDepth = min(max(a.int("max_depth") ?? 14, 1), 20)
    let prune = a.bool("prune_layout")
    let query0 = a.str("query")
    // Interactive-only outline by default (munim parity); query or full=true override.
    let interactiveOnly = a.bool("interactive_only") || (query0 == nil && !a.bool("full"))
    let cacheKey = snapCacheKey(pid: app.pid, a: a)
    // Snapshot cache (munim caches its tree via AX observers; we approximate
    // with a 4s TTL + invalidation on every mutating tool call).
    // return_state / match-resolution snapshots always pass forceFresh.
    if !forceFresh, let hit = session.snapCache[cacheKey],
       hit.generation == session.generation,
       Date().timeIntervalSince(hit.at) < 4.0 {
        session.elements = hit.elements
        session.meta = hit.meta
        session.lastPid = hit.lastPid
        session.lastBundleId = hit.lastBundleId
        var obj = hit.object
        obj["cached"] = true
        obj["cache_age_ms"] = Int(Date().timeIntervalSince(hit.at) * 1000)
        return obj
    }
    session.replaceSnapshot(pid: app.pid, bundleId: app.bundleId)
    let rootIndex = a.int("window_index") ?? a.int("window")
    let walk = AXWalk.walk(session: session, pid: app.pid, bundleId: app.bundleId,
                           maxElements: maxElements, maxDepth: maxDepth, pruneLayout: prune,
                           rootIndex: rootIndex, query: query0,
                           interactiveOnly: interactiveOnly, detailed: a.bool("detailed"))

    // Filtering keeps ids stable (store holds every walked element) and retains ancestors.
    let visible = walk.records.filter { !$0.pruned }
    var keepIds: Set<String>? = nil
    let query = query0
    if query != nil || interactiveOnly {
        let byId = Dictionary(uniqueKeysWithValues: visible.map { ($0.id, $0) })
        var seeds: Set<String> = []
        for r in visible {
            if let q = query {
                let hay = [r.role, r.title ?? "", r.desc ?? "", r.value ?? ""]
                if hay.contains(where: { $0.localizedCaseInsensitiveContains(q) }) { seeds.insert(r.id) }
            }
            if interactiveOnly && AXWalk.interactiveRoles.contains(r.role) { seeds.insert(r.id) }
        }
        var keep = seeds
        for id in seeds {
            var cur = byId[id]?.parentId
            while let p = cur { keep.insert(p); cur = byId[p]?.parentId }
        }
        keepIds = keep
    }
    let outRecords = visible.filter { keepIds?.contains($0.id) ?? true }

    var appObj: [String: Any] = ["pid": Int(app.pid), "name": app.name, "is_active": app.isActive]
    if let b = app.bundleId { appObj["bundle_id"] = b }
    var result: [String: Any] = [
        "app": appObj,
        "snapshot_id": session.snapshotId,
        "generation": session.generation,
        "truncated": walk.truncated,
        "dropped_queued": walk.dropped,
        "element_count": walk.records.count,
        "matched_count": walk.matched,
        "returned_count": outRecords.count,
        "content_untrusted": true,
        "windows": walk.windows,
        "elements": outRecords.map { $0.toObject() },
    ]
    if walk.truncated, let reason = walk.truncatedReason { result["truncated_reason"] = reason }
    session.snapCache[cacheKey] = SnapCacheEntry(object: result, elements: session.elements,
                                                  meta: session.meta, lastPid: session.lastPid,
                                                  lastBundleId: session.lastBundleId,
                                                  generation: session.generation, at: Date())
    return result
}

func handleGetAppState(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let app = try resolveAppArg(a)
    if let wi = a.int("window_index") ?? a.int("window") {
        let wc = AX.elements(AX.copyAttr(AX.appElement(pid: app.pid), kAXWindowsAttribute)).count
        if wc > 0 && (wi < 0 || wi >= wc) {
            throw ToolFailure("WINDOW_NOT_FOUND",
                "window_index \(wi) out of range for \(app.name) (\(wc) window(s)).",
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
}

/// Conditional settle (replaces the fixed return_state sleep): poll a cheap
/// AX fingerprint of `pid` every 20ms and return once two consecutive probes
/// agree (the shallow tree — window count/titles/child counts plus the
/// focused element — unchanged over ~40ms), or when the budget expires.
/// Indeterminate probes (AX unreadable) never count as settled, so an
/// explicit settle_ms still waits out its budget in that case. The session
/// generation is sampled too: a snapshot landing during settle (e.g. the
/// async launch warm-up) resets stability. Budget semantics unchanged:
/// settle_ms is a cap (default 80ms, max 2000ms), no longer a fixed sleep.
/// This is a shallow probe, not a walk: deep changes leaving windows/focus
/// untouched can still settle early — the state_query retries in
/// appendReturnState remain the guard for "wait until X appears".
func conditionalSettle(pid: pid_t, session: SessionState, settleMs: Double) {
    guard settleMs > 0 else { return }
    let deadline = Date().addingTimeInterval(settleMs / 1000.0)
    func fingerprint() -> String? {
        let appEl = AX.appElement(pid: pid)
        guard let raw = AX.copyAttr(appEl, kAXWindowsAttribute) else { return nil }
        let wins = AX.elements(raw)
        var parts = ["w\(wins.count)"]
        for w in wins.prefix(8) {
            parts.append(AX.str(w, kAXTitleAttribute) ?? "")
            parts.append("c\(AX.children(w).count)")
        }
        if let f = AX.focusedElement(pid: pid) {
            let v = AX.valueString(f) ?? ""
            parts.append(AX.str(f, kAXRoleAttribute) ?? "")
            parts.append("v\(v.count):\(v.prefix(200))")
        }
        return parts.joined(separator: "|")
    }
    var prev = fingerprint()
    var prevGen = session.generation
    var stable = 0
    while Date() < deadline {
        let remaining = deadline.timeIntervalSinceNow
        if remaining <= 0 { break }
        Thread.sleep(forTimeInterval: min(0.02, remaining))
        let gen = session.generation
        let cur = fingerprint()
        if gen == prevGen, let cur = cur, cur == prev {
            stable += 1
            if stable >= 2 { return }
        } else {
            stable = 0
        }
        prev = cur
        prevGen = gen
    }
}

/// munim-style return_state: fresh snapshot of `pid` stored under "state".
func appendReturnState(_ a: [String: Any], session: SessionState,
                       into outcome: inout ToolOutcome, pid: pid_t, bundleId: String?) {
    guard a.bool("return_state") else { return }
    guard let rna = AppLifecycle.runningApp(pid: pid) else { return }
    let desc = AppLifecycle.describe(rna)
    var snapArgs: [String: Any] = ["max_elements": a["max_elements"] ?? 800]
    if let q = a.str("state_query") { snapArgs["query"] = q }
    // Conditional settle so async UI can react (munim waits up to 2s; we
    // default to an 80ms budget, poll-probed by conditionalSettle, with up
    // to 2 re-checks when a state_query is given and hasn't matched yet).
    let settleMs = min(max(a.double("settle_ms") ?? 80, 0), 2000)
    conditionalSettle(pid: desc.pid, session: session, settleMs: settleMs)
    var snap = snapshotObject(session: session, app: desc, a: snapArgs, forceFresh: true)
    if let q = a.str("state_query") {
        func contains(_ snap: [String: Any]) -> Bool {
            guard let elems = snap["elements"] as? [[String: Any]] else { return false }
            return elems.contains { e in
                [e["role"] as? String ?? "", e["title"] as? String ?? "",
                 e["description"] as? String ?? "", e["value"] as? String ?? ""]
                    .contains { $0.localizedCaseInsensitiveContains(q) }
            }
        }
        var retries = 0
        while !contains(snap) && retries < 2 {
            retries += 1
            Thread.sleep(forTimeInterval: 0.25)
            snap = snapshotObject(session: session, app: desc, a: snapArgs, forceFresh: true)
        }
    }
    // Preserve this post-action snapshot across the mutating-cache clear
    // that dispatch performs after this handler returns (MCPServer /
    // run_steps), generation-pinned: snapshotObject's hit check still
    // requires entry.generation == session.generation, and a later
    // mutating call without return_state clears without reinserting.
    let key = snapCacheKey(pid: desc.pid, a: snapArgs)
    session.snapLock.lock()
    if let entry = session.snapCache[key], entry.generation == session.generation {
        outcome.preservedSnapshots = [(key: key, entry: entry)]
    }
    session.snapLock.unlock()
    outcome.object["state"] = snap
    _ = bundleId
}

// MARK: - Screenshot / zoom / wait

func handleScreenshot(_ a: [String: Any]) throws -> ToolOutcome {
    if !Screenshotter.hasPermission() {
        _ = Screenshotter.requestPermission()
        if !Screenshotter.hasPermission() { throw Err.screenRecording() }
    }
    let maxDim = min(max(a.int("max_dimension") ?? a.int("max_width") ?? 1920, 200), 4096)
    let format = (a.str("format") ?? "png").lowercased()
    guard format == "png" || format == "jpeg" else { throw Err.invalidParams("format must be png or jpeg.") }
    var img: CGImage
    var meta: [String: Any]
    if let wid = a.int("window_id") {
        (img, meta) = try Screenshotter.captureWindow(windowID: UInt32(max(wid, 0)), maxDimension: maxDim, allowDeniedApp: a.bool("allow_denied_app"))
    } else if let did = a.int("display_id") {
        let displays = listDisplays()
        guard let di = displays.firstIndex(where: { ($0["display_id"] as? NSNumber)?.intValue == did }) else {
            throw ToolFailure("DISPLAY_NOT_FOUND", "No display with display_id \(did). Use list_displays.")
        }
        (img, meta) = try Screenshotter.captureDisplay(index: di, maxDimension: maxDim)
    } else if a["app"] != nil || a.int("pid") != nil || a["bundle_id"] != nil {
        let app = try resolveAppArg(a)
        (img, meta) = try Screenshotter.captureAppWindow(pid: app.pid, bundleId: app.bundleId, maxDimension: maxDim, allowDeniedApp: a.bool("allow_denied_app"))
    } else {
        (img, meta) = try Screenshotter.captureDisplay(index: a.int("display") ?? 0, maxDimension: maxDim)
    }
    if format == "jpeg" { img = Screenshotter.downscale(img, maxWidth: maxDim) ?? img }
    let quality = min(max((a.double("quality") ?? 55) / 100.0, 0.05), 1.0)
    guard let data = format == "jpeg" ? Screenshotter.encodeJPEG(img, quality: CGFloat(quality)) : Screenshotter.encodePNG(img) else {
        throw ToolFailure("SCREENSHOT_FAILED", "Could not encode screenshot.")
    }
    meta["width_px"] = img.width
    meta["height_px"] = img.height
    meta["format"] = format
    if let s = NSScreen.main { meta["main_screen_scale"] = s.backingScaleFactor }
    if meta["target"] as? String == "display", let di = meta["display_index"] as? Int,
       NSScreen.screens.indices.contains(di) {
        let scr = NSScreen.screens[di]
        meta["display_frame"] = ["x": scr.frame.origin.x, "y": scr.frame.origin.y, "w": scr.frame.width, "h": scr.frame.height]
        meta["pixels_per_point"] = scr.backingScaleFactor
        meta["mapping_note"] = "Screenshot pixels -> screen points: point = display_origin + pixel / pixels_per_point"
    }
    return ToolOutcome(object: [:], imageData: data,
                       imageMime: format == "jpeg" ? "image/jpeg" : "image/png", imageMeta: meta)
}

func handleZoom(_ a: [String: Any]) throws -> ToolOutcome {
    if !Screenshotter.hasPermission() {
        _ = Screenshotter.requestPermission()
        if !Screenshotter.hasPermission() { throw Err.screenRecording() }
    }
    guard let x0 = a.double("x0"), let y0 = a.double("y0"), let x1 = a.double("x1"), let y1 = a.double("y1") else {
        throw Err.invalidParams("zoom needs numeric x0, y0, x1, y1 (points).")
    }
    let rect = CGRect(x: min(x0, x1), y: min(y0, y1), width: abs(x1 - x0), height: abs(y1 - y0))
    guard rect.width > 0, rect.height > 0 else { throw Err.invalidParams("zoom rect is empty.") }
    var img = try Screenshotter.captureRect(rect, allowDeniedApp: a.bool("allow_denied_app"))
    let maxW = min(max(a.int("max_width") ?? 1400, 100), 4096)
    if img.width > maxW { img = Screenshotter.downscale(img, maxWidth: maxW) ?? img }
    let format = (a.str("format") ?? "png").lowercased()
    guard let data = format == "jpeg" ? Screenshotter.encodeJPEG(img) : Screenshotter.encodePNG(img) else {
        throw ToolFailure("SCREENSHOT_FAILED", "Could not encode zoom capture.")
    }
    return ToolOutcome(object: [:], imageData: data,
                       imageMime: format == "jpeg" ? "image/jpeg" : "image/png",
                       imageMeta: ["target": "rect", "rect": ["x": rect.origin.x, "y": rect.origin.y, "w": rect.width, "h": rect.height],
                                   "width_px": img.width, "height_px": img.height, "format": format])
}

func handleWait(_ a: [String: Any]) -> ToolOutcome {
    let seconds: Double
    if let ms = a.int("ms") {
        seconds = min(max(Double(ms) / 1000.0, 0), 30.0)
    } else {
        seconds = min(max(a.double("seconds") ?? 1, 0), 30)
    }
    Thread.sleep(forTimeInterval: seconds)
    return ToolOutcome(object: ["waited_seconds": seconds])
}

func handleRunSteps(_ a: [String: Any]) throws -> ToolOutcome {
    guard let steps = a.arr("steps"), !steps.isEmpty else {
        throw Err.invalidParams("run_steps needs a non-empty steps array of {tool, arguments}.")
    }
    guard steps.count <= 50 else { throw Err.invalidParams("run_steps is capped at 50 steps (got \(steps.count)).") }
    let stopOnError = a.bool("stop_on_error", default: true)
    let sessionId = a.str("session_id") ?? "default"
    var results: [[String: Any]] = []
    var completed = 0
    var validationFailed = false
    for (i, raw) in steps.enumerated() {
        guard let step = raw as? [String: Any], let tool = step.str("tool") else {
            validationFailed = true
            results.append(["index": i, "ok": false, "error_code": "INVALID_PARAMS"])
            if stopOnError { break }
            continue
        }
        var stepArgs = step.dict("arguments") ?? step.dict("args") ?? [:] // munim uses `args`; accept both
        if stepArgs["session_id"] == nil { stepArgs["session_id"] = sessionId }
        let t0 = Date()
        do {
            if tool == "run_steps" { throw ToolFailure("INVALID_PARAMS", "Nested run_steps is not allowed.") }
            var outcome = try dispatchTool(tool, stepArgs)
            stampOutcome(&outcome, session: serverState.session(sessionId))
            let ms = Int(Date().timeIntervalSince(t0) * 1000)
            Audit.record(session: sessionId, tool: tool, args: stepArgs, ok: true, ms: ms)
            if mutatingTools.contains(tool), tool != "launch_app" { clearSnapCachePreserving(serverState.session(sessionId), preserving: outcome.preservedSnapshots) }
            var r: [String: Any] = ["index": i, "tool": tool, "ok": true, "result": outcome.object]
            if outcome.imageData != nil {
                r["result"] = ["image_omitted_in_run_steps": true, "meta": outcome.imageMeta]
            }
            results.append(r)
            completed += 1
        } catch let f as ToolFailure {
            let ms = Int(Date().timeIntervalSince(t0) * 1000)
            Audit.record(session: sessionId, tool: tool, args: stepArgs, ok: false, errorCode: f.code, ms: ms)
            if mutatingTools.contains(tool), tool != "launch_app" { clearSnapCache(serverState.session(sessionId)) }
            results.append(["index": i, "tool": tool, "ok": false,
                            "error_code": f.code, "error": f.message])
            if stopOnError { break }
        } catch {
            if mutatingTools.contains(tool), tool != "launch_app" { clearSnapCache(serverState.session(sessionId)) }
            results.append(["index": i, "tool": tool, "ok": false, "error_code": "INTERNAL",
                            "error": "\(error)"])
            if stopOnError { break }
        }
    }
    if completed == 0 && validationFailed {
        throw ToolFailure("INVALID_PARAMS", "run_steps: no steps executed — every step failed validation. See per-step results in the error details.")
    }
    var o: [String: Any] = ["results": results, "completed_steps": completed, "total_steps": steps.count]
    let session = serverState.session(sessionId)
    var preservedTop: PreservedSnapshots = []
    if a.bool("return_state"), session.lastPid > 0,
       let rna = AppLifecycle.runningApp(pid: session.lastPid), completed > 0 {
        var snapArgs: [String: Any] = ["max_elements": a["max_elements"] ?? 1000]
        if let q = a.str("state_query") { snapArgs["query"] = q }
        // Same conditional settle as appendReturnState (was: snapshot with
        // no settle at all, inconsistent with single-tool return_state).
        let settleMs = min(max(a.double("settle_ms") ?? 80, 0), 2000)
        conditionalSettle(pid: session.lastPid, session: session, settleMs: settleMs)
        let desc = AppLifecycle.describe(rna)
        o["state"] = snapshotObject(session: session, app: desc, a: snapArgs, forceFresh: true)
        let key = snapCacheKey(pid: desc.pid, a: snapArgs)
        session.snapLock.lock()
        if let entry = session.snapCache[key], entry.generation == session.generation {
            preservedTop = [(key: key, entry: entry)]
        }
        session.snapLock.unlock()
    }
    if session.generation > 0 { o["snapshot_id"] = session.snapshotId }
    var topOutcome = ToolOutcome(object: o)
    topOutcome.preservedSnapshots = preservedTop
    return topOutcome
}
