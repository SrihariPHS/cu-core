import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

patch("Actions.swift", [
("""func liveCenter(_ el: AXUIElement, meta: ElementMeta) -> CGPoint? {
    if let f = AX.frame(el) ?? meta.frame { return centerPoint(of: f) }
    return nil
}""",
"""func liveCenter(_ el: AXUIElement, meta: ElementMeta) -> CGPoint? {
    // Live frame only: snapshot coords may belong to a moved/dead element.
    if let f = AX.frame(el) { return centerPoint(of: f) }
    _ = meta
    return nil
}"""),
("""func denyCheck(_ a: [String: Any], pid: pid_t, meta: ElementMeta? = nil) throws {
    let bundle = meta?.bundleId ?? bundleOfPid(pid)
    try Safety.checkNotDenied(bundleId: bundle, allowOverride: a.bool("allow_denied_app"))
}""",
"""func denyCheck(_ a: [String: Any], pid: pid_t, meta: ElementMeta? = nil) throws {
    var bundle = meta?.bundleId ?? bundleOfPid(pid)
    if bundle == nil {
        // Registration lag right after launch: retry once, then fail closed.
        Thread.sleep(forTimeInterval: 0.1)
        bundle = bundleOfPid(pid)
    }
    guard let bundle else {
        if a.bool("allow_denied_app") { return }
        throw ToolFailure("SAFETY_DENIED_APP",
            "Could not resolve bundle id for pid \\(pid) — refusing mutating action (fail-closed).",
            details: ["pid": Int(pid)])
    }
    try Safety.checkNotDenied(bundleId: bundle, allowOverride: a.bool("allow_denied_app"))
}"""),
("""        guard let parent = AX.copyAttr(n, kAXParentAttribute) else { return false }
        node = unsafeBitCast(parent, to: AXUIElement.self)""",
"""        guard let parent = AX.copyAttr(n, kAXParentAttribute),
              CFGetTypeID(parent) == AXUIElementGetTypeID() else { return false }
        node = unsafeBitCast(parent, to: AXUIElement.self)"""),
("""    let clickCount = a.int("click_count") ?? (a.bool("double") ? 2 : 1)""",
"""    let clickCount = min(max(a.int("click_count") ?? (a.bool("double") ? 2 : 1), 1), 3)"""),
("""    var obj: [String: Any] = ["clicked": true, "button": buttonRaw,""",
"""    var obj: [String: Any] = ["clicked": true, "button": buttonRaw, "click_count": clickCount,"""),
("""        if !AX.boolAttr(el, kAXEnabledAttribute, default: true) {
            throw ToolFailure("ACTION_UNSUPPORTED", "Element '\\(eid)' is disabled.", details: ["element_id": eid])
        }""",
"""        guard let enabledVal = AX.copyAttr(el, kAXEnabledAttribute) as? NSNumber else {
            throw ToolFailure("ACTION_UNSUPPORTED", "Element '\\(eid)' enabled state is unknown (AX fetch failed) — refusing to act.", details: ["element_id": eid])
        }
        if !enabledVal.boolValue {
            throw ToolFailure("ACTION_UNSUPPORTED", "Element '\\(eid)' is disabled.", details: ["element_id": eid])
        }"""),
])
print("batch A1 done")
