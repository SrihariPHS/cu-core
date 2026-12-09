import ApplicationServices
import Foundation

// MARK: - Errors (errors-as-data: tool failures become isError content, never crashes)

struct ToolFailure: Error {
    let code: String
    let message: String
    let details: [String: Any]?

    init(_ code: String, _ message: String, details: [String: Any]? = nil) {
        self.code = code
        self.message = message
        self.details = details
    }
    func toObject() -> [String: Any] {
        var o: [String: Any] = ["error": code, "message": message]
        if let details { o["details"] = details }
        return o
    }
}

enum Err {
    static func accessibility() -> ToolFailure {
        ToolFailure("PERMISSION_ACCESSIBILITY_REQUIRED",
            "coreuse is not trusted for Accessibility. Grant it in System Settings > Privacy & Security > Accessibility for the coreuse binary, then retry.",
            details: ["settings_url": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
                      "binary": CommandLine.arguments.first ?? "coreuse"])
    }
    static func screenRecording() -> ToolFailure {
        ToolFailure("PERMISSION_SCREEN_RECORDING_REQUIRED",
            "coreuse lacks Screen Recording permission (needed only for screenshot/zoom). Grant it in System Settings > Privacy & Security > Screen Recording, then retry.",
            details: ["settings_url": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
                      "binary": CommandLine.arguments.first ?? "coreuse"])
    }
    static func invalidParams(_ msg: String) -> ToolFailure { ToolFailure("INVALID_PARAMS", msg) }
}

// MARK: - Tool outcome

struct ToolOutcome {
    var object: [String: Any] = [:]
    var imageData: Data? = nil          // PNG or JPEG bytes
    var imageMime: String = "image/png"
    var imageMeta: [String: Any] = [:]  // merged into the text block alongside the image
    // Post-action return_state snapshot entries to reinsert after this
    // call's mutating-cache invalidation (see clearSnapCachePreserving).
    var preservedSnapshots: PreservedSnapshots = []
}

// MARK: - JSON helpers

func jsonData(_ obj: Any) -> Data {
    // No sortedKeys: per-key sorting on every response is measurable on
    // 800-element snapshots and nothing depends on key order.
    if let data = try? JSONSerialization.data(withJSONObject: obj) { return data }
    // Never collapse a failed serialization to "{}" success: surface INTERNAL.
    return Data("{\"error\":\"INTERNAL\",\"message\":\"response serialization failed (non-JSON value?)\"}".utf8)
}
func jsonText(_ obj: Any) -> String { String(decoding: jsonData(obj), as: UTF8.self) }

extension Dictionary where Key == String, Value == Any {
    func str(_ key: String) -> String? {
        guard let v = self[key] else { return nil }
        if let s = v as? String { return s }
        if let n = v as? NSNumber { return n.stringValue }
        return nil
    }
    func int(_ key: String) -> Int? {
        guard let v = self[key] else { return nil }
        if let n = v as? NSNumber { return n.intValue }
        if let s = v as? String, let i = Int(s) { return i }
        return nil
    }
    func double(_ key: String) -> Double? {
        guard let v = self[key] else { return nil }
        if let n = v as? NSNumber { return n.doubleValue }
        if let s = v as? String, let d = Double(s) { return d }
        return nil
    }
    func bool(_ key: String, default def: Bool = false) -> Bool {
        guard let v = self[key] else { return def }
        if let b = v as? Bool { return b }
        if let n = v as? NSNumber { return n.boolValue }
        if let s = v as? String { return s == "true" }
        return def
    }
    func dict(_ key: String) -> [String: Any]? { self[key] as? [String: Any] }
    func arr(_ key: String) -> [Any]? { self[key] as? [Any] }
}

func truncated(_ s: String, _ limit: Int = 300) -> String {
    guard s.count > limit else { return s }
    return String(s.prefix(limit)) + "…"
}

/// log line to stderr (stdout is MCP protocol ONLY)
func logErr(_ msg: String) {
    FileHandle.standardError.write(Data("[coreuse] \(msg)\n".utf8))
}

// MARK: - Per-session state (ElementStore lives here)

struct ElementMeta {
    var role: String = ""
    var subrole: String = ""
    var title: String = ""
    var pid: pid_t = 0
    var bundleId: String? = nil
    var frame: CGRect? = nil
    var actions: [String] = []
    var isSecure: Bool { role == "AXSecureTextField" || subrole == "AXSecureTextFieldSubrole" }
}

struct SnapCacheEntry {
    var object: [String: Any]
    var elements: [String: AXUIElement]
    var meta: [String: ElementMeta]
    var lastPid: pid_t
    var lastBundleId: String?
    var generation: Int
    var at: Date
}

