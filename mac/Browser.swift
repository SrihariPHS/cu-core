import Foundation

// Browser support is deliberately kept transport-only. Routing and tool semantics live
// outside this file so a caller can reuse one checked connection for a serial batch.
struct BrowserTarget: Codable {
    let id: String
    let title: String?
    let url: String?
    let type: String?
    let webSocketDebuggerUrl: String?
}

private let browserMaximumTargetBytes = 1_048_576

func browserPort(_ args: [String: Any]) throws -> Int {
    guard let raw = args["port"] else { return 9222 }
    let value: Int?
    if let n = raw as? NSNumber, n.doubleValue.rounded() == n.doubleValue {
        value = Int(exactly: n.intValue)
    } else if let s = raw as? String {
        value = Int(s)
    } else {
        value = nil
    }
    guard let value, (1...65535).contains(value) else {
        throw CUError("browser port must be an integer between 1 and 65535")
    }
    return value
}

private func browserRemaining(_ deadline: DispatchTime) -> TimeInterval {
    let now = DispatchTime.now().uptimeNanoseconds
    let end = deadline.uptimeNanoseconds
    guard end > now else { return 0 }
    return TimeInterval(end - now) / 1_000_000_000
}

private func browserWait(_ signal: DispatchSemaphore, _ deadline: DispatchTime) throws {
    while true {
        let remaining = browserRemaining(deadline)
        guard remaining > 0 else { throw CUError("browser operation timed out") }
        if signal.wait(timeout: .now() + min(remaining, 0.05)) == .success { return }
        if Session.current.isCancelled { throw CUError("browser operation cancelled") }
    }
}

// A target list that redirects could send the request anywhere: it is not followed.
private final class BrowserNoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}

private func browserHTTPData(_ url: URL, deadline: DispatchTime) throws -> Data {
    let remaining = browserRemaining(deadline)
    guard remaining > 0 else { throw CUError("browser remote debugging timed out") }
    let configuration = URLSessionConfiguration.ephemeral
    configuration.timeoutIntervalForRequest = remaining
    configuration.timeoutIntervalForResource = remaining
    let session = URLSession(configuration: configuration, delegate: BrowserNoRedirect(), delegateQueue: nil)
    let signal = DispatchSemaphore(value: 0)
    let lock = NSLock()
    var result: Result<(Data, HTTPURLResponse), Error>?
    let task = session.dataTask(with: url) { data, response, error in
        lock.lock()
        defer { lock.unlock(); signal.signal() }
        if let error { result = .failure(error); return }
        guard let data, let response = response as? HTTPURLResponse else {
            result = .failure(CUError("browser returned no HTTP response")); return
        }
        result = .success((data, response))
    }
    task.resume()
    do { try browserWait(signal, deadline) }
    catch {
        task.cancel(); session.invalidateAndCancel()
        throw error
    }
    session.invalidateAndCancel()
    lock.lock(); let reply = result; lock.unlock()
    guard let reply else { throw CUError("browser remote debugging returned no response") }
    switch reply {
    case .failure(let error): throw CUError("browser remote debugging failed: \(error.localizedDescription)")
    case .success(let pair):
        let (data, response) = pair
        guard (200..<300).contains(response.statusCode) else {
            throw CUError("browser remote debugging returned HTTP \(response.statusCode)")
        }
        guard data.count <= browserMaximumTargetBytes else {
            throw CUError("browser remote debugging target list is larger than 1 MiB")
        }
        return data
    }
}

func browserTargets(port: Int, deadline: DispatchTime = .now() + 3) throws -> [BrowserTarget] {
    guard (1...65535).contains(port) else { throw CUError("browser port must be an integer between 1 and 65535") }
    guard let url = URL(string: "http://127.0.0.1:\(port)/json/list") else {
        throw CUError("browser remote debugging URL is invalid")
    }
    let data: Data
    do { data = try browserHTTPData(url, deadline: deadline) }
    catch let error as CUError { throw error }
    catch { throw CUError("browser remote debugging is unavailable on port \(port): \(error)") }
    do { return try JSONDecoder().decode([BrowserTarget].self, from: data) }
    catch { throw CUError("browser returned an invalid DevTools target list on port \(port)") }
}

func targetFor(_ args: [String: Any], _ targets: [BrowserTarget]) throws -> BrowserTarget {
    let wanted = (args["target_id"] as? String) ?? (args["tab_id"] as? String)
    let pages = targets.filter { ($0.type ?? "page") == "page" && $0.webSocketDebuggerUrl != nil }
    if let wanted {
        guard let hit = pages.first(where: { $0.id == wanted }) else {
            throw CUError("no browser tab matches target_id \"\(wanted)\": call get_browser_state again")
        }
        return hit
    }
    guard pages.count == 1, let hit = pages.first else {
        if pages.isEmpty { throw CUError("no controllable browser tabs were found") }
        throw CUError("browser target is ambiguous: pass target_id from get_browser_state")
    }
    return hit
}

private func localWebSocketURL(_ endpoint: String, port: Int) throws -> URL {
    guard let url = URL(string: endpoint), url.scheme?.lowercased() == "ws",
          let host = url.host?.lowercased(), ["127.0.0.1", "::1"].contains(host),
          url.port == port else {
        throw CUError("browser target has a non-local or mismatched DevTools WebSocket endpoint")
    }
    return url
}

private let browserGone = "the tab or the browser closed, or its DevTools connection was lost"

