import Foundation

// A compact, bounded browser surface modelled on Cua's packed browser tool.
// All steps share one checked CDP connection so a batch does not pay the
// target-discovery and WebSocket setup cost for every action.
private let browserStepLimit = 20
private let browserResultLimit = 64 * 1024

private func browserString(_ value: Any?) -> String? {
    if let value = value as? String { return value }
    if let value = value as? NSNumber { return value.stringValue }
    return nil
}

private func browserNumber(_ value: Any?, default fallback: Double = 0) -> Double {
    if let value = value as? NSNumber { return value.doubleValue }
    if let value = value as? String, let number = Double(value) { return number }
    return fallback
}

private func browserBool(_ value: Any?, default fallback: Bool = false) -> Bool {
    if let value = value as? Bool { return value }
    if let value = value as? NSNumber { return value.boolValue }
    return fallback
}

private func browserJSON(_ value: Any) -> Any {
    if let value = value as? [String: Any] { return value }
    if let value = value as? [Any] { return value }
    if value is NSNull { return NSNull() }
    return value
}

private func browserEnvelopeValue(_ envelope: [String: Any]) -> Any {
    if let result = envelope["result"] { return browserJSON(result) }
    return browserJSON(envelope)
}

private func browserEvaluate(_ connection: BrowserCDPConnection, _ expression: String, awaitPromise: Bool = true) throws -> Any {
    let envelope = try connection.call("Runtime.evaluate", [
        "expression": expression,
        "awaitPromise": awaitPromise,
        "returnByValue": true,
        "userGesture": true,
    ])
    guard let result = envelope["result"] as? [String: Any] else {
        throw CUError("browser evaluation returned no result")
    }
    if let exception = result["exceptionDetails"] as? [String: Any] {
        let description = (exception["exception"] as? [String: Any])?["description"] as? String
            ?? exception["text"] as? String ?? "JavaScript evaluation failed"
        throw CUError(description)
    }
    return (result["result"] as? [String: Any])?["value"] ?? NSNull()
}

private func browserSnapshot(_ connection: BrowserCDPConnection, query: String? = nil) throws -> [String: Any] {
    var expression = """
    (() => {
      const controls = [...document.querySelectorAll('a,button,input,textarea,select,[role="button"]')]
        .slice(0, 200).map((e, i) => ({
          index:i, tag:e.tagName.toLowerCase(), text:(e.innerText || e.value || e.getAttribute('aria-label') || '').trim().slice(0,200),
          disabled:!!e.disabled
        }));
      return {title:document.title, url:location.href, text:(document.body?.innerText || '').slice(0,12000), controls};
    })()
    """
    if let query, !query.isEmpty {
        let encoded = try JSONSerialization.data(withJSONObject: [query])
        let literal = String(decoding: encoded, as: UTF8.self).dropFirst().dropLast()
        expression = "(() => { const s = \(literal); const e = document.querySelector(s); return {title:document.title, url:location.href, text:(e?.innerText || e?.value || '').slice(0,12000), controls:[]}; })()"
    }
    guard let result = try browserEvaluate(connection, expression) as? [String: Any] else {
        throw CUError("browser state read-back was not an object")
    }
    return result
}

private func browserSelectorExpression(_ selector: String, _ action: String) throws -> String {
    let data = try JSONSerialization.data(withJSONObject: [selector])
    let encoded = String(decoding: data, as: UTF8.self).dropFirst().dropLast()
    return """
    (() => { const selector = \(encoded); const e = document.querySelector(selector); if (!e) throw new Error('selector not found: ' + selector); \(action); return {tag:e.tagName.toLowerCase(), text:(e.innerText || e.value || '').slice(0,200)}; })()
    """
}

