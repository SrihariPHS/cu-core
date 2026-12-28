import Foundation
import QuartzCore

// A compact, bounded browser surface. All steps share one checked CDP connection, so a batch does not pay for target
// discovery and WebSocket setup at every step. The rule throughout: a step succeeds only if the page shows that it
// happened; otherwise it fails, names itself, and nothing after it runs.
private let browserStepLimit = 20
private let browserResultLimit = 64 * 1024
private let browserStepResultLimit = 8 * 1024

private func browserString(_ value: Any?) -> String? {
    if let value = value as? String { return value }
    if let value = value as? NSNumber { return value.stringValue }
    return nil
}

private func browserNumber(_ value: Any?) -> Double? {
    if let value = value as? NSNumber { return value.doubleValue }
    if let value = value as? String { return Double(value) }
    return nil
}

/// Words that came from a page or a caller, made harmless to print: one line, bounded, no forged lines.
private func browserQuoted(_ value: String, _ limit: Int = 200) -> String {
    let plain = String(value.prefix(limit).unicodeScalars.map { CharacterSet.controlCharacters.contains($0) && $0.value != 0x200D ? " " : Character($0) })
    return "\"" + plain.replacingOccurrences(of: "\"", with: "'") + "\""
}

private func browserLiteral(_ value: Any) throws -> String {
    let data = try JSONSerialization.data(withJSONObject: [value])
    return String(String(decoding: data, as: UTF8.self).dropFirst().dropLast())
}

private func browserEvaluate(_ connection: BrowserCDPConnection, _ expression: String) throws -> Any {
    let envelope = try connection.call("Runtime.evaluate", [
        "expression": expression, "awaitPromise": true, "returnByValue": true, "userGesture": true,
    ])
    guard let result = envelope["result"] as? [String: Any] else { throw CUError("browser evaluation returned no result") }
    if let exception = result["exceptionDetails"] as? [String: Any] {
        let description = (exception["exception"] as? [String: Any])?["description"] as? String
            ?? exception["text"] as? String ?? "JavaScript evaluation failed"
        throw CUError("JavaScript error " + browserQuoted(description.components(separatedBy: "\n    at ")[0], 500))
    }
    return (result["result"] as? [String: Any])?["value"] ?? NSNull()
}

/// The page is between two documents: ask again in a moment.
private func browserBetweenPages(_ error: Error) -> Bool {
    let text = "\(error)"
    return text.contains("context was destroyed") || text.contains("Cannot find context") || text.contains("Inspected target navigated")
}

// Shared by the page scripts. `>>>` steps into an open shadow root or a same-origin iframe; plain CSS keeps its meaning.
private let browserPageHelpers = """
// Chrome drops input sent to a page that has not been painted yet.
const painted = () => new Promise(done => { const limit = setTimeout(done, 1000), look = () => performance.getEntriesByType('paint').length ? (clearTimeout(limit), done()) : requestAnimationFrame(look); look(); });
const up = n => n.assignedSlot || n.parentNode || n.host || (n.defaultView && n.defaultView.frameElement) || null;
const within = (n, e) => { for (; n; n = up(n)) if (n === e) return true; return false; };
const isFrame = e => e.tagName === 'IFRAME' || e.tagName === 'FRAME';
const inner = f => { try { return f.contentDocument; } catch (_) { return null; } };
const disabled = e => { for (; e; e = up(e)) if (e.nodeType === 1 && (e.matches(':disabled') || e.getAttribute('aria-disabled') === 'true')) return true; return false; };
const describe = e => ({tag: e.tagName.toLowerCase(), id: e.id || undefined, text: String(e.innerText || (e.type === 'password' ? '' : e.value) || '').trim().slice(0, 80)});
const name = e => '<' + e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + '>';
const find = selector => {
  const parts = selector.split('>>>').map(s => s.trim()); let root = document, e = null;
  for (let i = 0; i < parts.length; i++) {
    try { e = root.querySelector(parts[i]); } catch (_) { return {error: 'invalid selector'}; }
    if (!e) return {missing: true};
    if (i + 1 === parts.length) return {e};
    if (e.shadowRoot) root = e.shadowRoot;
    else if (isFrame(e)) { root = inner(e); if (!root) return {error: 'cross-origin iframe: its content cannot be reached; click it by [x,y]'}; }
    else return {error: 'nothing to step into with >>> at ' + name(e) + ' (no open shadow root or iframe)'};
  }
};
// What a mouse at this point of the viewport would hit, through shadow roots and frames of the same origin.
const deepest = (x, y) => {
  let e = document.elementFromPoint(x, y);
  while (e) {
    let next = null;
    if (e.shadowRoot) next = e.shadowRoot.elementFromPoint(x, y);
    else if (isFrame(e) && inner(e)) { const r = e.getBoundingClientRect(); x -= r.left + e.clientLeft; y -= r.top + e.clientTop; next = inner(e).elementFromPoint(x, y); }
    if (!next || next === e) break;
    e = next;
  }
  return e;
};
"""

