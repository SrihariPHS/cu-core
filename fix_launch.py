import pathlib
p = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse/AppLifecycle.swift")
s = p.read_text()
old = """        var launchedPid: pid_t = 0
        var launchError: Error? = nil
        let sem = DispatchSemaphore(value: 0)
        ws.openApplication(at: appURL, configuration: config) { running, error in
            if let running { launchedPid = running.processIdentifier }
            launchError = error
            sem.signal()
        }
        // Don't block on the LS completion callback (it fires late, when the
        // app is fully ready); poll for pid+window instead and return at
        // first window — agent-desktop-style launch latency.
        _ = sem.wait(timeout: .now() + 0.3)
        let cachedBid = Bundle(url: appURL)?.bundleIdentifier
        let deadline = Date().addingTimeInterval(max(waitSeconds, 0.3))
        while Date() < deadline {
            if launchedPid > 0, let a = runningApp(pid: launchedPid) {
                waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                return describe(a)
            }
            if let bid = cachedBid,
               let a = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first {
                waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                return describe(a)
            }
            if let e = launchError {
                throw ToolFailure("APP_NOT_FOUND", "Launch failed: \\(e.localizedDescription)")
            }
            if waitSeconds == 0 { break }
            Thread.sleep(forTimeInterval: 0.025)
        }
        if launchedPid > 0, let a = runningApp(pid: launchedPid) { return describe(a) }"""
new = """        // Poll for pid+window instead of blocking on the LS completion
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
                waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                return describe(a)
            }
            if let bid = cachedBid,
               let a = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first {
                waitForFirstWindow(pid: a.processIdentifier, timeout: min(waitSeconds, 3))
                return describe(a)
            }
            if let e = launchError {
                throw ToolFailure("APP_NOT_FOUND", "Launch failed: \\(e.localizedDescription)")
            }
            if waitSeconds == 0 { break }
            Thread.sleep(forTimeInterval: 0.025)
        }
        let (finalPid, _) = snapshotBox()
        if finalPid > 0, let a = runningApp(pid: finalPid) { return describe(a) }"""
assert old in s, "launch block not found"
s = s.replace(old, new, 1)
# fix remaining launchedPid references after this block (LAUNCH_STARTED/TIMEOUT lines)
s = s.replace('details: ["pid": Int(launchedPid)])', 'details: ["pid": Int(snapshotBox().0)])')
s = s.replace('"App launched but no running process appeared within \\(waitSeconds)s (pid=\\(launchedPid))."',
              '"App launched but no running process appeared within \\(waitSeconds)s (pid=\\(snapshotBox().0))."')
p.write_text(s); print("launch poll-fast-path patched")
