import AppKit
import ApplicationServices
import Foundation

struct ResolvedApp {
    var pid: pid_t
    var bundleId: String?
    var name: String
    var isActive: Bool
    var isHidden: Bool
    var alreadyRunning: Bool = false
    var windowSeen: Bool = false   // a CG window was seen during the launch wait (waitSeconds>0 paths)
    var waitedMs: Int = 0          // wall time spent inside launch() until return
}

enum AppLifecycle {
    static func runningApp(pid: pid_t) -> NSRunningApplication? {
        // O(1) lookup first (was a full runningApplications array scan per call);
        // fall back to the list scan when the direct lookup misses during the
        // brief post-launch registration lag.
        if let a = NSRunningApplication(processIdentifier: pid) { return a }
        return NSWorkspace.shared.runningApplications.first { $0.processIdentifier == pid }
    }

    static func frontmostPid() -> pid_t {
        // AXFrontmost-based (see Background.frontmostPid): NSWorkspace's
        // cached value goes stale in this readLine-blocked CLI process.
        Background.frontmostPid()
    }

    static func describe(_ app: NSRunningApplication) -> ResolvedApp {
        ResolvedApp(pid: app.processIdentifier,
                    bundleId: app.bundleIdentifier,
                    name: app.localizedName ?? app.bundleIdentifier ?? "pid-\(app.processIdentifier)",
                    isActive: app.isActive, isHidden: app.isHidden)
    }

    static func regularAppsCount(includeBackground: Bool) -> Int {
        NSWorkspace.shared.runningApplications.filter { includeBackground || $0.activationPolicy == .regular }.count
    }

    static func list(includeBackground: Bool) -> [[String: Any]] {
        let apps = NSWorkspace.shared.runningApplications.filter {
            includeBackground || $0.activationPolicy == .regular
        }
        let front = frontmostPid()
        let described = apps.map { describe($0) }.sorted {
            if $0.pid == front && $1.pid != front { return true }
            if $1.pid == front && $0.pid != front { return false }
            return $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending
        }
        let slice = Array(described.prefix(200))
        // Window counts/titles from ONE CGWindowList call grouped by owner pid
        // (was ~120-280 serial AX IPCs, silently dropped above 40 apps).
        var counts: [pid_t: Int] = [:]
        var firstTitle: [pid_t: String] = [:]
        if let infos = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] {
            for info in infos {
                guard let pid = (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value else { continue }
                counts[pid, default: 0] += 1
                if firstTitle[pid] == nil, let n = info[kCGWindowName as String] as? String, !n.isEmpty {
                    firstTitle[pid] = n
                }
            }
        }
        return slice.map { a in
            var o: [String: Any] = ["pid": Int(a.pid), "name": a.name,
                                    "is_active": a.isActive, "is_hidden": a.isHidden]
            if let b = a.bundleId { o["bundle_id"] = b }
            o["window_count"] = counts[a.pid] ?? 0
            if let t = firstTitle[a.pid] { o["main_window_title"] = t }
            return o
        }
    }

    /// Resolve with brief retries: freshly background-launched apps can be
    /// missing from NSWorkspace's running list for a few hundred ms after
    /// their first AX window appears (LaunchServices registration lag),
    /// which otherwise surfaces as spurious APP_NOT_FOUND right after launch.
    static func resolve(appArg: Any?, pidArg: pid_t?, bundleArg: String?) throws -> ResolvedApp {
        let deadline = Date().addingTimeInterval(1.5)
        while true {
            do {
                return try resolveOnce(appArg: appArg, pidArg: pidArg, bundleArg: bundleArg)
            } catch let e as ToolFailure where (e.code == "APP_NOT_FOUND" || e.code == "APP_NOT_RUNNING") {
                if Date() >= deadline { throw e }
                Thread.sleep(forTimeInterval: 0.025)
            }
        }
    }