private func browserStep(_ connection: BrowserCDPConnection, _ step: [String: Any]) throws -> Any {
    let operations = ["navigate", "click", "type", "scroll", "eval", "cdp"].filter { step[$0] != nil }
    guard operations.count == 1 else { throw CUError("each browser step must contain exactly one operation") }
    if let url = browserString(step["navigate"]) {
        guard url.utf8.count <= 8192 else { throw CUError("browser URL is too long") }
        guard let parsed = URL(string: url), ["http", "https"].contains(parsed.scheme?.lowercased() ?? "") || url == "about:blank" else {
            throw CUError("browser navigate only accepts http, https, or about:blank URLs")
        }
        return browserEnvelopeValue(try connection.call("Page.navigate", ["url": url]))
    }
    if let selector = browserString(step["click"]) {
        guard selector.utf8.count <= 4096 else { throw CUError("browser selector is too long") }
        return try browserEvaluate(connection, browserSelectorExpression(selector, "e.click()"))
    }
    if let point = step["click"] as? [Any], point.count == 2 {
        let x = browserNumber(point[0]), y = browserNumber(point[1])
        _ = try connection.call("Input.dispatchMouseEvent", ["type":"mouseMoved", "x":x, "y":y])
        _ = try connection.call("Input.dispatchMouseEvent", ["type":"mousePressed", "x":x, "y":y, "button":"left", "clickCount":1])
        return browserEnvelopeValue(try connection.call("Input.dispatchMouseEvent", ["type":"mouseReleased", "x":x, "y":y, "button":"left", "clickCount":1]))
    }
    if let type = step["type"] as? String {
        guard !type.isEmpty else { throw CUError("browser type text cannot be empty") }
        guard type.utf8.count <= 256 * 1024 else { throw CUError("browser type text is too long") }
        if let selector = browserString(step["selector"]) {
            guard selector.utf8.count <= 4096 else { throw CUError("browser selector is too long") }
            let clear = browserBool(step["replace"]) ? "e.focus(); e.select?.();" : "e.focus();"
            _ = try browserEvaluate(connection, browserSelectorExpression(selector, clear))
        }
        return browserEnvelopeValue(try connection.call("Input.insertText", ["text": type]))
    }
    if step["scroll"] != nil {
        let direction = browserString(step["scroll"])?.lowercased() ?? "down"
        let amount = browserNumber(step["amount"], default: 600) * (direction == "up" || direction == "left" ? -1 : 1)
        let horizontal = direction == "left" || direction == "right"
        return browserEnvelopeValue(try connection.call("Input.dispatchMouseEvent", [
            "type": "mouseWheel", "x": browserNumber(step["x"], default: 10), "y": browserNumber(step["y"], default: 10),
            "deltaX": horizontal ? amount : 0, "deltaY": horizontal ? 0 : amount,
        ]))
    }
    if let script = browserString(step["eval"]) {
        guard script.utf8.count <= 128 * 1024 else { throw CUError("browser evaluation script is too long") }
        return try browserEvaluate(connection, script)
    }
    if let method = browserString(step["cdp"]) {
        var params = step["params"] as? [String: Any] ?? [:]
        if step["params"] is NSNull { params = [:] }
        return browserEnvelopeValue(try connection.call(method, params))
    }
    throw CUError("unsupported browser step, expected navigate, click, type, scroll, eval, or cdp")
}

func browserBatch(_ args: [String: Any]) throws -> Reply {
    if let profile = browserString(args["profile"]), profile.hasPrefix("isolated") {
        throw CUError("browser profile \"\(profile)\" is unsupported on macOS cu-core: use a dedicated remote-debugging profile explicitly")
    }
    let steps = args["steps"] as? [[String: Any]] ?? []
    guard steps.count <= browserStepLimit else { throw CUError("browser accepts at most \(browserStepLimit) steps per call") }
    let port = try browserPort(args)
    let target = try targetFor(args, try browserTargets(port: port))
    let connection = try BrowserCDPConnection(target: target, port: port)
    defer { connection.close() }
    _ = try? connection.call("Page.enable")
    _ = try? connection.call("Runtime.enable")
    var results: [Any] = []
    for step in steps { results.append(try browserStep(connection, step)) }
    let state = try browserSnapshot(connection, query: browserString(args["query"]))
    let expected = browserString(args["expect"]).flatMap { $0.isEmpty ? nil : $0 }
    if let expected {
        let searchable = [state["title"] as? String, state["url"] as? String, state["text"] as? String]
            .compactMap { $0 }.joined(separator: "\n")
        guard searchable.localizedCaseInsensitiveContains(expected) else {
            throw CUError("browser expectation failed: page state does not contain \"\(expected)\"")
        }
    }
    let verified: Any = expected == nil ? NSNull() : true
    var response: [String: Any] = [
        "target_id": target.id,
        "steps": results,
        "state": state,
        "read_back": true,
        "verified": verified,
        "verification_note": expected == nil ? "state was read after the batch; pass expect to request an independent text check" : "expected text was checked in the returned page state",
        "via": "single-local-cdp-connection",
    ]
    let data = try JSONSerialization.data(withJSONObject: response)
    if data.count > browserResultLimit { response["state"] = ["title": state["title"] ?? "", "url": state["url"] ?? "", "text": String((state["text"] as? String ?? "").prefix(2000)), "controls": []] }
    return Reply(text: String(decoding: try JSONSerialization.data(withJSONObject: response), as: UTF8.self))
}
