import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

patch("Actions.swift", [(
"""func frameObj(_ f: CGRect?) -> [String: Any]? {""",
"""/// Re-validate an element's live role immediately before acting (the snapshot
/// store can be swapped by a concurrent fresh snapshot between lookup and act).
func revalidateRole(_ el: AXUIElement, meta: ElementMeta, eid: String) throws {
    let live = AX.str(el, kAXRoleAttribute) ?? ""
    if live.isEmpty || (!meta.role.isEmpty && live != meta.role) {
        throw ToolFailure("ELEMENT_STALE",
            "Element '\\(eid)' changed or vanished since the snapshot (live role: '\\(live.isEmpty ? "<gone>" : live)'). Re-snapshot with get_app_state.")
    }
}

func frameObj(_ f: CGRect?) -> [String: Any]? {"""),
(
"""        pidForState = meta.pid
        bundleForState = meta.bundleId
        obj["element_id"] = eid""",
"""        try revalidateRole(el, meta: meta, eid: eid)
        pidForState = meta.pid
        bundleForState = meta.bundleId
        obj["element_id"] = eid"""),
(
"""    try Safety.requireConfirmIfDestructive(title: meta.title, confirm: a.bool("confirm"))

    let raw = a["value"]!""",
"""    try Safety.requireConfirmIfDestructive(title: meta.title, confirm: a.bool("confirm"))
    try revalidateRole(el, meta: meta, eid: eid)

    let raw = a["value"]!""")])

patch("MCPServer.swift", [(
"""        let id = req["id"]
        let method = req["method"] as? String ?? \"\"""",
"""        let id = req["id"]
        // Requests must carry an id; id-less messages are notifications and
        // must never execute tools (absorb silently).
        guard id != nil else { return nil }
        let method = req["method"] as? String ?? \"\""""),
(
"""            let clientVersion = params.str("protocolVersion") ?? "2024-11-05\"""",
"""            let supportedVersions = ["2024-11-05", "2025-03-26", "2025-06-18"]
            let requested = params.str("protocolVersion") ?? "2024-11-05"
            let clientVersion = supportedVersions.contains(requested) ? requested : "2024-11-05\"""")])

patch("main.swift", [(
"""logErr("coreuse \\(CoreuseVersion.value) starting (stdio MCP, \\(toolSpecs.count) tools)")

while let line = readLine() {""",
"""logErr("coreuse \\(CoreuseVersion.value) starting (stdio MCP, \\(toolSpecs.count) tools)")

// Capped line reader: stdlib readLine() has no length limit (multi-MB lines
// would OOM / block the loop). Lines over 16 MB are dropped to their newline
// and answered with a parse error.
private var pending = Data()
private let oversizeSentinel = "\\u{1}OVERSIZE"
private func nextLine() -> String? {
    while true {
        if let nl = pending.firstIndex(of: 0x0A) {
            let lineData = pending[..<nl]
            pending.removeSubrange(pending.startIndex...nl)
            return String(decoding: lineData, as: UTF8.self)
        }
        if pending.count > 16 * 1024 * 1024 {
            pending.removeAll()
            while true {
                let c = FileHandle.standardInput.readData(upToCount: 65536) ?? Data()
                if c.isEmpty || c.contains(0x0A) { break }
            }
            return oversizeSentinel
        }
        let chunk = FileHandle.standardInput.readData(upToCount: 65536) ?? Data()
        if chunk.isEmpty {
            if pending.isEmpty { return nil }
            let s = String(decoding: pending, as: UTF8.self)
            pending.removeAll()
            return s
        }
        pending.append(chunk)
    }
}

while let line = nextLine() {
    if line == oversizeSentinel {
        let err = MCPServer.error(id: nil, code: -32700, message: "Parse error: line exceeds 16 MB limit.")
        FileHandle.standardOutput.write(Data(jsonText(err).utf8))
        FileHandle.standardOutput.write(Data("\\n".utf8))
        continue
    }""")])
print("batch B3c done")
