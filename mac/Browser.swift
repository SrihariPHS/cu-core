import Foundation

private struct BrowserTarget: Codable {
    let id: String
    let title: String?
    let url: String?
    let type: String?
    let webSocketDebuggerUrl: String?
}

private func browserPort(_ args: [String: Any]) throws -> Int {
    let value: Int
    if let n = args["port"] as? NSNumber { value = n.intValue }
    else if let s = args["port"] as? String, let n = Int(s) { value = n }
    else { value = 9222 }
    guard (1...65535).contains(value) else { throw CUError("browser port must be between 1 and 65535") }
    return value
}

private func browserTargets(port: Int) throws -> [BrowserTarget] {
    let url = URL(string: "http://127.0.0.1:\(port)/json/list")!
    let data: Data
    do { data = try Data(contentsOf: url, options: .uncached) }
    catch { throw CUError("browser remote debugging is unavailable on port \(port): enable --remote-debugging-port=\(port) on a dedicated browser profile") }
    do { return try JSONDecoder().decode([BrowserTarget].self, from: data) }
    catch { throw CUError("browser returned an invalid DevTools target list on port \(port)") }
}

private func targetFor(_ args: [String: Any], _ targets: [BrowserTarget]) throws -> BrowserTarget {
    let wanted = (args["target_id"] as? String) ?? (args["tab_id"] as? String)
    let pages = targets.filter { ($0.type ?? "page") == "page" && $0.webSocketDebuggerUrl != nil }
    if let wanted {
        guard let hit = pages.first(where: { $0.id == wanted }) else { throw CUError("no browser tab matches target_id \"\(wanted)\": call get_browser_state again") }
        return hit
    }
    guard pages.count == 1, let hit = pages.first else {
        if pages.isEmpty { throw CUError("no controllable browser tabs were found") }
        throw CUError("browser target is ambiguous: pass target_id from get_browser_state")
    }
    return hit
}

private func displayText(_ value: String) -> String {
    value.replacingOccurrences(of: "\\", with: "\\\\")
        .replacingOccurrences(of: "\r", with: "\\r")
        .replacingOccurrences(of: "\n", with: "\\n")
        .replacingOccurrences(of: "\"", with: "\\\"")
}

func browserPrepare(_ args: [String: Any]) throws -> Reply {
    let port = try browserPort(args)
    let targets = try browserTargets(port: port)
    let pages = targets.filter { ($0.type ?? "page") == "page" }
    guard !pages.isEmpty else { throw CUError("browser remote debugging is enabled, but it has no page targets") }
    let lines = pages.map { target in
        let title = (target.title ?? "").isEmpty ? "(untitled)" : target.title!
        return "\(displayText(target.id)) \"\(displayText(title))\" \(displayText(target.url ?? "about:blank"))"
    }
    return Reply(text: "browser CDP ready on port \(port)\n" + lines.joined(separator: "\n"))
}

func browserState(_ args: [String: Any]) throws -> Reply {
    let port = try browserPort(args)
    let targets = try browserTargets(port: port)
    let pages = targets.filter { ($0.type ?? "page") == "page" }
    let encoded = try JSONEncoder().encode(pages)
    return Reply(text: String(decoding: encoded, as: UTF8.self))
}

func browserCDP(_ args: [String: Any]) throws -> Reply {
    let port = try browserPort(args)
    guard let method = args["method"] as? String, !method.isEmpty, method.count <= 200,
          method.range(of: "^[A-Za-z][A-Za-z0-9_.-]*$", options: .regularExpression) != nil else {
        throw CUError("browser_cdp needs a valid method such as Runtime.evaluate")
    }
    let targets = try browserTargets(port: port)
    let target = try targetFor(args, targets)
    guard let endpoint = target.webSocketDebuggerUrl, let url = URL(string: endpoint) else { throw CUError("browser target has no DevTools WebSocket endpoint") }
    var params = args["params"] as? [String: Any] ?? [:]
    params.removeValue(forKey: "target_id"); params.removeValue(forKey: "tab_id"); params.removeValue(forKey: "port"); params.removeValue(forKey: "method")
    let request: [String: Any] = ["id": 1, "method": method, "params": params]
    let payload = try JSONSerialization.data(withJSONObject: request, options: [])
    let session = URLSession(configuration: .ephemeral)
    let socket = session.webSocketTask(with: url)
    let done = DispatchSemaphore(value: 0)
    let answerLock = NSLock()
    var answer: Result<Data, Error> = .failure(CUError("browser CDP timed out"))
    var finished = false
    func finish(_ result: Result<Data, Error>) {
        answerLock.lock()
        guard !finished else { answerLock.unlock(); return }
        finished = true
        answer = result
        answerLock.unlock()
        done.signal()
    }
    let deadline = Date().addingTimeInterval(15)
    var receiveNext: (() -> Void)!
    receiveNext = {
        guard Date() < deadline else { finish(.failure(CUError("browser CDP timed out after 15 seconds"))); return }
        socket.receive { result in
            switch result {
            case .failure(let error): finish(.failure(error))
            case .success(let message):
                let data: Data?
                switch message {
                case .string(let text): data = Data(text.utf8)
                case .data(let bytes): data = bytes
                @unknown default: data = nil
                }
                guard let data else { finish(.failure(CUError("browser returned an unknown CDP message"))); return }
                if let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                   let id = object["id"] as? NSNumber, id.intValue == 1 {
                    finish(.success(data))
                } else {
                    // Events can arrive before the command response. Ignore them
                    // and keep receiving until the response with our id arrives.
                    receiveNext()
                }
            }
        }
    }
    socket.resume()
    socket.send(.string(String(decoding: payload, as: UTF8.self))) { error in
        if let error { finish(.failure(error)); return }
        receiveNext()
    }
    guard done.wait(timeout: .now() + 15) == .success else { socket.cancel(with: .goingAway, reason: nil); session.invalidateAndCancel(); throw CUError("browser CDP timed out after 15 seconds") }
    socket.cancel(with: .goingAway, reason: nil); session.invalidateAndCancel()
    answerLock.lock(); let result = answer; answerLock.unlock()
    switch result {
    case .failure(let error): throw CUError("browser CDP failed: \(error.localizedDescription)")
    case .success(let data): return Reply(text: String(decoding: data, as: UTF8.self))
    }
}
