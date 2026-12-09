import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

patch("Actions.swift", [(
"""func workingPid(_ a: [String: Any], session: SessionState) -> pid_t {
    if let p = a.int("pid") { return pid_t(p) }
    if session.lastPid > 0 { return session.lastPid }
    return AppLifecycle.frontmostPid()
}""",
"""func workingPid(_ a: [String: Any], session: SessionState) -> pid_t {
    if let p = a.int("pid") { return pid_t(p) }
    if session.lastPid > 0 {
        // Stale session pid (previous app quit) must not become a blind target.
        return bundleOfPid(session.lastPid) != nil || AppLifecycle.runningApp(pid: session.lastPid) != nil
            ? session.lastPid : Background.frontmostPid()
    }
    return AppLifecycle.frontmostPid()
}

/// Poll an element's value until `text` appears or the value changes at all
/// (terminals echo input into scrollback asynchronously; text fields contain
/// the text immediately after AX insert / key delivery).
func pollValueLanded(_ el: AXUIElement, text: String, before: String?) -> Bool {
    for _ in 0..<8 {
        Thread.sleep(forTimeInterval: 0.1)
        let cur = AX.valueString(el) ?? ""
        if cur.contains(text) { return true }
        if let before, cur != before { return true }
    }
    return false
}"""),
# type_text key-window + activate branches use pollValueLanded
(
"""        Background.withKeyWindow(pid) {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
        }
        via = "key-window"
        if let insertTarget {
            // Poll readback: terminals echo asynchronously (shell processing
            // can lag the keystrokes by hundreds of ms under load).
            var landed = false
            for _ in 0..<8 {
                Thread.sleep(forTimeInterval: 0.1)
                if (AX.valueString(insertTarget) ?? "").contains(text) { landed = true; break }
            }
            guard landed else {
                throw ToolFailure("EVENT_NOT_DELIVERED", "Key-window typing did not land in the target field (readback mismatch after 800ms).")
            }
            verified = true
        }""",
"""        let beforeVal = insertTarget.flatMap { AX.valueString($0) }
        Background.withKeyWindow(pid) {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
        }
        via = "key-window"
        if let insertTarget {
            guard pollValueLanded(insertTarget, text: text, before: beforeVal) else {
                throw ToolFailure("EVENT_NOT_DELIVERED", "Key-window typing did not land in the target field (readback mismatch after 800ms).")
            }
            verified = true
        }"""),
(
"""            if let insertTarget {
                Thread.sleep(forTimeInterval: 0.08)
                verified = (AX.valueString(insertTarget) ?? "").contains(text)
            }""",
"""            if let insertTarget {
                verified = pollValueLanded(insertTarget, text: text, before: nil)
            }"""),
# type_text default branch pid guard (denyCheck already added; now also validate pid>0 before denyCheck retry)
(
"""    } else {
        pid = workingPid(a, session: session)
        try denyCheck(a, pid: pid)
    }""",
"""    } else {
        pid = workingPid(a, session: session)
        guard pid > 0 else {
            throw Err.invalidParams("type_text needs element_id, match, app/pid/bundle_id, or a prior get_app_state in this session (no live working app).")
        }
        try denyCheck(a, pid: pid)
    }"""),
# press_key pid guards (sequence + single)
(
"""        let pid0: pid_t = (a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil) ? try resolveAppArg(a).pid : workingPid(a, session: session)
        try denyCheck(a, pid: pid0)""",
"""        let pid0: pid_t = (a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil) ? try resolveAppArg(a).pid : workingPid(a, session: session)
        guard pid0 > 0 else { throw Err.invalidParams("press_key needs app/pid/bundle_id or a prior get_app_state in this session (no live working app).") }
        try denyCheck(a, pid: pid0)"""),
(
"""    let pid: pid_t
    if a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil {
        pid = try resolveAppArg(a).pid
    } else {
        pid = workingPid(a, session: session)
    }
    try denyCheck(a, pid: pid)""",
"""    let pid: pid_t
    if a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil {
        pid = try resolveAppArg(a).pid
    } else {
        pid = workingPid(a, session: session)
    }
    guard pid > 0 else { throw Err.invalidParams("press_key needs app/pid/bundle_id or a prior get_app_state in this session (no live working app).") }
    try denyCheck(a, pid: pid)""")])

# bench.py terminal task: snapshot before press/type so session working app is set (harness-side, applies to both servers' adapters via state call)
p = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/bench/bench.py"); s = p.read_text()
old = """    ok, _ = A.launch("com.apple.Terminal"); assert ok, "launch failed"
    A.activate("com.apple.Terminal")
    A.wait(0.8)
    A.press("ctrl+c")"""
new = """    ok, _ = A.launch("com.apple.Terminal"); assert ok, "launch failed"
    A.activate("com.apple.Terminal")
    A.wait(0.8)
    A.state("com.apple.Terminal", maxel=30)
    A.press("ctrl+c")"""
assert old in s; s = s.replace(old, new, 1); p.write_text(s); print("bench terminal snapshot added")
print("batch C4 done")
