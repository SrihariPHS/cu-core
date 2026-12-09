import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

patch("AppLifecycle.swift", [(
"""    static func frontmostPid() -> pid_t {
        // CGWindowList-based (see Background.frontmostPid): NSWorkspace's
        // cached value goes stale in this readLine-blocked CLI process.
        Background.frontmostPid()
    }""",
"""    static func frontmostPid() -> pid_t {
        // AXFrontmost-based (see Background.frontmostPid): NSWorkspace's
        // cached value goes stale in this readLine-blocked CLI process.
        Background.frontmostPid()
    }"""),
(
"""        if s == "frontmost" {
            guard let a = NSWorkspace.shared.frontmostApplication else {
                throw ToolFailure("APP_NOT_FOUND", "No frontmost application.")
            }
            return describe(a)
        }""",
"""        if s == "frontmost" {
            let fp = Background.frontmostPid()
            guard fp > 0, let a = runningApp(pid: fp) else {
                throw ToolFailure("APP_NOT_FOUND", "No frontmost application.")
            }
            return describe(a)
        }"""),
# launch: deny check after URL resolution + already-running waits + wait0 LAUNCH_STARTED
(
"""    static func launch(bundleId: String?, name: String?, path: String?, waitSeconds: Double, activate: Bool = false) throws -> ResolvedApp {""",
"""    static func launch(bundleId: String?, name: String?, path: String?, waitSeconds: Double, activate: Bool = false, allowDenied: Bool = false) throws -> ResolvedApp {"""),
(
"""        guard let appURL = url else { throw ToolFailure("APP_NOT_FOUND", "Could not resolve app URL.") }

        // Already running? (match by bundle id of the resolved URL)
        if let bid = Bundle(url: appURL)?.bundleIdentifier,
           let existing = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first {
            return describe(existing)
        }""",
"""        guard let appURL = url else { throw ToolFailure("APP_NOT_FOUND", "Could not resolve app URL.") }
        let resolvedBid = Bundle(url: appURL)?.bundleIdentifier
        if Safety.isDenied(bundleId: resolvedBid), !allowDenied {
            throw ToolFailure("SAFETY_DENIED_APP",
                "Refusing to launch denied app '\\(resolvedBid ?? "?")' (deny-list). Pass allow_denied_app=true to override (audited).",
                details: ["bundle_id": resolvedBid ?? NSNull()])
        }

        // Already running? (match by bundle id of the resolved URL)
        if let bid = resolvedBid,
           let existing = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first {
            if waitSeconds > 0 {
                waitForFirstWindow(pid: existing.processIdentifier, timeout: min(waitSeconds, 3))
                waitUntilResolvable(pid: existing.processIdentifier, timeout: 2)
            }
            return describe(existing)
        }"""),
(
"""        if launchedPid > 0, let a = runningApp(pid: launchedPid) { return describe(a) }
        throw ToolFailure("TIMEOUT", "App launched but no running process appeared within \\(waitSeconds)s (pid=\\(launchedPid)).")""",
"""        if launchedPid > 0, let a = runningApp(pid: launchedPid) { return describe(a) }
        if waitSeconds == 0 {
            throw ToolFailure("LAUNCH_STARTED",
                "Launch initiated but the app is not ready yet (pid=\\(launchedPid)). Poll list_apps/get_app_state instead of relaunching.",
                details: ["pid": Int(launchedPid)])
        }
        throw ToolFailure("TIMEOUT", "App launched but no running process appeared within \\(waitSeconds)s (pid=\\(launchedPid)).")""")])

patch("Tools.swift", [(
"""    let wait = min(max(a.double("wait_seconds") ?? (a.str("app") == nil && a.str("bundle_id") == nil && a.str("name") == nil && a.str("path") == nil ? 10 : 10), 0), 30)""",
"""    let wait = min(max(a.double("wait_seconds") ?? 10, 0), 30)"""),
(
"""    let r = try AppLifecycle.launch(bundleId: isBundle ? appStr : nil,
                                    name: isBundle ? nil : (a.str("path") == nil ? appStr : nil),
                                    path: a.str("path"), waitSeconds: wait, activate: a.bool("activate"))""",
"""    let r = try AppLifecycle.launch(bundleId: isBundle ? appStr : nil,
                                    name: isBundle ? nil : (a.str("path") == nil ? appStr : nil),
                                    path: a.str("path"), waitSeconds: wait, activate: a.bool("activate"),
                                    allowDenied: a.bool("allow_denied_app"))"""),
(
"""func handleActivateApp(_ a: [String: Any]) throws -> ToolOutcome {
    let r = try resolveAppArg(a)""",
"""func handleActivateApp(_ a: [String: Any]) throws -> ToolOutcome {
    let r = try resolveAppArg(a)
    try denyCheck(a, pid: r.pid)"""),
# schema required fixes: get_app_state / press_key / activate_app no longer require "app"/"key"
(
""", "window": p("integer", "Alias of window_index"),
                           "full": p("boolean", "Return every element (default false = interactive-only outline)"),
                           "detailed": p("boolean", "Include help/identifier/action attributes (slower walk)"),
                           "force_fresh": p("boolean", "Bypass the 4s snapshot cache and always re-walk")], required: ["app"])),""",
""", "window": p("integer", "Alias of window_index"),
                           "full": p("boolean", "Return every element (default false = interactive-only outline)"),
                           "detailed": p("boolean", "Include help/identifier/action attributes (slower walk)"),
                           "force_fresh": p("boolean", "Bypass the 4s snapshot cache and always re-walk")], required: [])),"""),
])
print("batch B3a done")
