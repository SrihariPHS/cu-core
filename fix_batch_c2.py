import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

# ---------- AppLifecycle: CG-window launch readiness + no resolvable block ----------
patch("AppLifecycle.swift", [(
"""    static func waitForFirstWindow(pid: pid_t, timeout: Double) {
        guard timeout > 0 else { return }
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            let wins = AX.elements(AX.copyAttr(AX.appElement(pid: pid), kAXWindowsAttribute))
            if !wins.isEmpty { return }
            Thread.sleep(forTimeInterval: 0.025)
        }
    }""",
"""    static func waitForFirstWindow(pid: pid_t, timeout: Double) {
        // CGWindowList presence (no AX round-trip to a still-starting app):
        // agent-desktop-style early return at first window.
        guard timeout > 0 else { return }
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if let infos = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] {
                for info in infos {
                    let layer = (info[kCGWindowLayer as String] as? NSNumber)?.intValue ?? -1
                    let owner = (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? -1
                    if layer == 0 && owner == pid { return }
                }
            }
            Thread.sleep(forTimeInterval: 0.025)
        }
    }"""),
(
"""            if waitSeconds > 0 {
                waitForFirstWindow(pid: existing.processIdentifier, timeout: min(waitSeconds, 3))
                waitUntilResolvable(pid: existing.processIdentifier, timeout: 2)
            }
            return describe(existing)""",
"""            if waitSeconds > 0 {
                waitForFirstWindow(pid: existing.processIdentifier, timeout: min(waitSeconds, 3))
            }
            var d = describe(existing); d.alreadyRunning = true; return d"""),
(
"""            if launchedPid > 0, let a = runningApp(pid: launchedPid) {
                waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                waitUntilResolvable(pid: a.processIdentifier, timeout: 2)
                return describe(a)
            }""",
"""            if launchedPid > 0, let a = runningApp(pid: launchedPid) {
                waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                return describe(a)
            }"""),
(
"""            if let bid = cachedBid,
               let a = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first {
                waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                waitUntilResolvable(pid: a.processIdentifier, timeout: 2)
                return describe(a)
            }""",
"""            if let bid = cachedBid,
               let a = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first {
                waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                return describe(a)
            }"""),
(
"""struct ResolvedApp {
    var pid: pid_t
    var bundleId: String?
    var name: String
    var isActive: Bool
    var isHidden: Bool
}""",
"""struct ResolvedApp {
    var pid: pid_t
    var bundleId: String?
    var name: String
    var isActive: Bool
    var isHidden: Bool
    var alreadyRunning: Bool = false
}"""),
# list_apps total count for truncation transparency: change list() return via new helper
(
"""    static func list(includeBackground: Bool) -> [[String: Any]] {""",
"""    static func regularAppsCount(includeBackground: Bool) -> Int {
        NSWorkspace.shared.runningApplications.filter { includeBackground || $0.activationPolicy == .regular }.count
    }

    static func list(includeBackground: Bool) -> [[String: Any]] {""")])