    static func resolveOnce(appArg: Any?, pidArg: pid_t?, bundleArg: String?) throws -> ResolvedApp {
        if let pid = pidArg, pid > 0 {
            guard let a = runningApp(pid: pid) else {
                throw ToolFailure("APP_NOT_RUNNING", "No running app with pid \(pid).")
            }
            return describe(a)
        }
        if let bundleArg {
            if let a = NSRunningApplication.runningApplications(withBundleIdentifier: bundleArg).first {
                return describe(a)
            }
            throw ToolFailure("APP_NOT_RUNNING", "No running app with bundle id '\(bundleArg)'. Use launch_app to start it.")
        }
        guard let raw = appArg else { throw Err.invalidParams("Missing app identifier: pass app (name/bundle/pid/\"frontmost\"), pid, or bundle_id.") }
        let s: String
        if let str = raw as? String { s = str }
        else if let n = raw as? NSNumber { s = n.stringValue }
        else { throw Err.invalidParams("app must be a string name/bundle-id/pid or \"frontmost\".") }

        if s == "frontmost" {
            let fp = Background.frontmostPid()
            guard fp > 0, let a = runningApp(pid: fp) else {
                throw ToolFailure("APP_NOT_FOUND", "No frontmost application.")
            }
            return describe(a)
        }
        if let pid = pid_t(s), pid > 0 {
            guard let a = runningApp(pid: pid) else {
                throw ToolFailure("APP_NOT_RUNNING", "No running app with pid \(pid).")
            }
            return describe(a)
        }
        // bundle id?
        if let a = NSRunningApplication.runningApplications(withBundleIdentifier: s).first {
            return describe(a)
        }
        // exact name, then case-insensitive name
        let all = NSWorkspace.shared.runningApplications
        if let a = all.first(where: { $0.localizedName == s }) { return describe(a) }
        if let a = all.first(where: { ($0.localizedName ?? "").localizedCaseInsensitiveCompare(s) == .orderedSame }) {
            return describe(a)
        }
        throw ToolFailure("APP_NOT_FOUND",
            "No running app named '\(s)' (tried pid, bundle id, exact and case-insensitive name). Use list_apps.")
    }

    @discardableResult
    static func activate(pid: pid_t, waitMs: Int = 250) -> Bool {
        guard let a = runningApp(pid: pid) else { return false }
        a.activate()
        if waitMs > 0 {
            let deadline = Date().addingTimeInterval(Double(waitMs) / 1000.0)
            while Date() < deadline {
                if a.isActive { break }
                Thread.sleep(forTimeInterval: 0.02)
            }
        }
        return a.isActive
    }

