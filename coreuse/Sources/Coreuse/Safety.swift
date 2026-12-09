import Foundation

// MARK: - Safety interlocks (server-enforced; a prompt-injected client must not bypass)

enum Safety {
    /// Bundle-id prefixes that mutating tools refuse to drive by default.
    /// Observation (list_apps/get_app_state) stays allowed; screenshot/zoom
    /// of a deny-listed app/window/rect is additionally gated (see
    /// checkNotDeniedForCapture) because pixels bypass AX secure-field
    /// redaction.
    static let defaultDenyPrefixes: [String] = [
        "com.apple.systempreferences",   // System Settings: permission-change drive-bys
        "com.apple.keychainaccess",      // Keychain Access
        "com.agilebits.onepassword",     // 1Password
        "com.bitwarden.",                // Bitwarden
        "com.dashlane.",                 // Dashlane
        "com.apple.passwords",           // Passwords app
    ]

    // Cached with mtime check (munim caches its policy the same way): re-reading
    // deny.txt on every mutating call cost ~1ms of file IO per call.
    private static var cachedPrefixes: [String] = Safety.defaultDenyPrefixes
    private static var cachedMtime: Date? = nil
    private static var denyChecked = false
    private static var lastDenyStat = Date.distantPast
    static var denyPrefixes: [String] {
        if denyChecked && Date().timeIntervalSince(lastDenyStat) < 1.0 { return cachedPrefixes }
        lastDenyStat = Date()
        let path = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".config/coreuse/deny.txt").path
        let mtime = (try? FileManager.default.attributesOfItem(atPath: path))?[.modificationDate] as? Date
        if !denyChecked || mtime != cachedMtime {
            denyChecked = true
            cachedMtime = mtime
            var prefixes = defaultDenyPrefixes
            if let text = try? String(contentsOfFile: path, encoding: .utf8) {
                for line in text.split(separator: "\n") {
                    let t = line.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !t.isEmpty && !t.hasPrefix("#") { prefixes.append(t) }
                }
            }
            cachedPrefixes = prefixes
        }
        return cachedPrefixes
    }

    static func isDenied(bundleId: String?) -> Bool {
        guard let b = bundleId?.lowercased() else { return false }
        return denyPrefixes.contains { b.hasPrefix($0.lowercased()) }
    }

    static func checkNotDenied(bundleId: String?, allowOverride: Bool) throws {
        if isDenied(bundleId: bundleId) && !allowOverride {
            throw ToolFailure("SAFETY_DENIED_APP",
                "Refusing to drive '\(bundleId ?? "?")' with a mutating tool (deny-list: System Settings, Keychain, password managers). Observation is still allowed. Pass allow_denied_app=true to override (audited).",
                details: ["bundle_id": bundleId ?? NSNull()])
        }
    }

    /// Capture gate for screenshot/zoom of a deny-listed app (RE §4.3/I-13):
    /// same SAFETY_DENIED_APP + allow_denied_app override (audited) contract
    /// as checkNotDenied, worded for pixel observation rather than mutation.
    /// AX get_app_state is unaffected (secure values stay redacted there);
    /// this closes the pixel-read of Settings/Keychain/password-manager windows.
    static func checkNotDeniedForCapture(bundleId: String?, pid: pid_t? = nil, allowOverride: Bool) throws {
        if isDenied(bundleId: bundleId) && !allowOverride {
            var details: [String: Any] = ["bundle_id": bundleId ?? NSNull()]
            if let pid { details["pid"] = Int(pid) }
            throw ToolFailure("SAFETY_DENIED_APP",
                "Refusing to capture '\(bundleId ?? "?")' with screenshot/zoom (deny-list: System Settings, Keychain, password managers). Pass allow_denied_app=true to override (audited).",
                details: details)
        }
    }

    private static let destructiveTitle = try! NSRegularExpression(
        pattern: #"^(delete|remove|erase|format|uninstall|empty trash|discard|reset|quit)"#,
        options: [.caseInsensitive])

    /// Explicit operator opt-in (munim precedent) for typing throwaway credentials.
    /// Default off; values are still never echoed (audit logs lengths only).
    static var secureInputAllowed: Bool {
        ProcessInfo.processInfo.environment["COREUSE_ALLOW_SECURE_FIELD_INPUT"] == "1"
    }

    static func isDestructiveTitle(_ title: String) -> Bool {
        let range = NSRange(title.startIndex..., in: title)
        return destructiveTitle.firstMatch(in: title, range: range) != nil
    }

    static func requireConfirmIfDestructive(title: String?, confirm: Bool) throws {
        guard let t = title, isDestructiveTitle(t), !confirm else { return }
        throw ToolFailure("SAFETY_CONFIRM_REQUIRED",
            "Element title '\(t)' looks destructive. Re-issue with confirm=true if this is really intended.",
            details: ["title": t])
    }
}

// MARK: - Audit log (JSONL, redacted; ~/.local/share/coreuse/audit.jsonl)

enum Audit {
    static var path: String {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".local/share/coreuse/audit.jsonl").path
    }

    /// Redacted one-line summary of tool args: never logs typed/set text, only lengths.
    static func summary(tool: String, args: [String: Any]) -> [String: Any] {
        var s: [String: Any] = ["args_keys": Array(args.keys).sorted()]
        if tool == "type_text", let t = args["text"] as? String { s["chars"] = t.count }
        if tool == "press_key" {
            if let k = args["key"] as? String { s["key"] = k }
            if let ks = args["keys"] as? [String] { s["keys"] = ks.prefix(10).map { $0 } }
        }
        if tool == "set_value", let v = args["value"] {
            s["value_chars"] = (v as? String)?.count ?? -1
        }
        if tool == "screenshot" { s["target"] = args["app"] ?? args["window_id"] ?? args["display"] ?? "display" }
        if let e = args["element_id"] as? String { s["element_id"] = e }
        if let a = args["app"] as? String { s["app"] = a }
        return s
    }

    private static var dirEnsured = false
    private static var handle: FileHandle? = nil

    static func record(session: String, tool: String, args: [String: Any],
                       ok: Bool, errorCode: String? = nil, ms: Int,
                       pid: pid_t? = nil, bundleId: String? = nil) {
        var rec: [String: Any] = [
            // Epoch-ms int: ISO8601DateFormatter allocates/formats slowly enough
            // to show up in per-call latency micro-benchmarks.
            "ts": Int(Date().timeIntervalSince1970 * 1000),
            "session_id": session,
            "tool": tool,
            "ok": ok,
            "ms": ms,
            "args": summary(tool: tool, args: args),
        ]
        if let errorCode { rec["error"] = errorCode }
        if let pid { rec["pid"] = pid }
        if let bundleId { rec["bundle_id"] = bundleId }
        rec["confirm"] = args["confirm"] as? Bool ?? false
        rec["allow_denied_app"] = args["allow_denied_app"] as? Bool ?? false

        let line = jsonText(rec) + "\n"
        if handle == nil {
            let dir = (path as NSString).deletingLastPathComponent
            if !dirEnsured {
                do {
                    try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true,
                                                            attributes: [.posixPermissions: 0o700])
                    dirEnsured = true
                } catch { /* retry next record */ }
            }
            if !FileManager.default.fileExists(atPath: path) {
                FileManager.default.createFile(atPath: path, contents: Data(), attributes: [.posixPermissions: 0o600])
            }
            handle = FileHandle(forWritingAtPath: path)
            _ = try? handle?.seekToEnd()
        }
        _ = try? handle?.seekToEnd()
        try? handle?.write(contentsOf: Data(line.utf8))
    }
}