final class BrowserCDPConnection {
    private let session: URLSession
    private let socket: URLSessionWebSocketTask
    private var deadline: DispatchTime
    private var nextID = 0
    /// Messages of dialogs that came up and were dismissed: page text, so only ever handed back as data.
    private(set) var dialogs: [String] = []
    /// Frames that have said they are about to leave their page and have not arrived yet.
    private(set) var loading: Set<String> = []

    init(target: BrowserTarget, port: Int) throws {
        guard let endpoint = target.webSocketDebuggerUrl else {
            throw CUError("browser target has no DevTools WebSocket endpoint")
        }
        let url = try localWebSocketURL(endpoint, port: port)
        session = URLSession(configuration: .ephemeral)
        socket = session.webSocketTask(with: url)
        socket.maximumMessageSize = browserMaximumTargetBytes
        deadline = .now() + 15
        socket.resume()
    }

    /// The time the calls from here on have, together.
    func allow(_ seconds: Double) { deadline = .now() + seconds }

    private func send(_ method: String, _ params: [String: Any]) throws -> Int {
        nextID += 1
        let payload: String
        do {
            payload = String(decoding: try JSONSerialization.data(withJSONObject: ["id": nextID, "method": method, "params": params]), as: UTF8.self)
        } catch { throw CUError("browser CDP parameters are not JSON-compatible") }
        let sent = DispatchSemaphore(value: 0)
        var failure: Error?
        socket.send(.string(payload)) { failure = $0; sent.signal() }
        try browserWait(sent, deadline)
        if failure != nil { throw CUError(browserGone) }
        return nextID
    }

    func call(_ method: String, _ params: [String: Any] = [:]) throws -> [String: Any] {
        guard method.count <= 200,
              method.range(of: "^[A-Za-z][A-Za-z0-9_.-]*$", options: .regularExpression) != nil else {
            throw CUError("browser_cdp needs a valid method such as Runtime.evaluate")
        }
        let id = try send(method, params)
        while true {
            let received = DispatchSemaphore(value: 0)
            var reply: Result<URLSessionWebSocketTask.Message, Error>?
            socket.receive { reply = $0; received.signal() }
            try browserWait(received, deadline)
            let data: Data
            switch reply {
            case .success(.string(let text))?: data = Data(text.utf8)
            case .success(.data(let bytes))?: data = bytes
            case .failure(let error)?:
                if (error as NSError).domain == NSPOSIXErrorDomain, (error as NSError).code == Int(EMSGSIZE) {
                    throw CUError("browser CDP response is too large (over 1 MiB)")
                }
                throw CUError(browserGone)
            default: continue
            }
            guard data.count <= browserMaximumTargetBytes else { throw CUError("browser CDP response is too large (over 1 MiB)") }
            guard let envelope = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                throw CUError("browser returned an invalid CDP message")
            }
            if let event = envelope["method"] as? String {
                let detail = envelope["params"] as? [String: Any] ?? [:]
                let frame = detail["frameId"] as? String ?? ""
                switch event {
                // A dialog stops the page until it is answered, and the command that opened it with it.
                case "Page.javascriptDialogOpening":
                    if dialogs.count < 20 { dialogs.append(String((detail["message"] as? String ?? "").prefix(500))) }
                    let leaving = detail["type"] as? String == "beforeunload"
                    _ = try send("Page.handleJavaScriptDialog", ["accept": false])
                    // Chrome never answers a navigation that its page turned down.
                    if leaving, method == "Page.navigate" { throw CUError("the page asked to stay open (beforeunload), so it was not left") }
                case "Page.frameRequestedNavigation":
                    if detail["disposition"] as? String == "currentTab" { loading.insert(frame) }
                case "Page.frameStoppedLoading", "Page.navigatedWithinDocument", "Page.frameDetached": loading.remove(frame)
                case "Inspector.detached", "Inspector.targetCrashed": throw CUError(browserGone)
                default: break
                }
                continue
            }
            if (envelope["id"] as? NSNumber)?.intValue == id {
                if let error = envelope["error"] as? [String: Any] {
                    let code = (error["code"] as? NSNumber).map { String($0.intValue) } ?? "unknown"
                    let message = error["message"] as? String ?? "unknown CDP error"
                    throw CUError("browser CDP error (\(code)): \(message)")
                }
                return envelope
            }
            // Responses to an earlier command are ignored.
        }
    }

    func close() {
        socket.cancel(with: .goingAway, reason: nil)
        session.invalidateAndCancel()
    }

    deinit { close() }
}

private func displayText(_ value: String) -> String {
    value.replacingOccurrences(of: "\\", with: "\\\\")
        .replacingOccurrences(of: "\r", with: "\\r")
        .replacingOccurrences(of: "\n", with: "\\n")
        .replacingOccurrences(of: "\"", with: "\\\"")
}

// Legacy one-shot wrappers remain for existing callers. New code should create one
// BrowserCDPConnection and call it serially for a batch.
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
    let encoded = try JSONEncoder().encode(targets.filter { ($0.type ?? "page") == "page" })
    return Reply(text: String(decoding: encoded, as: UTF8.self))
}

func browserCDP(_ args: [String: Any]) throws -> Reply {
    let port = try browserPort(args)
    guard let method = args["method"] as? String else { throw CUError("browser_cdp needs a valid method such as Runtime.evaluate") }
    let target = try targetFor(args, try browserTargets(port: port))
    let params = args["params"] as? [String: Any] ?? [:]
    let connection = try BrowserCDPConnection(target: target, port: port)
    defer { connection.close() }
    let envelope = try connection.call(method, params)
    return Reply(text: json(envelope))
}