/// Run `body` in the page with `args`. With a selector in `args`, `e` is its element, waited for up to 2 s.
private func browserPage(_ connection: BrowserCDPConnection, _ args: [String: Any], _ body: String, element key: String? = "selector") throws -> [String: Any] {
    let selector = key.flatMap { args[$0] as? String }
    if let selector, selector.isEmpty || selector.utf8.count > 4096 { throw CUError("browser selector is empty or too long") }
    let found = selector == nil ? "" : "const hit_ = find(A[\(try browserLiteral(key!))]); if (!hit_.e) return hit_; const e = hit_.e;"
    let expression = "(async () => { const A = \(try browserLiteral(args)); \(browserPageHelpers)\n\(found)\n\(body)\n})()"
    let stop = CACurrentMediaTime() + 2
    while true {
        do {
            guard let result = try browserEvaluate(connection, expression) as? [String: Any] else { throw CUError("browser page script returned nothing") }
            if let error = result["error"] as? String { throw CUError(error + (selector.map { ": " + browserQuoted($0) } ?? "")) }
            if result["missing"] == nil { return result }
        } catch { if !browserBetweenPages(error) || CACurrentMediaTime() > stop { throw error } }
        if CACurrentMediaTime() > stop {
            throw CUError("selector not found: \(browserQuoted(selector ?? "")) (to reach into an iframe or shadow root write \"outer >>> inner\")")
        }
        Thread.sleep(forTimeInterval: 0.05)
    }
}

/// If the last input started the page on its way elsewhere, wait for it to arrive.
private func browserSettle(_ connection: BrowserCDPConnection) throws {
    let stop = CACurrentMediaTime() + 10
    while !connection.loading.isEmpty, CACurrentMediaTime() < stop {
        Thread.sleep(forTimeInterval: 0.02)
        do { _ = try browserEvaluate(connection, "0") } catch { if !browserBetweenPages(error) { throw error } }
    }
}