    /// Launch by bundle id / name / absolute .app path. Never via shell.
    /// Returns true iff a layer-0 CG window owned by `pid` was seen before
    /// the timeout (false on timeout or when timeout <= 0, without probing).
    @discardableResult
    static func waitForFirstWindow(pid: pid_t, timeout: Double) -> Bool {
        // CGWindowList presence (no AX round-trip to a still-starting app):
        // agent-desktop-style early return at first window.
        guard timeout > 0 else { return false }
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if let infos = CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] {
                for info in infos {
                    let layer = (info[kCGWindowLayer as String] as? NSNumber)?.intValue ?? -1
                    let owner = (info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? -1
                    if layer == 0 && owner == pid { return true }
                }
            }
            Thread.sleep(forTimeInterval: 0.025)
        }
        return false
    }

    static func waitUntilResolvable(pid: pid_t, timeout: Double) {
        guard timeout > 0 else { return }
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if NSWorkspace.shared.runningApplications.contains(where: { $0.processIdentifier == pid }) { return }
            Thread.sleep(forTimeInterval: 0.025)
        }
    }

    static func launch(bundleId: String?, name: String?, path: String?, waitSeconds: Double, activate: Bool = false, allowDenied: Bool = false) throws -> ResolvedApp {
        let launchStart = Date()
        func waitedMs() -> Int { Int(Date().timeIntervalSince(launchStart) * 1000) }
        let ws = NSWorkspace.shared
        var url: URL? = nil
        if let path {
            url = URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
        } else if let bundleId {
            url = ws.urlForApplication(withBundleIdentifier: bundleId)
            if url == nil {
                throw ToolFailure("APP_NOT_FOUND", "No installed app with bundle id '\(bundleId)'.")
            }
        } else if let name {
            if let u = ws.urlForApplication(withBundleIdentifier: name) {
                url = u
            } else {
                for base in ["/Applications", "/System/Applications", NSHomeDirectory() + "/Applications"] {
                    let cand = URL(fileURLWithPath: base).appendingPathComponent(name.hasSuffix(".app") ? name : name + ".app")
                    if FileManager.default.fileExists(atPath: cand.path) { url = cand; break }
                }
            }
            if url == nil {
                // Unique case-insensitive name-prefix fallback (munim-style: "calc" -> Calculator).
                var matches: [URL] = []
                for base in ["/Applications", "/System/Applications", NSHomeDirectory() + "/Applications"] {
                    if let entries = try? FileManager.default.contentsOfDirectory(atPath: base) {
                        for e in entries where e.hasSuffix(".app") {
                            let stem = String(e.dropLast(4))
                            if stem.localizedCaseInsensitiveCompare(name) == .orderedSame
                                || stem.lowercased().hasPrefix(name.lowercased()) {
                                matches.append(URL(fileURLWithPath: base).appendingPathComponent(e))
                            }
                        }
                    }
                }
                if matches.count == 1 { url = matches[0] }
                else if matches.count > 1 {
                    throw ToolFailure("APP_NOT_FOUND",
                        "Ambiguous app name '\(name)' matches: \(matches.map { $0.lastPathComponent }.joined(separator: ", ")). Pass an exact name or bundle_id.")
                }
            }
            guard url != nil else {
                throw ToolFailure("APP_NOT_FOUND", "No installed app named '\(name)'.")
            }
        } else {
            throw Err.invalidParams("launch_app needs one of: bundle_id, name, path (or app).")
        }
        guard let appURL = url else { throw ToolFailure("APP_NOT_FOUND", "Could not resolve app URL.") }
        // Launching is observation-adjacent (opens a window; no content is
        // mutated): deny-listed apps may be launched and read, but every
        // mutating tool on them stays gated. (Re-audit v3 regression: the
        // launch gate made read-only Settings tasks impossible.)
        let resolvedBid = Bundle(url: appURL)?.bundleIdentifier
        _ = allowDenied // retained for call compatibility; launch itself is not gated

        // Already running? (match by bundle id of the resolved URL)
        if let bid = resolvedBid,
           let existing = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first {
            var seen = false
            if waitSeconds > 0 {
                seen = waitForFirstWindow(pid: existing.processIdentifier, timeout: min(waitSeconds, 3))
            }
            var d = describe(existing); d.alreadyRunning = true; d.windowSeen = seen; d.waitedMs = waitedMs(); return d
        }

        let config = NSWorkspace.OpenConfiguration()
        config.activates = activate // background-first (munim/browse posture); activate=true opts into front
        // Poll for pid+window instead of blocking on the LS completion
        // callback (it fires late, when the app is fully ready): return at
        // first CG window — agent-desktop-style launch latency. Callback
        // state is lock-guarded (callback thread vs poll thread).
        final class LaunchBox {
            let lock = NSLock()
            var pid: pid_t = 0
            var error: Error? = nil
        }
        let box = LaunchBox()
        ws.openApplication(at: appURL, configuration: config) { running, error in
            box.lock.lock()
            if let running { box.pid = running.processIdentifier }
            box.error = error
            box.lock.unlock()
        }
        func snapshotBox() -> (pid_t, Error?) {
            box.lock.lock(); defer { box.lock.unlock() }
            return (box.pid, box.error)
        }
        let cachedBid = Bundle(url: appURL)?.bundleIdentifier
        let deadline = Date().addingTimeInterval(max(waitSeconds, 0.3))
        while Date() < deadline {
            let (launchedPid, launchError) = snapshotBox()
            if launchedPid > 0, let a = runningApp(pid: launchedPid) {
                let seen = waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                var d = describe(a); d.windowSeen = seen; d.waitedMs = waitedMs(); return d
            }
            if let bid = cachedBid,
               let a = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first {
                let seen = waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                var d = describe(a); d.windowSeen = seen; d.waitedMs = waitedMs(); return d
            }
            if let e = launchError {
                throw ToolFailure("APP_NOT_FOUND", "Launch failed: \(e.localizedDescription)")
            }
            if waitSeconds == 0 { break }
            Thread.sleep(forTimeInterval: 0.025)
        }
        let (finalPid, _) = snapshotBox()
        if finalPid > 0, let a = runningApp(pid: finalPid) {
            var d = describe(a); d.waitedMs = waitedMs(); return d
        }
        if waitSeconds == 0 {
            throw ToolFailure("LAUNCH_STARTED",
                "Launch initiated but the app is not ready yet (pid=\(snapshotBox().0)). Poll list_apps/get_app_state instead of relaunching.",
                details: ["pid": Int(snapshotBox().0), "waitedMs": waitedMs(), "windowSeen": false])
        }
        throw ToolFailure("TIMEOUT", "App launched but no running process appeared within \(waitSeconds)s (pid=\(snapshotBox().0)).",
                          details: ["pid": Int(snapshotBox().0), "waitedMs": waitedMs(), "windowSeen": false])
    }
}
