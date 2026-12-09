import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

patch("Tools.swift", [
("""    let wait = min(max(a.double("wait_seconds") ?? (a.str("app") == nil && a.str("bundle_id") == nil && a.str("name") == nil && a.str("path") == nil ? 10 : 10), 0), 30)""",
"""    let wait = min(max(a.double("wait_seconds") ?? 10, 0), 30)"""),
("""    let r = try AppLifecycle.launch(bundleId: isBundle ? appStr : nil,
                                    name: isBundle ? nil : (a.str("path") == nil ? appStr : nil),
                                    path: a.str("path"), waitSeconds: wait, activate: a.bool("activate"))""",
"""    let r = try AppLifecycle.launch(bundleId: isBundle ? appStr : nil,
                                    name: isBundle ? nil : (a.str("path") == nil ? appStr : nil),
                                    path: a.str("path"), waitSeconds: wait, activate: a.bool("activate"),
                                    allowDenied: a.bool("allow_denied_app"))"""),
("""func handleActivateApp(_ a: [String: Any]) throws -> ToolOutcome {
    let r = try resolveAppArg(a)""",
"""func handleActivateApp(_ a: [String: Any]) throws -> ToolOutcome {
    let r = try resolveAppArg(a)
    try denyCheck(a, pid: r.pid)"""),
("""                           "force_fresh": p("boolean", "Bypass the 4s snapshot cache and always re-walk")], required: ["app"])),""",
"""                           "force_fresh": p("boolean", "Bypass the 4s snapshot cache and always re-walk")], required: [])),"""),
])
print("tools B3b done")
