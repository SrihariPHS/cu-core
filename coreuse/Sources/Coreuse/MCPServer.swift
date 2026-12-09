import Foundation

enum CoreuseVersion { static let value = "1.0.0" }

/// MCP stdio transport: newline-delimited JSON-RPC 2.0 on stdout, logs on stderr.
enum MCPServer {
    static func result(id: Any?, _ result: Any) -> [String: Any] {
        ["jsonrpc": "2.0", "id": id ?? NSNull(), "result": result]
    }
    static func error(id: Any?, code: Int, message: String) -> [String: Any] {
        ["jsonrpc": "2.0", "id": id ?? NSNull(),
         "error": ["code": code, "message": message]]
    }

    /// Returns the response object for one input line, or nil for notifications.
    static func handle(line: String) -> [String: Any]? {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        guard let data = trimmed.data(using: .utf8),
              let parsed = try? JSONSerialization.jsonObject(with: data),
              let req = parsed as? [String: Any] else {
            return error(id: nil, code: -32700, message: "Parse error: expected a JSON-RPC object per line.")
        }
        let id = req["id"]
        // Requests must carry an id; id-less messages are notifications and
        // must never execute tools (absorb silently).
        guard id != nil else { return nil }
        let method = req["method"] as? String ?? ""
        let params = req.dict("params") ?? [:]

        switch method {
        case "initialize":
            let supportedVersions = ["2024-11-05", "2025-03-26", "2025-06-18"]
            let requested = params.str("protocolVersion") ?? "2024-11-05"
            let clientVersion = supportedVersions.contains(requested) ? requested : "2024-11-05"
            return result(id: id, [
                "protocolVersion": clientVersion,
                "capabilities": ["tools": ["listChanged": false]],
                "serverInfo": ["name": "coreuse", "version": CoreuseVersion.value],
            ])
        case "ping":
            return result(id: id, [:])
        case "tools/list":
            let tools: [[String: Any]] = toolSpecs.map {
                ["name": $0.name, "description": $0.description, "inputSchema": $0.schema]
            }
            return result(id: id, ["tools": tools])
        case "tools/call":
            guard let name = params.str("name") else {
                return error(id: id, code: -32602, message: "tools/call needs params.name.")
            }
            let args = params.dict("arguments") ?? [:]
            return callTool(id: id, name: name, args: args)
        default:
            if id == nil { return nil } // notifications/* absorbed silently
            return error(id: id, code: -32601, message: "Method not found: \(method)")
        }
    }

    private static func callTool(id: Any?, name: String, args: [String: Any]) -> [String: Any] {
        let sessionId = args.str("session_id") ?? "default"
        let t0 = Date()
        do {
            var outcome = try dispatchTool(name, args)
            stampOutcome(&outcome, session: serverState.session(sessionId))
            let ms = Int(Date().timeIntervalSince(t0) * 1000)
            Audit.record(session: sessionId, tool: name, args: args, ok: true, ms: ms)
            if mutatingTools.contains(name), name != "launch_app" { clearSnapCachePreserving(serverState.session(sessionId), preserving: outcome.preservedSnapshots) }
            var content: [[String: Any]] = []
            var textObj = outcome.object
            if outcome.imageData != nil { textObj.merge(outcome.imageMeta) { _, new in new } }
            if !textObj.isEmpty || outcome.imageData == nil {
                content.append(["type": "text", "text": jsonText(textObj)])
            }
            if let img = outcome.imageData {
                content.append(["type": "image",
                                "data": img.base64EncodedString(),
                                "mimeType": outcome.imageMime])
            }
            return result(id: id, ["content": content, "isError": false])
        } catch let f as ToolFailure {
            let ms = Int(Date().timeIntervalSince(t0) * 1000)
            Audit.record(session: sessionId, tool: name, args: args, ok: false, errorCode: f.code, ms: ms)
            if mutatingTools.contains(name), name != "launch_app" { clearSnapCache(serverState.session(sessionId)) }
            return result(id: id, ["content": [["type": "text", "text": jsonText(f.toObject())]], "isError": true])
        } catch {
            let ms = Int(Date().timeIntervalSince(t0) * 1000)
            Audit.record(session: sessionId, tool: name, args: args, ok: false, errorCode: "INTERNAL", ms: ms)
            if mutatingTools.contains(name), name != "launch_app" { clearSnapCache(serverState.session(sessionId)) }
            let f = ToolFailure("INTERNAL", "\(error)")
            return result(id: id, ["content": [["type": "text", "text": jsonText(f.toObject())]], "isError": true])
        }
    }
}