# ---------- Actions: bundle gates, row-select gate, verified flags, replace guard ----------
patch("Actions.swift", [(
"""    } else if a["pid"] != nil || a["app"] != nil {
        let app = try resolveAppArg(a)
        try denyCheck(a, pid: app.pid)
        pid = app.pid""",
"""    } else if a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil {
        let app = try resolveAppArg(a)
        try denyCheck(a, pid: app.pid)
        pid = app.pid"""),
(
"""        let pid0: pid_t = (a["pid"] != nil || a["app"] != nil) ? try resolveAppArg(a).pid : workingPid(a, session: session)""",
"""        let pid0: pid_t = (a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil) ? try resolveAppArg(a).pid : workingPid(a, session: session)"""),
(
"""    if a["pid"] != nil || a["app"] != nil {
        pid = try resolveAppArg(a).pid""",
"""    if a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil {
        pid = try resolveAppArg(a).pid"""),
(
"""    if a.bool("replace"), a.str("element_id") != nil || a.dict("match") != nil {
        var sub = a
        sub["value"] = text
        return try handleSetValue(sub)
    }""",
"""    if a.bool("replace") {
        guard a.str("element_id") != nil || a.dict("match") != nil else {
            throw Err.invalidParams("type_text replace=true needs element_id or match (it replaces that field's whole value via set_value).")
        }
        var sub = a
        sub["value"] = text
        return try handleSetValue(sub)
    }"""),
(
"""        if via == nil, selectRowAX(el) {
            via = "ax-select-row"
        }""",
"""        if via == nil, buttonRaw == "left", clickCount == 1, selectRowAX(el) {
            via = "ax-select-row"
        }"""),
# match role-only: full snapshot so non-interactive roles are visible
(
"""    var snapArgs: [String: Any] = ["max_elements": a.int("max_elements") ?? 120]
    if !q.isEmpty { snapArgs["query"] = q }""",
"""    var snapArgs: [String: Any] = ["max_elements": a.int("max_elements") ?? 120]
    if !q.isEmpty { snapArgs["query"] = q } else { snapArgs["full"] = true }"""),
# ambiguous candidates enriched
(
"""                details: ["candidates": top.map { e -> [String: Any] in
                    ["id": e.e["id"] ?? "", "role": e.e["role"] ?? "",
                     "label": (e.e["title"] as? String) ?? (e.e["description"] as? String) ?? ""] }])""",
"""                details: ["snapshot_id": session.snapshotId, "candidates": top.map { e -> [String: Any] in
                    ["id": e.e["id"] ?? "", "role": e.e["role"] ?? "", "subrole": e.e["subrole"] ?? NSNull(),
                     "label": (e.e["title"] as? String) ?? (e.e["description"] as? String) ?? "",
                     "value": e.e["value"] ?? NSNull(), "frame": e.e["frame"] ?? NSNull()] }])"""),
# set_value verified flag: AX string path readback
(
"""    let raw = a["value"]!
    var via = "ax\"""",
"""    let raw = a["value"]!
    var via = "ax"
    var verified = false"""),
(
"""        } else if let s = raw as? String {
            err = AX.setAttr(el, kAXValueAttribute, s as CFString)
        } else {""",
"""        } else if let s = raw as? String {
            err = AX.setAttr(el, kAXValueAttribute, s as CFString)
            if err == .success {
                Thread.sleep(forTimeInterval: 0.03)
                verified = (AX.valueString(el) == s)
            }
        } else {"""),
(
"""                    if AX.valueString(el) == s { via = "ax-select-insert"; fallbackDone = true }""",
"""                    if AX.valueString(el) == s { via = "ax-select-insert"; fallbackDone = true; verified = true }"""),
(
"""                    if AX.valueString(el) == s { via = "key-window-type"; fallbackDone = true }""",
"""                    if AX.valueString(el) == s { via = "key-window-type"; fallbackDone = true; verified = true }"""),
(
"""                    guard AX.valueString(el) == s else {
                        throw ToolFailure("ACTION_UNSUPPORTED", "Activate-mode typing did not set the field (readback mismatch).", details: ["element_id": eid, "role": meta.role])
                    }""",
"""                    guard AX.valueString(el) == s else {
                        throw ToolFailure("ACTION_UNSUPPORTED", "Activate-mode typing did not set the field (readback mismatch).", details: ["element_id": eid, "role": meta.role])
                    }
                    verified = true"""),
(
"""    var obj: [String: Any] = ["set": true, "via": via, "element_id": eid,""",
"""    var obj: [String: Any] = ["set": true, "via": via, "verified": verified, "pid": Int(meta.pid), "element_id": eid,"""),
# type_text verified + resolved element echo
(
"""    var pid: pid_t
    var meta: ElementMeta? = nil
    var targetedElement: AXUIElement? = nil""",
"""    var pid: pid_t
    var meta: ElementMeta? = nil
    var targetedElement: AXUIElement? = nil
    var resolvedEid: String? = nil"""),
(
"""    if let (eid, el, m) = try resolveTarget(a, session: session) {
        _ = eid
        targetedElement = el""",
"""    if let (eid, el, m) = try resolveTarget(a, session: session) {
        resolvedEid = eid
        targetedElement = el"""),
(
"""    if a.bool("activate") {
        _ = AppLifecycle.activate(pid: pid, waitMs: 150)
        if let insertTarget, tryAXInsert(insertTarget, text) {
            via = "ax-insert"
        } else {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
            via = "events+activate"
        }
    } else if let insertTarget, tryAXInsert(insertTarget, text) {
        via = "ax-insert"
    } else {
        Background.withKeyWindow(pid) {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
        }
        via = "key-window"
        if let insertTarget {
            Thread.sleep(forTimeInterval: 0.08)
            guard (AX.valueString(insertTarget) ?? "").contains(text) else {
                throw ToolFailure("EVENT_NOT_DELIVERED", "Key-window typing did not land in the target field (readback mismatch).")
            }
        }
    }""",
"""    var verified = false
    if a.bool("activate") {
        _ = AppLifecycle.activate(pid: pid, waitMs: 150)
        if let insertTarget, tryAXInsert(insertTarget, text) {
            via = "ax-insert"; verified = true
        } else {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
            via = "events+activate"
            if let insertTarget {
                Thread.sleep(forTimeInterval: 0.08)
                verified = (AX.valueString(insertTarget) ?? "").contains(text)
            }
        }
    } else if let insertTarget, tryAXInsert(insertTarget, text) {
        via = "ax-insert"; verified = true
    } else {
        Background.withKeyWindow(pid) {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
        }
        via = "key-window"
        if let insertTarget {
            Thread.sleep(forTimeInterval: 0.08)
            guard (AX.valueString(insertTarget) ?? "").contains(text) else {
                throw ToolFailure("EVENT_NOT_DELIVERED", "Key-window typing did not land in the target field (readback mismatch).")
            }
            verified = true
        }
    }"""),
(
"""    var obj: [String: Any] = ["typed": true, "chars": text.count, "via": via,
                              "pid": Int(pid), "snapshot_id": session.snapshotId]
    if let eid = a.str("element_id") { obj["element_id"] = eid }""",
"""    var obj: [String: Any] = ["typed": true, "chars": text.count, "via": via, "verified": verified,
                              "pid": Int(pid), "snapshot_id": session.snapshotId]
    if let eid = resolvedEid ?? a.str("element_id") { obj["element_id"] = eid }"""),
# sequence receipts on mid-sequence failure
(
"""        var seqVias: [String] = []
        for (k, seqVk, seqFlags) in parsedSeq {
            let p0 = (vk: seqVk, flags: seqFlags)""",
"""        var seqVias: [String] = []
        for (k, seqVk, seqFlags) in parsedSeq {
            let p0 = (vk: seqVk, flags: seqFlags)
            do {
                seqVias.append(try pressOneKey(vk: p0.vk, flags: p0.flags, rawKey: k, pid: pid0, confirm: a.bool("confirm")))
                continue
            } catch let f as ToolFailure {
                var det = f.details ?? [:]
                det["completed_vias"] = seqVias
                det["failed_index"] = seqVias.count
                throw ToolFailure(f.code, f.message + " (sequence stopped at index \\(seqVias.count); completed: \\(seqVias.joined(separator: ",")))", details: det)
            }"""),
])
print("batch C2 done")