private func browserMouse(_ connection: BrowserCDPConnection, _ x: Double, _ y: Double) throws {
    _ = try connection.call("Input.dispatchMouseEvent", ["type": "mouseMoved", "x": x, "y": y])
    _ = try connection.call("Input.dispatchMouseEvent", ["type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1])
    _ = try connection.call("Input.dispatchMouseEvent", ["type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1])
}

// Listens, before the mouse moves, for the click to arrive where it is meant to.
private let browserArm = """
const record = window.__cuClick = {got: false};
e.ownerDocument.defaultView.addEventListener('click', ev => { if (ev.composedPath().includes(e)) record.got = true; }, {capture: true, once: true});
"""

private func browserClick(_ connection: BrowserCDPConnection, _ target: Any) throws -> Any {
    let info: [String: Any]
    if let selector = target as? String {
        info = try browserPage(connection, ["selector": selector], """
        await painted();
        if (disabled(e)) return {error: 'click target is disabled'};
        const style = e.ownerDocument.defaultView.getComputedStyle(e);
        if (!e.getClientRects().length || style.visibility !== 'visible') return {error: 'click target is not visible'};
        const centre = () => {
          const r = e.getClientRects()[0]; let x = r.left + r.width / 2, y = r.top + r.height / 2;
          for (let f = e.ownerDocument.defaultView.frameElement; f; f = f.ownerDocument.defaultView.frameElement) { const o = f.getBoundingClientRect(); x += o.left + f.clientLeft; y += o.top + f.clientTop; }
          return [x, y];
        };
        let [x, y] = centre(), hit = deepest(x, y);
        if (!hit || !within(hit, e)) { e.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'}); [x, y] = centre(); hit = deepest(x, y); }
        if (!hit) return {error: 'click target cannot be scrolled into view'};
        if (!within(hit, e)) return {error: 'click target is covered by ' + name(hit)};
        \(browserArm)
        return {x, y, target: describe(e)};
        """)
    } else {
        guard let point = target as? [Any], point.count == 2, let x = browserNumber(point[0]), let y = browserNumber(point[1]), x.isFinite, y.isFinite else {
            throw CUError("browser click takes a selector or [x,y] in viewport pixels")
        }
        info = try browserPage(connection, ["x": x, "y": y], """
        await painted();
        const e = A.x >= 0 && A.y >= 0 && A.x < innerWidth && A.y < innerHeight && deepest(A.x, A.y);
        if (!e) return {error: 'click point is outside the page viewport (' + innerWidth + 'x' + innerHeight + ')'};
        if (disabled(e)) return {error: 'click point is on a disabled element ' + name(e)};
        if (isFrame(e)) return {x: A.x, y: A.y, target: describe(e), unverified: true};
        \(browserArm)
        return {x: A.x, y: A.y, target: describe(e)};
        """)
    }
    var result = info["target"] as? [String: Any] ?? [:]
    try browserMouse(connection, browserNumber(info["x"]) ?? 0, browserNumber(info["y"]) ?? 0)
    if info["unverified"] != nil { result["unverified"] = "sent into a cross-origin frame" }
    else {
        // A document that is gone took the record with it: the click is what made it leave.
        do {
            if try browserEvaluate(connection, "window.__cuClick ? window.__cuClick.got : true") as? Bool == false {
                throw CUError("the click did not arrive at its target (it may have moved)")
            }
        } catch { if !browserBetweenPages(error) { throw error } }
    }
    try browserSettle(connection)
    return result
}

private func browserType(_ connection: BrowserCDPConnection, _ text: String, selector: String?, replace: Bool) throws -> Any {
    var args: [String: Any] = ["replace": replace]
    if let selector { args["selector"] = selector }
    let element = selector != nil ? "" : """
    let e = document.activeElement;
    while (e) { const next = e.shadowRoot ? e.shadowRoot.activeElement : isFrame(e) && inner(e) ? inner(e).activeElement : null; if (!next) break; e = next; }
    if (!e || e === e.ownerDocument.body) return {error: 'browser type needs a focused editable element or a selector'};
    """
    let read = "const rich = !('value' in e), value = () => rich ? e.textContent : e.value;"
    _ = try browserPage(connection, args, """
    \(element)
    const kinds = ['text', 'search', 'url', 'tel', 'email', 'password', 'number'];
    if (!(e.tagName === 'TEXTAREA' || (e.tagName === 'INPUT' && kinds.includes(e.type)) || e.isContentEditable)) return {error: 'browser type target is not a text field'};
    if (disabled(e) || e.readOnly) return {error: 'browser type target is disabled or read-only'};
    \(read)
    const doc = e.ownerDocument, had = doc.activeElement === e || e.getRootNode().activeElement === e;
    e.focus();
    if (!(doc.activeElement === e || e.getRootNode().activeElement === e || (e.isContentEditable && within(e, doc.activeElement)))) return {error: 'browser type target did not take the focus'};
    const selection = doc.defaultView.getSelection();
    if (A.replace) { if (rich) selection.selectAllChildren(e); else e.select(); }
    else if (!had) {  // add at the end, not wherever the caret of a field nobody was in happens to be
      if (rich) { selection.selectAllChildren(e); selection.collapseToEnd(); }
      else if (e.selectionStart !== null) e.setSelectionRange(e.value.length, e.value.length);
    }
    window.__cuType = {e, before: value()};
    return {};
    """)
    _ = try connection.call("Input.insertText", ["text": text])
    Thread.sleep(forTimeInterval: 0.01)  // a controlled input may still put its own value back
    args.removeValue(forKey: "selector")
    args["text"] = text
    let after = try browserPage(connection, args, """
    const record = window.__cuType; if (!record) return {value: null};
    const e = record.e; \(read)
    const tidy = s => (e.isContentEditable ? s.replace(/[\\r\\n]/g, '') : s.replace(/\\r\\n?/g, '\\n')).replace(/\\u00a0/g, ' ');
    const now = tidy(value()), want = tidy(A.text);
    const done = A.replace ? now === want : now.includes(want) && now !== tidy(record.before);
    return {done, value: e.type === 'password' ? '(hidden)' : value().slice(0, 200)};
    """)
    // The page went elsewhere as the text arrived, taking the field with it.
    guard let done = after["done"] as? Bool else { return ["typed": text.count] }
    let value = after["value"] as? String ?? ""
    guard done else { throw CUError("typed, but the field does not hold that text: it now holds \(browserQuoted(value))") }
    return ["typed": text.count, "value": value]
}

private func browserSelect(_ connection: BrowserCDPConnection, _ step: [String: Any]) throws -> Any {
    let object = step["select"] as? [String: Any]
    let selector = browserString(object?["selector"] ?? step["select"])
    let wanted = browserString(object?["value"] ?? object?["text"] ?? step["value"] ?? step["text"])
    guard let selector, let wanted else { throw CUError("browser select takes {select: selector, value: an option's value or text}") }
    return try browserPage(connection, ["selector": selector, "value": wanted], """
    if (e.tagName !== 'SELECT') return {error: 'browser select target is not a <select>'};
    const options = [...e.options], option = options.find(o => o.value === A.value) || options.find(o => o.text === A.value);
    if (!option) return {error: 'no such option in select'};
    if (disabled(e) || option.disabled || option.parentElement.disabled) return {error: 'the select or that option is disabled'};
    const view = e.ownerDocument.defaultView;
    e.focus(); option.selected = true;
    if (e.multiple) options.forEach(o => o.selected = o === option);
    e.dispatchEvent(new view.Event('input', {bubbles: true})); e.dispatchEvent(new view.Event('change', {bubbles: true}));
    if (!option.selected) return {error: 'the page put the old choice back in select'};
    return {value: e.value, text: option.text};
    """)
}

private func browserScroll(_ connection: BrowserCDPConnection, _ step: [String: Any]) throws -> Any {
    let direction = (step["scroll"] as? String)?.lowercased() ?? "down"
    guard ["up", "down", "left", "right"].contains(direction) else { throw CUError("browser scroll takes up, down, left or right") }
    let amount = abs(browserNumber(step["amount"]) ?? 600) * (direction == "up" || direction == "left" ? -1 : 1)
    let horizontal = direction == "left" || direction == "right"
    let x = browserNumber(step["x"]) ?? 10, y = browserNumber(step["y"]) ?? 10
    let info = try browserPage(connection, ["x": x, "y": y], """
    await painted();
    const e = deepest(A.x, A.y); if (!e) return {error: 'scroll point is outside the page viewport'};
    const record = window.__cuScroll = {moved: false, wheel: null};
    for (const doc of new Set([document, e.ownerDocument])) {
      doc.addEventListener('scroll', () => record.moved = true, {capture: true, once: true, passive: true});
      doc.defaultView.addEventListener('wheel', ev => record.wheel = ev, {capture: true, once: true, passive: true});
    }
    return {frame: isFrame(e)};
    """)
    _ = try connection.call("Input.dispatchMouseEvent", ["type": "mouseWheel", "x": x, "y": y, "deltaX": horizontal ? amount : 0, "deltaY": horizontal ? 0 : amount])
    if info["frame"] as? Bool == true { return ["unverified": "sent into a cross-origin frame"] }
    let stop = CACurrentMediaTime() + 0.5
    while true {
        let state = try browserEvaluate(connection, "(() => { const r = window.__cuScroll; return r ? {moved: r.moved, taken: !!(r.wheel && r.wheel.defaultPrevented)} : {moved: true}; })()") as? [String: Any]
        if state?["moved"] as? Bool == true { return ["scrolled": direction] }
        if CACurrentMediaTime() > stop {
            if state?["taken"] as? Bool == true { return ["taken_by_page": direction] }
            throw CUError("nothing scrolled: there is nothing further \(direction) at that point")
        }
        Thread.sleep(forTimeInterval: 0.02)
    }
}

private func browserNavigate(_ connection: BrowserCDPConnection, _ url: String) throws -> Any {
    guard url.utf8.count <= 8192 else { throw CUError("browser URL is too long") }
    guard url == "about:blank" || ["http", "https"].contains(URL(string: url)?.scheme?.lowercased() ?? "") else {
        throw CUError("browser navigate only accepts http, https, or about:blank URLs")
    }
    let result = try connection.call("Page.navigate", ["url": url])["result"] as? [String: Any] ?? [:]
    if let error = result["errorText"] as? String, !error.isEmpty { throw CUError("navigation failed: \(browserQuoted(error))") }
    if result["isDownload"] as? Bool == true { throw CUError("navigation started a download instead of opening a page") }
    let stop = CACurrentMediaTime() + 10
    while result["loaderId"] != nil {  // none: it only moved within the same document
        do { if try browserEvaluate(connection, "document.readyState") as? String == "complete" { break } }
        catch { if !browserBetweenPages(error) { throw error } }
        if CACurrentMediaTime() > stop { throw CUError("the page opened but was still loading after 10 s") }
        Thread.sleep(forTimeInterval: 0.02)
    }
    return ["navigated": true]
}

/// Whether the page's title, address or text has these words, giving a page that is still changing 2 s.
private func browserExpect(_ connection: BrowserCDPConnection, _ expected: String) throws {
    let script = "[document.title, location.href, document.body?.innerText || ''].join('\\n').toLowerCase().includes(\(try browserLiteral(expected)).toLowerCase())"
    let stop = CACurrentMediaTime() + 2
    while true {
        do { if try browserEvaluate(connection, script) as? Bool == true { return } }
        catch { if !browserBetweenPages(error) { throw error } }
        if CACurrentMediaTime() > stop { throw CUError("browser expectation failed: the page does not show \(browserQuoted(expected))") }
        Thread.sleep(forTimeInterval: 0.05)
    }
}

private let browserOperations = ["navigate", "click", "type", "scroll", "select", "expect", "eval", "cdp"]

private func browserStep(_ connection: BrowserCDPConnection, _ step: [String: Any]) throws -> Any {
    guard browserOperations.filter({ step[$0] != nil }).count == 1 else {
        throw CUError("each browser step must contain exactly one of " + browserOperations.joined(separator: ", "))
    }
    if let url = step["navigate"] as? String { return try browserNavigate(connection, url) }
    if let target = step["click"] { return try browserClick(connection, target) }
    if let text = step["type"] as? String {
        guard !text.isEmpty else { throw CUError("browser type text cannot be empty") }
        guard text.utf8.count <= 256 * 1024 else { throw CUError("browser type text is too long") }
        return try browserType(connection, text, selector: step["selector"] as? String, replace: (step["replace"] as? NSNumber)?.boolValue ?? false)
    }
    if step["scroll"] != nil { return try browserScroll(connection, step) }
    if step["select"] != nil { return try browserSelect(connection, step) }
    if let expected = step["expect"] as? String, !expected.isEmpty { try browserExpect(connection, expected); return true }
    if let script = step["eval"] as? String {
        guard script.utf8.count <= 128 * 1024 else { throw CUError("browser evaluation script is too long") }
        return try browserEvaluate(connection, script)
    }
    if let method = step["cdp"] as? String {
        let envelope = try connection.call(method, step["params"] as? [String: Any] ?? [:])
        return envelope["result"] ?? envelope
    }
    throw CUError("that step's value has the wrong type")
}

private func browserSnapshot(_ connection: BrowserCDPConnection, query: String?) throws -> [String: Any] {
    var args: [String: Any] = [:]
    if let query, !query.isEmpty {
        args["selector"] = query
        return try browserPage(connection, args, "return {title: document.title, url: location.href, text: String(e.innerText || (e.type === 'password' ? '' : e.value) || '').slice(0, 12000), controls: []};")
    }
    return try browserPage(connection, args, """
    const controls = [...document.querySelectorAll('a,button,input,textarea,select,[role="button"]')].slice(0, 200).map((e, i) => ({
      index: i, tag: e.tagName.toLowerCase(), text: String(e.innerText || (e.type === 'password' ? '' : e.value) || e.getAttribute('aria-label') || '').trim().slice(0, 200), disabled: !!e.disabled
    }));
    return {title: document.title, url: location.href, text: (document.body?.innerText || '').slice(0, 12000), controls};
    """)
}

/// A result too long to hand back whole is cut, and says so.
private func browserBounded(_ value: Any) -> Any {
    guard let data = try? JSONSerialization.data(withJSONObject: [value]), data.count > browserStepResultLimit else { return value }
    return ["truncated": true, "bytes": data.count - 2, "start": String(String(decoding: data.dropFirst(), as: UTF8.self).prefix(2000))]
}

func browserBatch(_ args: [String: Any]) throws -> Reply {
    if let profile = browserString(args["profile"]), profile.hasPrefix("isolated") {
        throw CUError("browser profile \(browserQuoted(profile)) is unsupported on macOS cu-core: use a dedicated remote-debugging profile explicitly")
    }
    // Steps that cannot be read must not look like steps that ran.
    guard let steps = args["steps"].map({ $0 as? [[String: Any]] }) ?? [] else { throw CUError("browser steps must be a list of objects; nothing was done") }
    guard steps.count <= browserStepLimit else { throw CUError("browser accepts at most \(browserStepLimit) steps per call") }
    let port = try browserPort(args)
    let target = try targetFor(args, try browserTargets(port: port))
    let connection = try BrowserCDPConnection(target: target, port: port)
    defer { connection.close() }
    // Page events carry the dialogs. A page that does not answer is most often one with a dialog already open.
    connection.allow(3)
    do { _ = try connection.call("Page.enable") } catch {
        connection.allow(2)
        guard (try? connection.call("Page.handleJavaScriptDialog", ["accept": false])) != nil else {
            throw CUError("the tab does not answer (\(error)); a dialog may be open in it. Nothing was done")
        }
        connection.allow(3)
        _ = try connection.call("Page.enable")
    }
    // A tab behind others takes input as the front one would, without being brought forward.
    _ = try? connection.call("Emulation.setFocusEmulationEnabled", ["enabled": true])
    func dismissed() -> String { connection.dialogs.isEmpty ? "" : " (dialogs dismissed: \(connection.dialogs.map { browserQuoted($0) }.joined(separator: ", ")))" }
    var results: [Any] = []
    for (index, step) in steps.enumerated() {
        connection.allow(15)
        do { results.append(browserBounded(try browserStep(connection, step))) }
        catch {
            let op = browserOperations.first { step[$0] != nil } ?? "?"
            throw CUError("browser step \(index + 1) (\(op)) failed: \(error)\(dismissed()). Steps done before it: \(index); later steps were not run")
        }
    }
    connection.allow(15)
    let expected = browserString(args["expect"]).flatMap { $0.isEmpty ? nil : $0 }
    let state: [String: Any]
    do {
        if let expected { try browserExpect(connection, expected) }
        state = try browserSnapshot(connection, query: args["query"] as? String)
    } catch { throw CUError("all \(steps.count) steps ran, then: \(error)\(dismissed())") }
    var response: [String: Any] = ["target_id": target.id, "steps": results, "state": state, "verified": expected == nil ? NSNull() : true,
        "read_back": true, "via": "single-local-cdp-connection",
        "verification_note": expected == nil ? "state was read after the batch; pass expect to request an independent text check" : "expected text was found in the page"]
    if !connection.dialogs.isEmpty { response["dialogs_dismissed"] = connection.dialogs }
    var data = try JSONSerialization.data(withJSONObject: response)
    if data.count > browserResultLimit {
        response["state"] = ["title": state["title"] ?? "", "url": state["url"] ?? "", "text": String((state["text"] as? String ?? "").prefix(2000)), "controls": [Any](), "truncated": true]
        data = try JSONSerialization.data(withJSONObject: response)
    }
    return Reply(text: String(decoding: data, as: UTF8.self))
}