/// Tools whose execution can change a target app's AX tree (cache invalidators).
let mutatingTools: Set<String> = ["click", "right_click", "hover", "drag", "scroll",
                                  "set_value", "select_text", "type_text", "press_key",
                                  "activate_app", "launch_app", "close_window"]

/// Cache entries captured post-action (return_state snapshots) that must
/// survive the invalidation their own mutating call triggers. Entries are
/// reinserted only when their generation still matches the session's, so
/// element targeting stays fail-closed: a later snapshot bumps generation
/// and any carried entry then misses instead of resurrecting stale ids.
/// A subsequent mutating call without return_state carries no entries, so
/// its clear wipes the preserved entry like any other.
typealias PreservedSnapshots = [(key: String, entry: SnapCacheEntry)]

func clearSnapCachePreserving(_ s: SessionState, preserving preserved: PreservedSnapshots) {
    s.snapLock.lock(); defer { s.snapLock.unlock() }
    s.snapCache.removeAll()
    for p in preserved where p.entry.generation == s.generation {
        s.snapCache[p.key] = p.entry
    }
}

func clearSnapCache(_ s: SessionState) {
    clearSnapCachePreserving(s, preserving: [])
}

/// Live secure check for an element (role is sufficient evidence; subrole may
/// fail to fetch on partial AX errors — fail closed on either signal).
func isSecureElement(_ el: AXUIElement) -> Bool {
    (AX.str(el, kAXRoleAttribute) ?? "") == "AXSecureTextField"
        || (AX.str(el, kAXSubroleAttribute) ?? "") == "AXSecureTextFieldSubrole"
}

final class SessionState {
    var generation: Int = 0
    var elements: [String: AXUIElement] = [:]
    var meta: [String: ElementMeta] = [:]
    var lastPid: pid_t = 0
    var lastBundleId: String? = nil
    var snapCache: [String: SnapCacheEntry] = [:]
    /// Serializes snapshotObject (store replacement + walk + cache) so the
    /// async launch warm-up can populate the cache off the caller's thread.
    let snapLock = NSLock()
    var snapshotId: String { "\(lastPid)-\(generation)" }

    func replaceSnapshot(pid: pid_t, bundleId: String?) {
        generation += 1
        elements.removeAll(keepingCapacity: true)
        meta.removeAll(keepingCapacity: true)
        lastPid = pid
        lastBundleId = bundleId
    }
    /// Lookup by id, optionally pinned to the snapshot generation that
    /// produced the id: if the store was replaced since (async warm /
    /// return_state / fresh snapshot), fail closed instead of silently
    /// re-indexing into the new store's same-seq-different-element.
    func lookup(_ id: String, expectedGeneration: Int? = nil) throws -> (AXUIElement, ElementMeta) {
        snapLock.lock(); defer { snapLock.unlock() }
        if let expectedGeneration, expectedGeneration != generation {
            throw ToolFailure("ELEMENT_STALE",
                "Snapshot generation changed (\(expectedGeneration) -> \(generation)) between resolve and actuation; refusing to re-index into a replaced store.",
                details: ["snapshot_id": snapshotId, "generation": generation, "expected_generation": expectedGeneration])
        }
        guard let el = elements[id], let m = meta[id] else {
            throw ToolFailure("ELEMENT_STALE",
                "Element id '\(id)' is not in the current snapshot. Call get_app_state again and use a fresh id — ids expire on every snapshot.",
                details: ["snapshot_id": snapshotId, "generation": generation])
        }
        // Fingerprint-lite, fail-closed: a dead/removed element reads back
        // nil/empty role and must NOT pass (previously fell through to
        // snapshot-coordinate clicks on whatever now occupies the spot).
        let liveRole = AX.str(el, kAXRoleAttribute) ?? ""
        if liveRole.isEmpty || (!m.role.isEmpty && liveRole != m.role) {
            throw ToolFailure("ELEMENT_STALE",
                "Element '\(id)' no longer exists as role '\(m.role)' (live role: '\(liveRole.isEmpty ? "<gone>" : liveRole)'). Re-snapshot with get_app_state.",
                details: ["snapshot_id": snapshotId, "generation": generation])
        }
        return (el, m)
    }
}

final class ServerState {
    private var sessions: [String: SessionState] = [:]
    func session(_ id: String) -> SessionState {
        if let s = sessions[id] { return s }
        let s = SessionState()
        sessions[id] = s
        return s
    }
}

let serverState = ServerState()
