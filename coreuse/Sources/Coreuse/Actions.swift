import AppKit
import ApplicationServices
import Foundation

// MARK: - Shared action helpers

func centerPoint(of frame: CGRect) -> CGPoint {
    CGPoint(x: frame.origin.x + frame.width / 2, y: frame.origin.y + frame.height / 2)
}
func liveCenter(_ el: AXUIElement, meta: ElementMeta) -> CGPoint? {
    // Live frame only: snapshot coords may belong to a moved/dead element.
    if let f = AX.frame(el) { return centerPoint(of: f) }
    _ = meta
    return nil
}
func bundleOfPid(_ pid: pid_t) -> String? {
    AppLifecycle.runningApp(pid: pid)?.bundleIdentifier
}
func denyCheck(_ a: [String: Any], pid: pid_t, meta: ElementMeta? = nil) throws {
    var bundle = meta?.bundleId ?? bundleOfPid(pid)
    if bundle == nil {
        // Registration lag right after launch: retry once, then fail closed.
        Thread.sleep(forTimeInterval: 0.1)
        bundle = bundleOfPid(pid)
    }
    guard let bundle else {
        if a.bool("allow_denied_app") { return }
        throw ToolFailure("SAFETY_DENIED_APP",
            "Could not resolve bundle id for pid \(pid) — refusing mutating action (fail-closed).",
            details: ["pid": Int(pid)])
    }
    try Safety.checkNotDenied(bundleId: bundle, allowOverride: a.bool("allow_denied_app"))
}

/// Default target pid: explicit arg, else the session's working app (last
/// snapshot), else frontmost. (Frontmost-only defaults sent keys to the user's
/// app whenever the agent hadn't activated the target.)
func workingPid(_ a: [String: Any], session: SessionState) -> pid_t {
    if let p = a.int("pid") { return pid_t(p) }
    if session.lastPid > 0 {
        // Stale session pid (previous app quit) must not become a blind target.
        return bundleOfPid(session.lastPid) != nil || AppLifecycle.runningApp(pid: session.lastPid) != nil
            ? session.lastPid : Background.frontmostPid()
    }
    return AppLifecycle.frontmostPid()
}

/// Poll an element's value until `text` appears or the value changes at all
/// (terminals echo input into scrollback asynchronously; text fields contain
/// the text immediately after AX insert / key delivery).
func pollValueLanded(_ el: AXUIElement, text: String, before: String?) -> Bool {
    for _ in 0..<8 {
        Thread.sleep(forTimeInterval: 0.1)
        let cur = AX.valueString(el) ?? ""
        if cur.contains(text) { return true }
        if let before, cur != before { return true }
    }
    return false
}

/// Strip combining marks so composed/decomposed readbacks (and fields that
/// drop accents) still verify against the expected text.
func strippedForVerification(_ s: String) -> String {
    let decomposed = s.decomposedStringWithCanonicalMapping
    return String(decomposed.unicodeScalars.filter { scalar in
        switch scalar.properties.generalCategory {
        case .nonspacingMark, .enclosingMark: return false
        default: return true
        }
    })
}
func valueMatchesExpected(_ actual: String, expected: String) -> Bool {
    let want = strippedForVerification(expected)
    if want.isEmpty { return true }
    let got = strippedForVerification(actual)
    return got == want || got.contains(want)
}
func strippedOccurrences(_ haystack: String, needle: String) -> Int {
    if needle.isEmpty { return 0 }
    var count = 0
    var searchStart = haystack.startIndex
    while searchStart < haystack.endIndex,
          let r = haystack.range(of: needle, range: searchStart..<haystack.endIndex) {
        count += 1
        searchStart = r.upperBound
    }
    return count
}
/// Strip trailing whitespace/newlines (scrollback padding after the
/// prompt line must not defeat suffix comparison).
func strippingTrailingWhitespace(_ s: String) -> String {
    var t = Substring(s)
    while let last = t.last, last.isWhitespace { t = t.dropLast() }
    return String(t)
}
/// Append-field landing test: the same element's value must have CHANGED
/// from `before` and CONTAIN the expected text (marks stripped; equals
/// is subsumed by contains). Contains alone suffices for append-only
/// fields (Terminal scrollback + prompt line) — but when `before`
/// already contained the expected text (e.g. the same command earlier
/// in scrollback), a NEW occurrence must appear, so a dropped/garbled
/// keystroke ("hi" -> "gi", no new "hi") still fails.
func typingLanded(beforeRaw: String?, beforeStripped: String?, want: String, current: String) -> Bool {
    if want.isEmpty { return true }
    let curS = strippedForVerification(current)
    guard curS.contains(want) else { return false }
    guard let beforeRaw else { return true }
    if current == beforeRaw { return false }
    let beforeS = beforeStripped ?? strippedForVerification(beforeRaw)
    let curT = strippingTrailingWhitespace(curS)
    let beforeT = strippingTrailingWhitespace(beforeS)
    // New landing at the end (append / prompt-redraw growth): accept iff
    // trailing-stripped after ends with expected and that ending is new
    // (before did not already end with it, or occurrences increased).
    // Redraw growth (delta > expected, cand23) passes; transpositions
    // (cand22) fail hasSuffix. Pure-append without suffix landing is a
    // garble/transposition — reject. Mid-text insertions fall through
    // to the occurrence rule below.
    if curT.hasSuffix(want) {
        return !beforeT.hasSuffix(want)
            || strippedOccurrences(curT, needle: want) > strippedOccurrences(beforeT, needle: want)
    }
    if current.hasPrefix(beforeRaw) || curS.hasPrefix(beforeS) { return false }
    if beforeS.contains(want) {
        return strippedOccurrences(curS, needle: want) > strippedOccurrences(beforeS, needle: want)
    }
    return true
}
/// Poll up to the FULL 800ms window before judging a mismatch: partial
/// echoes ("h" then "i" across reads) must get the whole window to
/// assemble. Unlike pollValueLanded, ANY change is not enough.
/// Schedule (round-13b): immediate first poll, then backoff — success
/// exits on the first poll after landing (typically poll 1-2) instead
/// of paying a fixed 100ms before the first check. Each poll is a
/// single-element AX.valueString read (no snapshot walk). Stripped
/// expected/before strings are computed once, not per poll.
func pollValueMatchesExpected(_ el: AXUIElement, expected: String, before: String?) -> (matched: Bool, actual: String?) {
    let want = strippedForVerification(expected)
    if want.isEmpty { return (true, AX.valueString(el)) }
    let beforeStripped = before.map { strippedForVerification($0) }
    var last: String? = nil
    for delay in [0.0, 0.03, 0.07, 0.12, 0.18, 0.20, 0.20] {
        if delay > 0 { Thread.sleep(forTimeInterval: delay) }
        let cur = AX.valueString(el)
        last = cur
        guard let cur else { continue }
        if typingLanded(beforeRaw: before, beforeStripped: beforeStripped, want: want, current: cur) { return (true, cur) }
    }
    return (false, last)
}
/// 200-char excerpt for failure details (diagnostics, not verification).
func verificationExcerpt(_ s: String) -> String {
    s.count > 200 ? String(s.prefix(200)) : s
}
/// Last-120-chars suffix for failure details: where a dropped/substituted
/// character sits (append fields put the typed text at the tail, which a
/// head excerpt truncates away).
func verificationSuffix(_ s: String) -> String {
    s.count > 120 ? String(s.suffix(120)) : s
}
/// First index where the landed delta region differs from expected
/// (pure-append case), or -1 when they match / not pure-append.
func firstMismatchIndex(expected: String, before: String, actual: String) -> Int {
    let expT = strippingTrailingWhitespace(strippedForVerification(expected))
    let beforeT = strippingTrailingWhitespace(strippedForVerification(before))
    let actualT = strippingTrailingWhitespace(strippedForVerification(actual))
    guard actualT.hasPrefix(beforeT) else { return -1 }
    let delta = Array(actualT.dropFirst(beforeT.count))
    let exp = Array(expT)
    for i in 0..<min(delta.count, exp.count) where delta[i] != exp[i] { return i }
    return -1
}
enum InsertedRangeClear { case cleared, nothingToClear, notIdentifiable }
/// Clear ONLY the pure-insertion range identifiable from before/after:
/// common prefix + common suffix must reconstruct `before` exactly when
/// the inserted range is removed. Anything else (replacement/deletion,
/// unselectable range, failed clear) is notIdentifiable and not touched.
func clearInsertedRange(_ el: AXUIElement, pid: pid_t, before: String, current: String) -> InsertedRangeClear {
    if current == before { return .nothingToClear }
    let b = Array(before)
    let c = Array(current)
    var prefix = 0
    while prefix < min(b.count, c.count), b[prefix] == c[prefix] { prefix += 1 }
    var suffix = 0
    while suffix < min(b.count, c.count) - prefix, b[b.count - 1 - suffix] == c[c.count - 1 - suffix] { suffix += 1 }
    let insertedEnd = c.count - suffix
    let afterRemoval = String(Array(c[0..<prefix]) + Array(c[insertedEnd..<c.count]))
    guard afterRemoval == before, insertedEnd > prefix else { return .notIdentifiable }
    let prefixStr = String(c[0..<prefix])
    let insertedStr = String(c[prefix..<insertedEnd])
    var range = CFRange(location: (prefixStr as NSString).length, length: (insertedStr as NSString).length)
    _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
    var rangeSet = false
    withUnsafeMutablePointer(to: &range) { ptr in
        if let axv = AXValueCreate(.cfRange, UnsafeRawPointer(ptr)) {
            rangeSet = AX.setAttr(el, kAXSelectedTextRangeAttribute, axv) == .success
        }
    }
    guard rangeSet else { return .notIdentifiable }
    if AX.setAttr(el, kAXSelectedTextAttribute, "" as CFString) == .success {
        Thread.sleep(forTimeInterval: 0.05)
        return AX.valueString(el) == before ? .cleared : .notIdentifiable
    }
    // The inserted range is selected; one Delete removes exactly it.
    do {
        _ = try pressOneKey(vk: 51, flags: [], rawKey: "delete", pid: pid, confirm: false)
    } catch {
        return .notIdentifiable
    }
    Thread.sleep(forTimeInterval: 0.05)
    return AX.valueString(el) == before ? .cleared : .notIdentifiable
}

/// Resolve an action target from element_id (snapshot id) or match {query, role?, subrole?, index?}.
/// Returns nil when neither is present. Match resolution takes a fresh snapshot
/// server-side (ids stored in the session, so follow-up id calls stay coherent).
func resolveTarget(_ a: [String: Any], session: SessionState) throws -> (String, AXUIElement, ElementMeta)? {
    if let eid = a.str("element_id") {
        let (el, m) = try session.lookup(eid)
        return (eid, el, m)
    }
    guard let m = a.dict("match") else { return nil }
    let q = m.str("query") ?? ""
    let roleFilter = m.str("role")?.lowercased()
    let subroleFilter = m.str("subrole")?.lowercased()
    guard !q.isEmpty || roleFilter != nil || subroleFilter != nil else {
        throw Err.invalidParams("match needs a non-empty query, or a role/subrole (role-only matching).")
    }
    let app: ResolvedApp
    if a["app"] != nil || a["pid"] != nil || a["bundle_id"] != nil {
        app = try resolveAppArg(a)
    } else if session.lastPid > 0, let rna = AppLifecycle.runningApp(pid: session.lastPid) {
        app = AppLifecycle.describe(rna)
    } else {
        throw Err.invalidParams("match needs app/pid/bundle_id, or a prior get_app_state in this session to target its app.")
    }
    var snapArgs: [String: Any] = ["max_elements": a.int("max_elements") ?? 120]
    if !q.isEmpty { snapArgs["query"] = q } else { snapArgs["full"] = true }
    let snap = snapshotObject(session: session, app: app, a: snapArgs, forceFresh: true)
    let elems = (snap["elements"] as? [[String: Any]]) ?? []
    func hay(_ e: [String: Any]) -> [String] {
        [e["role"] as? String ?? "", e["title"] as? String ?? "",
         e["description"] as? String ?? "", e["value"] as? String ?? ""]
    }
    var cands: [(idx: Int, tier: Int, e: [String: Any])] = []
    for (i, e) in elems.enumerated() {
        let role = e["role"] as? String ?? ""
        if let rf = roleFilter, !role.lowercased().contains(rf) { continue }
        if let sf = subroleFilter, !(e["subrole"] as? String ?? "").lowercased().contains(sf) { continue }
        if !q.isEmpty {
            guard hay(e).contains(where: { $0.localizedCaseInsensitiveContains(q) }) else { continue }
        }
        let label = (e["title"] as? String) ?? (e["description"] as? String) ?? (e["value"] as? String) ?? ""
        let exact = !q.isEmpty && label.caseInsensitiveCompare(q) == .orderedSame
        let interactive = AXWalk.interactiveRoles.contains(role)
        let tier = (exact ? 0 : 2) + (interactive ? 0 : 1)
        cands.append((i, tier, e))
    }
    guard !cands.isEmpty else {
        throw ToolFailure("ELEMENT_NOT_FOUND",
            "No element matching query '\(q)' in \(app.name) (fresh snapshot \(session.snapshotId)).",
            details: ["snapshot_id": session.snapshotId, "query": q])
    }
    cands.sort { ($0.tier, $0.idx) < ($1.tier, $1.idx) }
    let pick: [String: Any]
    if let want = m.int("index") {
        guard cands.indices.contains(want) else {
            throw ToolFailure("ELEMENT_NOT_FOUND", "match.index \(want) out of range (\(cands.count) matches).",
                              details: ["matches": cands.map { $0.e["id"] ?? "" }])
        }
        pick = cands[want].e
    } else {
        let topTier = cands[0].tier
        let top = cands.filter { $0.tier == topTier }
        if top.count > 1 {
            throw ToolFailure("MATCH_AMBIGUOUS",
                "\(top.count) equally good matches for '\(q)'; pass match.index (0 = \(top[0].e["id"] ?? "?")).",
                details: ["snapshot_id": session.snapshotId, "candidates": top.map { e -> [String: Any] in
                    ["id": e.e["id"] ?? "", "role": e.e["role"] ?? "", "subrole": e.e["subrole"] ?? NSNull(),
                     "label": (e.e["title"] as? String) ?? (e.e["description"] as? String) ?? "",
                     "value": e.e["value"] ?? NSNull(), "frame": e.e["frame"] ?? NSNull()] }])
        }
        pick = cands[0].e
    }
    guard let eid = pick["id"] as? String else { throw ToolFailure("INTERNAL", "match pick missing id") }
    let (el, meta) = try session.lookup(eid, expectedGeneration: snap["generation"] as? Int)
    return (eid, el, meta)
}

/// Re-validate an element's live role immediately before acting (the snapshot
/// store can be swapped by a concurrent fresh snapshot between lookup and act).
func revalidateRole(_ el: AXUIElement, meta: ElementMeta, eid: String) throws {
    let live = AX.str(el, kAXRoleAttribute) ?? ""
    if live.isEmpty || (!meta.role.isEmpty && live != meta.role) {
        throw ToolFailure("ELEMENT_STALE",
            "Element '\(eid)' changed or vanished since the snapshot (live role: '\(live.isEmpty ? "<gone>" : live)'). Re-snapshot with get_app_state.")
    }
}

func frameObj(_ f: CGRect?) -> [String: Any]? {
    guard let f else { return nil }
    return ["x": f.origin.x, "y": f.origin.y, "w": f.width, "h": f.height]
}

/// Select a row (or a control inside one) via AXSelected — the accessibility
/// way, works in the background where a coordinate click may not land
/// (lists/tables in Notes, Finder, Mail...). Walks up to 4 parents.
func selectRowAX(_ el: AXUIElement) -> Bool {
    var node: AXUIElement? = el
    for _ in 0..<4 {
        guard let n = node else { return false }
        if (AX.str(n, kAXRoleAttribute) ?? "") == "AXRow" {
            return AX.setAttr(n, kAXSelectedAttribute, kCFBooleanTrue) == .success
        }
        guard let parent = AX.copyAttr(n, kAXParentAttribute),
              CFGetTypeID(parent) == AXUIElementGetTypeID() else { return false }
        node = unsafeBitCast(parent, to: AXUIElement.self)
    }
    return false
}

/// Click-effect fingerprint v2 (no walk): window count+titles, focused
/// element role/value, target selected state, PLUS a content signature
/// — FNV hash of the LIVE values of the first ~40 StaticText/text
/// elements in the cached snapshot store (refs copied under snapLock,
/// in deterministic id order). Display changes (Calculator digit
/// StaticText) alter the hash and are detected without escalation;
/// truly unchanged content (Electron no-effect press) keeps the hash.
/// Session generation is excluded — it only changes on snapshots.
func clickStateFingerprint(pid: pid_t, el: AXUIElement, session: SessionState) -> String {
    let appEl = AX.appElement(pid: pid)
    let wins = AX.elements(AX.copyAttr(appEl, kAXWindowsAttribute))
    var parts = ["wc=\(wins.count)"]
    for w in wins.prefix(4) {
        parts.append("win:\(AX.str(w, kAXTitleAttribute) ?? "")")
    }
    if let f = AX.focusedElement(pid: pid) {
        let role = AX.str(f, kAXRoleAttribute) ?? ""
        let val = AX.str(f, kAXValueAttribute) ?? ""
        parts.append("focus:\(role)=\(val)")
    } else {
        parts.append("focus:<none>")
    }
    let sel = (AX.copyAttr(el, kAXSelectedAttribute) as? NSNumber)?.boolValue
    parts.append("sel:\(sel.map { $0 ? "1" : "0" } ?? "?")")
    session.snapLock.lock()
    let cached = session.elements.keys.sorted { a, b in
        (Int(a.dropFirst()) ?? 0) < (Int(b.dropFirst()) ?? 0)
    }.compactMap { id -> AXUIElement? in
        guard let e = session.elements[id], let m = session.meta[id],
              AXWalk.textRoles.contains(m.role) else { return nil }
        return e
    }
    session.snapLock.unlock()
    var hash: UInt64 = 1469598103934665603
    for e in cached.prefix(40) {
        let v = AX.valueString(e) ?? AX.str(e, kAXTitleAttribute) ?? ""
        for b in v.utf8 { hash ^= UInt64(b); hash &*= 1099511628211 }
        hash ^= 0xFF; hash &*= 1099511628211
    }
    parts.append("content=\(hash)")
    return parts.joined(separator: "|")
}

// MARK: - click / right_click

func handleClick(_ a: [String: Any], forceButton: String?) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    let buttonRaw = (forceButton ?? a.str("button") ?? "left").lowercased()
    guard ["left", "right", "middle"].contains(buttonRaw) else {
        throw Err.invalidParams("button must be left|right|middle.")
    }
    let clickCount = min(max(a.int("click_count") ?? (a.bool("double") ? 2 : 1), 1), 3)
    var obj: [String: Any] = ["clicked": true, "button": buttonRaw, "click_count": clickCount,
                              "snapshot_id": session.snapshotId, "generation": session.generation]
    var pidForState: pid_t = 0
    var bundleForState: String? = nil

    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        try denyCheck(a, pid: meta.pid, meta: meta)
        try Safety.requireConfirmIfDestructive(title: meta.title, confirm: a.bool("confirm"))
        guard let enabledVal = AX.copyAttr(el, kAXEnabledAttribute) as? NSNumber else {
            throw ToolFailure("ACTION_UNSUPPORTED", "Element '\(eid)' enabled state is unknown (AX fetch failed) — refusing to act.", details: ["element_id": eid])
        }
        if !enabledVal.boolValue {
            throw ToolFailure("ACTION_UNSUPPORTED", "Element '\(eid)' is disabled.", details: ["element_id": eid])
        }
        try revalidateRole(el, meta: meta, eid: eid)
        pidForState = meta.pid
        bundleForState = meta.bundleId
        obj["element_id"] = eid
        let liveFrame = AX.frame(el) ?? meta.frame
        if let liveFrame { obj["frame"] = frameObj(liveFrame) as Any }

        // No-effect escalation eligibility: left single click on a
        // navigation-ish element that is not toggle-like. Toggles flip
        // value/selected themselves (already verified above/below), so
        // escalating them would double-actuate.
        let clickSubrole = meta.subrole.lowercased()
        let isToggleLike = meta.role == "AXCheckBox" || meta.role == "AXRadioButton"
            || clickSubrole.contains("toggle") || clickSubrole.contains("switch")
            || clickSubrole.contains("checkbox") || clickSubrole.contains("radio")
        let escalationEligible = buttonRaw == "left" && clickCount == 1 && !isToggleLike
            && ["AXButton", "AXLink", "AXRow", "AXMenuItem", "AXCell"].contains(meta.role)
        let fingerprintBefore: String? = escalationEligible ? clickStateFingerprint(pid: meta.pid, el: el, session: session) : nil
        let generationBefore = escalationEligible ? session.generation : -1

        var via: String? = nil
        let liveActions = meta.actions.isEmpty ? AX.actionNames(el) : meta.actions
        if buttonRaw == "right", liveActions.contains("AXShowMenu") {
            if AX.perform(el, kAXShowMenuAction) == .success { via = "ax-menu" }
        } else if buttonRaw == "left", clickCount == 1, liveActions.contains("AXPress") {
            let beforeToggle = (meta.role == "AXCheckBox" || meta.role == "AXRadioButton") ? AX.valueString(el) : nil
            if AX.perform(el, kAXPressAction) == .success {
                via = "ax-press"
                if meta.role == "AXCheckBox" || meta.role == "AXRadioButton" {
                    let afterToggle = AX.valueString(el)
                    obj["toggle_before"] = beforeToggle ?? NSNull()
                    obj["toggle_after"] = afterToggle ?? NSNull()
                    let alreadyOn = ["1", "true", "True"].contains(beforeToggle ?? "")
                    if beforeToggle != nil, afterToggle == beforeToggle, !alreadyOn {
                        throw ToolFailure("TOGGLE_UNCHANGED",
                            "Pressed '\(eid)' but its toggle state did not change (\(afterToggle ?? "?")). The press may have been swallowed — re-snapshot and check before retrying.",
                            details: ["element_id": eid, "role": meta.role])
                    }
                }
            }
        }
        if via == nil, buttonRaw == "left", clickCount == 1, selectRowAX(el) {
            via = "ax-select-row"
        }
        // AXPress/semantic-press no-effect escalation (once): some apps
        // (Electron rows) report AXPress success but never navigate.
        // If the cheap fingerprint is unchanged after ~300ms, retry as a
        // real events click at the live center inside a key-window
        // session (deny target re-checked). Normal navigation (fingerprint
        // changed) is untouched.
        if via != nil, let fpBefore = fingerprintBefore {
            // (a) 0ms check: synchronous displays (Calculator-class) have
            // already changed by the time AXPress returns — zero added
            // latency in the common path.
            var changed = clickStateFingerprint(pid: meta.pid, el: el, session: session) != fpBefore
            if !changed, session.generation != generationBefore {
                // (b) a post-click snapshot already refreshed the store:
                // one confirming re-read against the fresh refs, no polls.
                changed = clickStateFingerprint(pid: meta.pid, el: el, session: session) != fpBefore
            }
            if !changed {
                // (c) still unchanged: poll 30/120/300ms cumulative.
                for delay in [0.03, 0.09, 0.18] {
                    Thread.sleep(forTimeInterval: delay)
                    if clickStateFingerprint(pid: meta.pid, el: el, session: session) != fpBefore { changed = true; break }
                }
            }
            if !changed {
                try denyCheck(a, pid: meta.pid, meta: meta)
                try revalidateRole(el, meta: meta, eid: eid)
                if let c = liveCenter(el, meta: meta) {
                    let winID2 = Background.windowID(of: el)
                    let win2 = winID2 > 0 ? winID2 : Background.windowAt(c, meta.pid)
                    Background.withKeyWindow(meta.pid) {
                        EventPoster.click(at: c, pid: meta.pid, button: buttonRaw, count: clickCount, window: win2)
                    }
                    via = "ax-press+events-escalation"
                    obj["escalated"] = true as Any
                    obj["fingerprint_changed_after"] = (clickStateFingerprint(pid: meta.pid, el: el, session: session) != fpBefore) as Any
                }
            }
        }
        if via == nil {
            guard let c = liveCenter(el, meta: meta) else {
                throw ToolFailure("ELEMENT_STALE", "Element '\(eid)' has no live frame to click. Re-snapshot with get_app_state.")
            }
            let isToggle = meta.role == "AXCheckBox" || meta.role == "AXRadioButton"
            let beforeToggle = isToggle ? AX.valueString(el) : nil
            let winID = Background.windowID(of: el)
            let win = winID > 0 ? winID : Background.windowAt(c, meta.pid)
            Background.withKeyWindow(meta.pid) {
                EventPoster.click(at: c, pid: meta.pid, button: buttonRaw, count: clickCount, window: win)
            }
            via = "events"
            if isToggle {
                Thread.sleep(forTimeInterval: 0.08)
                let afterToggle = AX.valueString(el)
                obj["toggle_before"] = beforeToggle ?? NSNull()
                obj["toggle_after"] = afterToggle ?? NSNull()
                let alreadyOn = ["1", "true", "True"].contains(beforeToggle ?? "")
                if beforeToggle != nil, afterToggle == beforeToggle, !alreadyOn {
                    throw ToolFailure("TOGGLE_UNCHANGED",
                        "Clicked '\(eid)' but its toggle state did not change (\(afterToggle ?? "?")). Re-snapshot and check before retrying.",
                        details: ["element_id": eid, "role": meta.role])
                }
            }
        }
        obj["via"] = via as Any
    } else {
        guard let x = a.double("x"), let y = a.double("y") else {
            throw Err.invalidParams("click needs element_id/match, or x and y in points.")
        }
        let pid = workingPid(a, session: session)
        try denyCheck(a, pid: pid)
        pidForState = pid
        bundleForState = bundleOfPid(pid)
        let pt = CGPoint(x: x, y: y)
        Background.withKeyWindow(pid) {
            EventPoster.click(at: pt, pid: pid, button: buttonRaw, count: clickCount, window: Background.windowAt(pt, pid))
        }
        obj["via"] = "events"
        obj["x"] = x; obj["y"] = y
    }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pidForState, bundleId: bundleForState)
    return outcome
}

// MARK: - hover

func handleHover(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    var obj: [String: Any] = ["hovered": true, "snapshot_id": session.snapshotId]
    var pidForState: pid_t = 0
    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        try denyCheck(a, pid: meta.pid, meta: meta)
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        let wid = Background.windowID(of: el)
        EventPoster.move(to: c, pid: meta.pid, window: wid > 0 ? wid : Background.windowAt(c, meta.pid))
        obj["element_id"] = eid; obj["x"] = c.x; obj["y"] = c.y
        obj["pid"] = Int(meta.pid)
        pidForState = meta.pid
    } else {
        guard let x = a.double("x"), let y = a.double("y") else {
            throw Err.invalidParams("hover needs element_id/match, or x and y.")
        }
        let pid = workingPid(a, session: session)
        try denyCheck(a, pid: pid)
        EventPoster.move(to: CGPoint(x: x, y: y), pid: pid, window: Background.windowAt(CGPoint(x: x, y: y), pid))
        obj["x"] = x; obj["y"] = y; obj["pid"] = Int(pid)
        pidForState = pid
    }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pidForState, bundleId: nil)
    return outcome
}

// MARK: - drag

func dragPoint(elementId: String?, x: Double?, y: Double?, session: SessionState) throws -> (CGPoint, ElementMeta?) {
    if let eid = elementId {
        let (el, meta) = try session.lookup(eid)
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        return (c, meta)
    }
    guard let x, let y else {
        throw Err.invalidParams("drag needs element ids/matches or coordinate pairs (x,y start; x1,y1 or to_element_id/to_match end).")
    }
    return (CGPoint(x: x, y: y), nil)
}

func handleDrag(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    let fromId = a.str("from_element_id") ?? a.str("element_id")
    let toId = a.str("to_element_id")
    var fromMeta: ElementMeta? = nil
    var from: CGPoint
    if fromId == nil, a.dict("match") != nil, let r = try resolveTarget(a, session: session) {
        guard let c = liveCenter(r.1, meta: r.2) else { throw ToolFailure("ELEMENT_STALE", "Drag-from match has no live frame.") }
        from = c; fromMeta = r.2
    } else {
        (from, fromMeta) = try dragPoint(elementId: fromId, x: a.double("x") ?? a.double("from_x"), y: a.double("y") ?? a.double("from_y"), session: session)
    }
    var to: CGPoint
    var toMeta: ElementMeta? = nil
    if toId == nil, a.dict("to_match") != nil {
        var sub = a; sub["match"] = a["to_match"]
        guard let r = try resolveTarget(sub, session: session), let c = liveCenter(r.1, meta: r.2) else {
            throw ToolFailure("ELEMENT_STALE", "Drag-to match has no live frame.")
        }
        to = c; toMeta = r.2
    } else {
        (to, toMeta) = try dragPoint(elementId: toId, x: a.double("x1") ?? a.double("to_x"), y: a.double("y1") ?? a.double("to_y"), session: session)
    }
    let pid = fromMeta?.pid ?? workingPid(a, session: session)
    try denyCheck(a, pid: pid, meta: fromMeta)
    // Destination guard: to_match/to_element_id may resolve into a different
    // (deny-listed) app than the source. Check it before any drag delivery;
    // denyCheck applies the same allow_denied_app override (audited) as source.
    if let toMeta { try denyCheck(a, pid: toMeta.pid, meta: toMeta) }
    let dragWin = Background.windowAt(from, pid) ?? Background.windowAt(to, pid)
    Background.withKeyWindow(pid) { EventPoster.drag(from: from, to: to, pid: pid, window: dragWin) }
    var obj: [String: Any] = ["dragged": true,
                              "from": ["x": from.x, "y": from.y], "to": ["x": to.x, "y": to.y],
                              "snapshot_id": session.snapshotId]
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pid, bundleId: fromMeta?.bundleId)
    return outcome
}

// MARK: - scroll

func handleScroll(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    var pt: CGPoint
    var pid: pid_t
    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        try denyCheck(a, pid: meta.pid, meta: meta)
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        pt = c; pid = meta.pid
    } else if let x = a.double("x"), let y = a.double("y") {
        pt = CGPoint(x: x, y: y)
        pid = workingPid(a, session: session)
    } else {
        pid = workingPid(a, session: session)
        let f = NSScreen.main?.frame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        pt = CGPoint(x: f.origin.x + f.width / 2, y: f.origin.y + f.height / 2)
    }
    let direction = (a.str("direction") ?? "down").lowercased()
    let lines = min(max(Int(a.double("lines") ?? a.double("amount") ?? 5), 1), 100)
    var dx = 0, dy = 0
    switch direction {
    case "down": dy = -lines
    case "up": dy = lines
    case "left": dx = -lines
    case "right": dx = lines
    default: throw Err.invalidParams("direction must be up|down|left|right.")
    }
    try denyCheck(a, pid: pid)
    EventPoster.scroll(at: pt, pid: pid, dxLines: dx, dyLines: dy, window: Background.windowAt(pt, pid))
    var outcome = ToolOutcome(object: ["scrolled": true, "direction": direction, "lines": lines,
                                "x": pt.x, "y": pt.y, "pid": Int(pid), "snapshot_id": session.snapshotId])
    appendReturnState(a, session: session, into: &outcome, pid: pid, bundleId: bundleOfPid(pid))
    return outcome
}

/// Parse a leading number from a spoken slider value ("15 minutes",
/// "1 second", "0 hours", "50%") or a plain numeric string. Commas inside
/// the digit run are thousands separators and are skipped.
func parseLeadingNumber(_ s: String) -> Double? {
    let t = s.trimmingCharacters(in: .whitespaces)
    var i = t.startIndex
    var out = ""
    if i < t.endIndex, t[i] == "-" || t[i] == "+" { out.append(t[i]); i = t.index(after: i) }
    var seenDigit = false
    var seenDot = false
    while i < t.endIndex {
        let ch = t[i]
        if ch.isNumber { out.append(ch); seenDigit = true }
        else if ch == "," && seenDigit { /* thousands separator: skip */ }
        else if ch == "." && !seenDot { out.append(ch); seenDot = true }
        else { break }
        i = t.index(after: i)
    }
    guard seenDigit, let v = Double(out) else { return nil }
    return v
}
/// Normalized unit word of a spoken slider value ("15 minutes" -> "minute",
/// "1 second" -> "second", "50%" -> ""). Tells same-valued sliders
/// (0 hours vs 0 seconds) apart during live re-resolution.
func sliderUnitText(_ s: String) -> String {
    let words = s.lowercased().split(whereSeparator: { !$0.isLetter }).map(String.init)
    guard let last = words.last else { return "" }
    return last.hasSuffix("s") ? String(last.dropLast()) : last
}
func sliderDoubleValue(_ raw: Any) -> Double? {
    if CFGetTypeID(raw as CFTypeRef) == CFBooleanGetTypeID() { return nil }
    if let n = raw as? NSNumber { return n.doubleValue }
    if let s = raw as? String { return parseLeadingNumber(s) }
    return nil
}
func sliderNumericAttr(_ el: AXUIElement, _ attr: String) -> Double? {
    guard let v = AX.copyAttr(el, attr) else { return nil }
    if CFGetTypeID(v) == CFBooleanGetTypeID() { return nil }
    if let n = v as? NSNumber { return n.doubleValue }
    if let s = v as? String { return parseLeadingNumber(s) }
    return nil
}
func sliderReadback(_ el: AXUIElement) -> Double? {
    if let v = sliderNumericAttr(el, kAXValueAttribute as String) { return v }
    if let desc = AX.str(el, "AXValueDescription") { return parseLeadingNumber(desc) }
    return nil
}
struct SliderBaselineEntry {
    var unit: String
    var value: Double
    var el: AXUIElement
    var frame: CGRect?
}
/// Enumerate every AXSlider in the pid's windows (serial BFS, depth<10)
/// with parsed values — the global-verification baseline/after snapshot.
func enumerateSliders(pid: pid_t) -> [SliderBaselineEntry] {
    let appEl = AX.appElement(pid: pid)
    var roots = AX.elements(AX.copyAttr(appEl, kAXWindowsAttribute))
    if roots.isEmpty { roots = [appEl] }
    var out: [SliderBaselineEntry] = []
    var queue: [(AXUIElement, Int)] = roots.map { ($0, 0) }
    var head = 0
    while head < queue.count {
        let (el, depth) = queue[head]; head += 1
        if (AX.str(el, kAXRoleAttribute) ?? "") == "AXSlider" {
            if let v = sliderReadback(el) {
                out.append(SliderBaselineEntry(
                    unit: sliderUnitText(AX.valueString(el) ?? ""),
                    value: v, el: el, frame: AX.frame(el)))
            }
        }
        if depth < 10 {
            for kid in AX.children(el) { queue.append((kid, depth + 1)) }
        }
    }
    return out
}
/// Best-effort rollback of a wrongly-moved slider to its baseline value
/// via AXIncrement/Decrement with per-step readback (bounded 70).
/// Returns true iff final readback equals the baseline value.
func rollbackSlider(_ el: AXUIElement, to baselineValue: Double) -> Bool {
    let actions = AX.actionNames(el)
    guard actions.contains("AXIncrement") || actions.contains("AXDecrement"),
          let first = sliderReadback(el) else { return false }
    var current = first
    var steps = 0
    let tol = 0.000001
    while steps < 70, abs(current - baselineValue) > tol {
        let increment = baselineValue > current
        guard increment ? actions.contains("AXIncrement") : actions.contains("AXDecrement"),
              AX.perform(el, increment ? "AXIncrement" : "AXDecrement") == .success else { break }
        steps += 1
        var changed = false
        for _ in 0..<5 {
            Thread.sleep(forTimeInterval: 0.03)
            if let n = sliderReadback(el) {
                if abs(n - current) > tol { changed = true }
                current = n
                break
            }
        }
        if !changed { break }
    }
    return abs(current - baselineValue) <= tol
}
func axParentOf(_ el: AXUIElement) -> AXUIElement? {
    guard let parent = AX.copyAttr(el, kAXParentAttribute),
          CFGetTypeID(parent) == AXUIElementGetTypeID() else { return nil }
    return unsafeBitCast(parent, to: AXUIElement.self)
}
/// True when the app's AX-focused element is the slider itself, a
/// descendant of it, or an ancestor of it (SwiftUI often reports a
/// container as the focused element).
func sliderIsFocused(_ el: AXUIElement, pid: pid_t) -> Bool {
    guard let focused = AX.focusedElement(pid: pid) else { return false }
    if CFEqual(focused as CFTypeRef, el as CFTypeRef) { return true }
    var node: AXUIElement? = focused
    for _ in 0..<10 {
        guard let n = node, let parent = axParentOf(n) else { break }
        if CFEqual(parent as CFTypeRef, el as CFTypeRef) { return true }
        node = parent
    }
    node = el
    for _ in 0..<10 {
        guard let n = node, let parent = axParentOf(n) else { break }
        if (AX.str(parent, kAXRoleAttribute) ?? "") == "AXApplication" { break }
        if CFEqual(parent as CFTypeRef, focused as CFTypeRef) { return true }
        node = parent
    }
    return false
}
/// STRICT focus equality for slider actuation tiers: the AX-focused
/// element must CFEqual the slider element itself. The lenient
/// ancestor/descendant check above false-passes when the wells
/// CONTAINER holds focus (candidate-10: increments then routed to the
/// app's default well). Lenient helper kept for non-slider callers.
func sliderIsStrictlyFocused(_ el: AXUIElement, pid: pid_t) -> Bool {
    guard let focused = AX.focusedElement(pid: pid) else { return false }
    return CFEqual(focused as CFTypeRef, el as CFTypeRef)
}
/// Focused element role/path for failure details, e.g.
/// "AXSlider(15 minutes) > AXGroup > AXWindow(...)".
func focusedElementPath(_ pid: pid_t) -> String {
    guard let focused = AX.focusedElement(pid: pid) else { return "<none>" }
    var parts: [String] = []
    var node: AXUIElement? = focused
    for _ in 0..<5 {
        guard let n = node else { break }
        let role = AX.str(n, kAXRoleAttribute) ?? "?"
        let label = AX.str(n, kAXTitleAttribute) ?? AX.str(n, kAXValueAttribute) ?? ""
        parts.append(label.isEmpty ? role : "\(role)(\(label))")
        node = axParentOf(n)
    }
    return parts.joined(separator: " > ")
}
/// Assumed value range for position math: sane AX min/max if present,
/// else unit heuristics from the spoken value text.
func sliderAssumedRange(_ el: AXUIElement) -> (lo: Double, hi: Double) {
    if let lo = sliderNumericAttr(el, kAXMinValueAttribute),
       let hi = sliderNumericAttr(el, kAXMaxValueAttribute), hi > lo { return (lo, hi) }
    let t = (AX.valueString(el) ?? AX.str(el, "AXValueDescription") ?? "").lowercased()
    if t.contains("second") || t.contains("minute") { return (0, 59) }
    if t.contains("hour") { return (0, 23) }
    return (0, 100)
}
func sliderPointForValue(frame: CGRect, horizontal: Bool, lo: Double, hi: Double, value: Double) -> CGPoint {
    let frac = min(1, max(0, (value - lo) / (hi - lo)))
    return horizontal
        ? CGPoint(x: frame.origin.x + frac * frame.width, y: frame.origin.y + frame.height / 2)
        : CGPoint(x: frame.origin.x + frame.width / 2, y: frame.origin.y + (1 - frac) * frame.height)
}
/// Focus the exact slider and STRICT-verify (CFEqual) before any key is
/// pressed: thumb-point click at the CURRENT value's track position
/// first (custom wells focus on clicks at the thumb), center-click
/// fallback, then AXFocused attempts — each followed by strict
/// verification. Clicks may move the value; callers recompute the
/// delta from readback afterwards, so that is accounted for.
func focusSlider(_ el: AXUIElement, meta: ElementMeta) -> Bool {
    func pollStrict() -> Bool {
        for _ in 0..<4 {
            if sliderIsStrictlyFocused(el, pid: meta.pid) { return true }
            Thread.sleep(forTimeInterval: 0.05)
        }
        return false
    }
    func clickAt(_ pt: CGPoint) {
        let wid = Background.windowID(of: el)
        let win = wid > 0 ? wid : Background.windowAt(pt, meta.pid)
        Background.withKeyWindow(meta.pid) {
            EventPoster.click(at: pt, pid: meta.pid, button: "left", count: 1, window: win)
        }
    }
    if let cur = sliderReadback(el), let frame = AX.frame(el) ?? meta.frame, frame.width > 0, frame.height > 0 {
        let (alo, ahi) = sliderAssumedRange(el)
        clickAt(sliderPointForValue(frame: frame, horizontal: frame.width >= frame.height, lo: alo, hi: ahi, value: cur))
        if pollStrict() { return true }
    }
    if let c = liveCenter(el, meta: meta) {
        clickAt(c)
        if pollStrict() { return true }
    }
    for _ in 0..<4 {
        _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
        Thread.sleep(forTimeInterval: 0.05)
        if sliderIsStrictlyFocused(el, pid: meta.pid) { return true }
    }
    return false
}
/// Deliver one arrow press as a window-stamped key event inside a
/// key-window session (the path that reaches wells pid-posted-only keys
/// miss), carrying the Cocoa function-key character for the arrow.
/// Falls back to the plain CG key event inside the same session only
/// when stamping posted nothing.
@discardableResult
func pressSliderArrowKeyWindow(vk: UInt16, chars: String, pid: pid_t) -> Bool {
    Background.withKeyWindow(pid) { () -> Bool in
        if EventPoster.pressKeyStamped(vk: vk, flags: [], pid: pid, chars: chars) { return true }
        EventPoster.pressKey(vk: vk, flags: [], pid: pid)
        return true
    }
}
/// Mechanism A delivery: plain CG keycode keyDown/keyUp posted directly
/// to the pid (no NSEvent stamping / function-key characters) — the raw
/// keycode shape stamped arrows apparently miss on SwiftUI wells.
/// Only ever called after verified focus on the slider.
/// Plain CG keycode keyDown/keyUp posted directly to pid (no NSEvent
/// stamping). Returns false only when the events cannot be constructed.
@discardableResult
func postPlainKeyEvent(vk: UInt16, flags: CGEventFlags, pid: pid_t) -> Bool {
    guard pid > 0,
          let d = CGEvent(keyboardEventSource: nil, virtualKey: vk, keyDown: true),
          let u = CGEvent(keyboardEventSource: nil, virtualKey: vk, keyDown: false) else { return false }
    d.flags = flags
    u.flags = flags
    d.postToPid(pid)
    Thread.sleep(forTimeInterval: 0.003)
    u.postToPid(pid)
    return true
}
@discardableResult
func postPlainArrowKey(vk: UInt16, pid: pid_t) -> Bool {
    postPlainKeyEvent(vk: vk, flags: [], pid: pid)
}
/// HID-source events for the slider ACTIVATION tier ONLY (round 15):
/// CGEventSource with hidSystemState, monotonically stamped
/// mach_absolute_time timestamps, and click-state/pressure/delta
/// fields — the fidelity profile of a real HID drag. Default-source,
/// zero-timestamp pid-stamped sequences are ignored by SwiftUI wells
/// (candidate-12: all tiers ran, wells unmoved). Global click/drag
/// behavior is deliberately unchanged.
/// Stamped key event with a PRE-RESOLVED window (chunk-hoisted lookup):
/// same construction as EventPoster.pressKeyStamped but the window is
/// resolved once per chunk by the caller instead of per character.
/// Every event carries its intended vk AND character string.
func postStampedKeyWithWindow(vk: UInt16, flags: CGEventFlags, pid: pid_t, chars: String, window: UInt32) -> Bool {
    guard window > 0 else { return false }
    var posted = false
    for type in [NSEvent.EventType.keyDown, .keyUp] {
        var mods: NSEvent.ModifierFlags = []
        if flags.contains(.maskCommand) { mods.insert(.command) }
        if flags.contains(.maskShift) { mods.insert(.shift) }
        if flags.contains(.maskAlternate) { mods.insert(.option) }
        if flags.contains(.maskControl) { mods.insert(.control) }
        if let ns = NSEvent.keyEvent(with: type, location: .zero, modifierFlags: mods,
                                     timestamp: ProcessInfo.processInfo.systemUptime,
                                     windowNumber: Int(window), context: nil,
                                     characters: chars, charactersIgnoringModifiers: chars,
                                     isARepeat: false, keyCode: vk),
           let cg = ns.cgEvent {
            cg.flags = flags
            cg.timestamp = mach_absolute_time()
            if pid > 0 { cg.postToPid(pid) } else { cg.post(tap: .cghidEventTap) }
            posted = true
        }
    }
    return posted
}
func postHIDEvent(_ ev: CGEvent, pid: pid_t, window: UInt32?) {
    ev.timestamp = mach_absolute_time()
    if let window, window > 0 {
        ev.setIntegerValueField(.mouseEventWindowUnderMousePointer, value: Int64(window))
        ev.setIntegerValueField(.mouseEventWindowUnderMousePointerThatCanHandleThisEvent, value: Int64(window))
    }
    ev.postToPid(pid)
}
@discardableResult
func postHIDArrowKey(vk: UInt16, pid: pid_t) -> Bool {
    guard let source = CGEventSource(stateID: .hidSystemState),
          let d = CGEvent(keyboardEventSource: source, virtualKey: vk, keyDown: true),
          let u = CGEvent(keyboardEventSource: source, virtualKey: vk, keyDown: false) else {
        return postPlainKeyEvent(vk: vk, flags: [], pid: pid)
    }
    postHIDEvent(d, pid: pid, window: nil)
    Thread.sleep(forTimeInterval: 0.003)
    postHIDEvent(u, pid: pid, window: nil)
    return true
}
func hidSliderDrag(from: CGPoint, to: CGPoint, pid: pid_t, window: UInt32?) {
    guard let source = CGEventSource(stateID: .hidSystemState) else {
        EventPoster.drag(from: from, to: to, pid: pid, window: window)
        return
    }
    func mouseEv(_ type: CGEventType, at pt: CGPoint) -> CGEvent? {
        CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: pt, mouseButton: .left)
    }
    if let m = mouseEv(.mouseMoved, at: from) {
        postHIDEvent(m, pid: pid, window: window)
        Thread.sleep(forTimeInterval: 0.012)
    }
    if let d = mouseEv(.leftMouseDown, at: from) {
        d.setIntegerValueField(.mouseEventClickState, value: 1)
        d.setDoubleValueField(.mouseEventPressure, value: 1.0)
        postHIDEvent(d, pid: pid, window: window)
        Thread.sleep(forTimeInterval: 0.012)
    }
    let steps = 12
    var prev = from
    for i in 1...steps {
        let t = CGFloat(i) / CGFloat(steps)
        let pt = CGPoint(x: from.x + (to.x - from.x) * t, y: from.y + (to.y - from.y) * t)
        if let m = mouseEv(.leftMouseDragged, at: pt) {
            m.setIntegerValueField(.mouseEventDeltaX, value: Int64((pt.x - prev.x).rounded()))
            m.setIntegerValueField(.mouseEventDeltaY, value: Int64((pt.y - prev.y).rounded()))
            m.setDoubleValueField(.mouseEventPressure, value: 1.0)
            postHIDEvent(m, pid: pid, window: window)
        }
        prev = pt
        Thread.sleep(forTimeInterval: 0.025)
    }
    if let u = mouseEv(.leftMouseUp, at: to) {
        u.setIntegerValueField(.mouseEventClickState, value: 1)
        u.setDoubleValueField(.mouseEventPressure, value: 0)
        postHIDEvent(u, pid: pid, window: window)
    }
}
/// Global-verification wrapper (round 16): snapshot ALL sliders in the
/// window before mechanisms run; afterwards re-read all of them.
/// Success iff target == requested AND every other slider is unchanged.
/// If a sibling moved (e.g. increments routed to the focused well),
/// roll it back best-effort via inverse increments (verified), then
/// fail honest EVENT_NOT_DELIVERED with moved_wrong details — never
/// claim success with corrupted siblings. Core failures get the same
/// global check/rollback before rethrowing.
func setSliderValue(_ el: AXUIElement, eid: String, meta: ElementMeta, target: Double, strictBackground: Bool = false) throws -> (via: String, steps: Int, finalValue: Double, fronted: Bool, restored: Bool) {
    let tolerance = 0.000001
    let baseline = enumerateSliders(pid: meta.pid)
    let targetUnit = sliderUnitText(AX.valueString(el) ?? "")
    let targetFrame = AX.frame(el) ?? meta.frame
    var targetBaselineIdx: Int? = nil
    for (i, b) in baseline.enumerated() where CFEqual(b.el as CFTypeRef, el as CFTypeRef) {
        targetBaselineIdx = i
        break
    }
    if targetBaselineIdx == nil, let tv = sliderReadback(el) {
        for (i, b) in baseline.enumerated() where b.unit == targetUnit && abs(b.value - tv) <= tolerance {
            if let bf = b.frame, let tf = targetFrame {
                guard abs(bf.origin.x - tf.origin.x) <= 4, abs(bf.origin.y - tf.origin.y) <= 4 else { continue }
            }
            targetBaselineIdx = i
            break
        }
    }
    func movedWrongSliders() -> [(entry: SliderBaselineEntry, afterValue: Double)] {
        guard !baseline.isEmpty else { return [] }
        let after = enumerateSliders(pid: meta.pid)
        var moved: [(SliderBaselineEntry, Double)] = []
        for (i, b) in baseline.enumerated() where i != targetBaselineIdx {
            let match = after.first { a in
                a.unit == b.unit && a.frame != nil && b.frame != nil
                    && abs(a.frame!.origin.x - b.frame!.origin.x) <= 4
                    && abs(a.frame!.origin.y - b.frame!.origin.y) <= 4
            } ?? after.first { $0.unit == b.unit } ?? after.first {
                guard let af = $0.frame, let bf = b.frame else { return false }
                return abs(af.origin.x - bf.origin.x) <= 4 && abs(af.origin.y - bf.origin.y) <= 4
            }
            if let match, abs(match.value - b.value) > tolerance {
                moved.append((b, match.value))
            }
        }
        return moved
    }
    func rolledBackDetails(_ moved: [(entry: SliderBaselineEntry, afterValue: Double)]) -> [[String: Any]] {
        moved.map { m in
            let ok = rollbackSlider(m.entry.el, to: m.entry.value)
            return ["unit": m.entry.unit, "from": m.entry.value, "to": m.afterValue, "rolled_back": ok] as [String: Any]
        }
    }
    do {
        let result = try setSliderValueCore(el, eid: eid, meta: meta, target: target, strictBackground: strictBackground)
        let moved = movedWrongSliders()
        guard !moved.isEmpty else { return result }
        let details = rolledBackDetails(moved)
        throw ToolFailure("EVENT_NOT_DELIVERED",
            "Slider reached requested value \(target) but wrong slider(s) also moved (\(details)); rolled back best-effort — refusing to claim success with corrupted siblings.",
            details: ["element_id": eid, "role": meta.role, "requested_value": target,
                      "final_value": result.finalValue, "fronted": result.fronted, "restored": result.restored,
                      "moved_wrong": details])
    } catch let f as ToolFailure {
        let moved = movedWrongSliders()
        guard !moved.isEmpty else { throw f }
        let details = rolledBackDetails(moved)
        var merged = f.details ?? [:]
        merged["moved_wrong"] = details
        throw ToolFailure(f.code,
            f.message + " (also moved wrong slider(s): \(details); rolled back best-effort before failing).",
            details: merged)
    }
}
/// AXSlider set, mechanisms in order: numeric AXValue set + ~400ms
/// readback poll (skipped on degenerate ranges); AXIncrement/AXDecrement
/// actions; center-click focus (verified) + key-window stamped arrows;
/// plain posted keycodes (verified focus only); track-drag nudges;
/// hold-focus plain keys (one held key-window scope); slow position
/// drag; transient-activation fallback (last resort: arrow keys, then
/// slow drag + position clicks while frontmost; fronted/restored
/// reported, skipped under strict_background). Delta recomputed from
/// readback every step, shared 70-step
/// budget, per-mechanism steps in failure details.
/// Throws EVENT_NOT_DELIVERED if not exactly reached.
func setSliderValueCore(_ el: AXUIElement, eid: String, meta: ElementMeta, target: Double, strictBackground: Bool = false) throws -> (via: String, steps: Int, finalValue: Double, fronted: Bool, restored: Bool) {
    let tolerance = 0.000001
    var steps = 0
    let maxSteps = 70
    func matches(_ v: Double?) -> Bool { v.map { abs($0 - target) <= tolerance } ?? false }
    var degenerateRange = false
    var mechanismSteps: [String: Int] = [:]
    var activationFronted = false
    var activationRestored = true
    func failureDetails(final: Double?, steps: Int) -> [String: Any] {
        var d: [String: Any] = ["element_id": eid, "role": meta.role, "requested_value": target, "steps_used": steps, "degenerate_range": degenerateRange, "mechanism_steps": mechanismSteps, "fronted": activationFronted, "restored": activationRestored, "focused_observed": focusedElementPath(meta.pid)]
        if let final { d["final_value"] = final } else { d["final_value"] = NSNull() }
        return d
    }
    let lo = sliderNumericAttr(el, kAXMinValueAttribute)
    let hi = sliderNumericAttr(el, kAXMaxValueAttribute)
    if let lo, let hi, hi > lo, target < lo || target > hi {
        throw ToolFailure("ACTION_UNSUPPORTED", "Slider value \(target) is outside its range [\(lo), \(hi)]; refusing to set (no clamping).", details: failureDetails(final: sliderReadback(el), steps: 0))
    }
    // Clock-class sliders report a degenerate range (min == max == 0)
    // while the real value is a spoken string ("15 minutes"): the range
    // is meaningless there — do not reject, skip the numeric AX set, and
    // go straight to the focused arrow-key path below.
    if let lo, let hi, hi <= lo { degenerateRange = true }
    if let cur = sliderReadback(el), matches(cur) { return ("ax", 0, cur, false, true) }
    if !degenerateRange {
        mechanismSteps["ax-set"] = 0
        _ = AX.setAttr(el, kAXValueAttribute, NSNumber(value: target) as CFTypeRef)
        for _ in 0..<8 {
            Thread.sleep(forTimeInterval: 0.05)
            if let cur = sliderReadback(el), matches(cur) { return ("ax", 0, cur, false, true) }
        }
    }
    // Mechanism 1: AX-native increment/decrement actions, when offered.
    // Cleanest path for sliders (incl. custom wells that ignore key
    // events): perform the action, read back, recompute delta each step.
    // Falls through to click-focus + arrows if the actions are absent,
    // error, or stall (2 no-movement steps); budget is shared (maxSteps).
    let sliderActions = AX.actionNames(el)
    let hasIncAction = sliderActions.contains("AXIncrement")
    let hasDecAction = sliderActions.contains("AXDecrement")
    if hasIncAction || hasDecAction {
        let incStartStep = steps
        var noAXProgress = 0
        // Ungated increments (round 17): every focus gate (strict in
        // cand13, lenient in cand14 after focus drifted to a sibling)
        // blocked minutes increments that were exact ungated in cand8.
        // Safety is the wrapper's global verification+rollback: if
        // increments land on a sibling well it is rolled back and the
        // call fails honest — never success with corrupted siblings.
        while steps < maxSteps {
            guard let cur = sliderReadback(el) else { break }
            if matches(cur) { return ("ax-increment-decrement", steps, cur, false, true) }
            let increment = target > cur
            guard increment ? hasIncAction : hasDecAction else { break }
            guard AX.perform(el, increment ? "AXIncrement" : "AXDecrement") == .success else { break }
            steps += 1
            var changed = false
            var newVal = cur
            for _ in 0..<5 {
                Thread.sleep(forTimeInterval: 0.03)
                if let n = sliderReadback(el) {
                    newVal = n
                    if abs(n - cur) > tolerance { changed = true; break }
                }
            }
            if matches(newVal) { return ("ax-increment-decrement", steps, newVal, false, true) }
            if changed {
                noAXProgress = 0
            } else {
                noAXProgress += 1
                if noAXProgress >= 2 { break }
            }
        }
        if let cur = sliderReadback(el), matches(cur) { return ("ax-increment-decrement", steps, cur, false, true) }
        mechanismSteps["ax-increment-decrement"] = steps - incStartStep
    }
    // Focus gate for PRESS tiers ONLY (increments above are ungated
    // under wrapper verification): keys are focus-routed by design, so
    // stamped/plain/hold/activation presses require strict CFEqual
    // focus. SwiftUI wells may never take strict AXFocus (container
    // keeps it — candidate-11
    // focused_observed=AXGroup>AXWindow>AXApplication with steps_used=0).
    // Failure SKIPS press tiers (stamped/plain/hold; increments already
    // skip) and CONTINUES to the focus-independent drag tiers below —
    // never fatal before drags are attempted. The only throw is the
    // final one after ALL applicable tiers are exhausted.
    let pressFocusOk = sliderIsStrictlyFocused(el, pid: meta.pid) || focusSlider(el, meta: meta)
    let frame = AX.frame(el) ?? meta.frame
    let horizontalPrimary = (frame?.width ?? 1) >= (frame?.height ?? 0)
    // axes[0] = Right/Left, axes[1] = Up/Down. Primary axis from geometry;
    // if it shows no movement after 2 presses, try the other axis.
    let axes: [(incVk: UInt16, decVk: UInt16, incChars: String, decChars: String)] = [
        (124, 123, "\u{F703}", "\u{F702}"),
        (126, 125, "\u{F700}", "\u{F701}"),
    ]
    var axisIndex = horizontalPrimary ? 0 : 1
    var switchedAxis = false
    var noAxisProgress = 0
    let stampedStartStep = steps
    var stampedRefocused = false
    if pressFocusOk {
    while steps < maxSteps {
        guard let cur = sliderReadback(el) else { break }
        if matches(cur) { return ("slider-arrow-keys", steps, cur, false, true) }
        if !sliderIsStrictlyFocused(el, pid: meta.pid) {
            if stampedRefocused { break }
            stampedRefocused = true
            _ = focusSlider(el, meta: meta)
            if !sliderIsStrictlyFocused(el, pid: meta.pid) { break }
        }
        let mapping = axes[axisIndex]
        let increment = target > cur
        guard pressSliderArrowKeyWindow(vk: increment ? mapping.incVk : mapping.decVk, chars: increment ? mapping.incChars : mapping.decChars, pid: meta.pid) else { break }
        steps += 1
        // Recompute the delta from parsed readback after EACH press.
        var changed = false
        var newVal = cur
        for _ in 0..<5 {
            Thread.sleep(forTimeInterval: 0.03)
            if let n = sliderReadback(el) {
                newVal = n
                if abs(n - cur) > tolerance { changed = true; break }
            }
        }
        if matches(newVal) { return ("slider-arrow-keys", steps, newVal, false, true) }
        if changed {
            noAxisProgress = 0
        } else {
            noAxisProgress += 1
            if noAxisProgress >= 2 {
                if !switchedAxis {
                    axisIndex = 1 - axisIndex
                    switchedAxis = true
                    noAxisProgress = 0
                    _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
                    Thread.sleep(forTimeInterval: 0.05)
                } else {
                    break
                }
            }
        }
    }
    }
    mechanismSteps["stamped-arrows"] = steps - stampedStartStep
    // Mechanism A: plain posted arrow keycodes (Up/Down/Right/Left CG
    // keyDown/keyUp straight to pid). Never fires blind: re-verify focus
    // first (refocus once if lost); skipped entirely when unverifiable.
    // Dual-axis switch retained; readback/delta recomputed every press.
    if !sliderIsStrictlyFocused(el, pid: meta.pid) { _ = focusSlider(el, meta: meta) }
    if sliderIsStrictlyFocused(el, pid: meta.pid) {
        let plainStartStep = steps
        var plainRefocused = false
        axisIndex = horizontalPrimary ? 0 : 1
        switchedAxis = false
        noAxisProgress = 0
        while steps < maxSteps {
            guard let cur = sliderReadback(el) else { break }
            if matches(cur) { return ("slider-plain-keycodes", steps, cur, false, true) }
            if !sliderIsStrictlyFocused(el, pid: meta.pid) {
                if plainRefocused { break }
                plainRefocused = true
                _ = focusSlider(el, meta: meta)
                if !sliderIsStrictlyFocused(el, pid: meta.pid) { break }
            }
            let mapping = axes[axisIndex]
            let increment = target > cur
            guard postPlainArrowKey(vk: increment ? mapping.incVk : mapping.decVk, pid: meta.pid) else { break }
            steps += 1
            var changed = false
            var newVal = cur
            for _ in 0..<5 {
                Thread.sleep(forTimeInterval: 0.03)
                if let n = sliderReadback(el) {
                    newVal = n
                    if abs(n - cur) > tolerance { changed = true; break }
                }
            }
            if matches(newVal) { return ("slider-plain-keycodes", steps, newVal, false, true) }
            if changed {
                noAxisProgress = 0
            } else {
                noAxisProgress += 1
                if noAxisProgress >= 2 {
                    if !switchedAxis {
                        axisIndex = 1 - axisIndex
                        switchedAxis = true
                        noAxisProgress = 0
                    } else {
                        break
                    }
                }
            }
        }
        if let cur = sliderReadback(el), matches(cur) { return ("slider-plain-keycodes", steps, cur, false, true) }
        mechanismSteps["plain-keycodes"] = steps - plainStartStep
    } else {
        mechanismSteps["plain-keycodes"] = 0
    }
    // Mechanism B: track-drag nudges from the slider frame center via
    // the existing drag machinery (EventPoster.drag inside a key-window
    // session). SwiftUI wells respond to drag gestures even when
    // discrete clicks/keys do not land. Needs a live frame only (no
    // focus gate); readback/delta recomputed after every micro-drag,
    // 2-stall bail. Vertical: drag up increases, drag down decreases.
    if let frame, frame.width > 0, frame.height > 0 {
        let microDragStartStep = steps
        let center = centerPoint(of: frame)
        let wid = Background.windowID(of: el)
        let win = wid > 0 ? wid : Background.windowAt(center, meta.pid)
        let stepPxX = max(2, frame.width / 60)
        let stepPxY = max(2, frame.height / 60)
        var noDragProgress = 0
        while steps < maxSteps {
            guard let cur = sliderReadback(el) else { break }
            if matches(cur) { return ("slider-track-drag", steps, cur, false, true) }
            let increment = target > cur
            let toPt: CGPoint = horizontalPrimary
                ? CGPoint(x: center.x + (increment ? stepPxX : -stepPxX), y: center.y)
                : CGPoint(x: center.x, y: center.y + (increment ? -stepPxY : stepPxY))
            Background.withKeyWindow(meta.pid) {
                EventPoster.drag(from: center, to: toPt, pid: meta.pid, window: win)
            }
            steps += 1
            var changed = false
            var newVal = cur
            for _ in 0..<5 {
                Thread.sleep(forTimeInterval: 0.03)
                if let n = sliderReadback(el) {
                    newVal = n
                    if abs(n - cur) > tolerance { changed = true; break }
                }
            }
            if matches(newVal) { return ("slider-track-drag", steps, newVal, false, true) }
            if changed {
                noDragProgress = 0
            } else {
                noDragProgress += 1
                if noDragProgress >= 2 { break }
            }
        }
        if let cur = sliderReadback(el), matches(cur) { return ("slider-track-drag", steps, cur, false, true) }
        mechanismSteps["drag-micro"] = steps - microDragStartStep
    }
    // Mechanism C: hold-focus press. One withKeyWindow scope held for
    // the whole sequence: center-click focus verified, then plain
    // keycodes IMMEDIATELY (no re-stamp gap between presses — the loops
    // above re-enter/exit withKeyWindow per press, handing key focus
    // back in between). Readback between presses; dual-axis retained.
    let holdStartStep = steps
    var holdReachedValue: Double? = nil
    Background.withKeyWindow(meta.pid) {
        var clickFocused = false
        if let frame, frame.width > 0, frame.height > 0, let cur0 = sliderReadback(el) {
            let (alo, ahi) = sliderAssumedRange(el)
            let pt = sliderPointForValue(frame: frame, horizontal: horizontalPrimary, lo: alo, hi: ahi, value: cur0)
            let widC = Background.windowID(of: el)
            let winC = widC > 0 ? widC : Background.windowAt(pt, meta.pid)
            EventPoster.click(at: pt, pid: meta.pid, button: "left", count: 1, window: winC)
            for _ in 0..<4 {
                if sliderIsStrictlyFocused(el, pid: meta.pid) { clickFocused = true; break }
                Thread.sleep(forTimeInterval: 0.05)
            }
        }
        if clickFocused {
            var holdAxis = horizontalPrimary ? 0 : 1
            var holdSwitched = false
            var holdNoProgress = 0
            var holdRefocused = false
            while steps < maxSteps {
                guard let cur = sliderReadback(el) else { break }
                if matches(cur) { holdReachedValue = cur; break }
                if !sliderIsStrictlyFocused(el, pid: meta.pid) {
                    if holdRefocused { break }
                    holdRefocused = true
                    if let f2 = AX.frame(el) ?? meta.frame, let curNow = sliderReadback(el) {
                        let (alo2, ahi2) = sliderAssumedRange(el)
                        let pt2 = sliderPointForValue(frame: f2, horizontal: horizontalPrimary, lo: alo2, hi: ahi2, value: curNow)
                        let widR = Background.windowID(of: el)
                        EventPoster.click(at: pt2, pid: meta.pid, button: "left", count: 1, window: widR > 0 ? widR : Background.windowAt(pt2, meta.pid))
                        Thread.sleep(forTimeInterval: 0.05)
                    }
                    if !sliderIsStrictlyFocused(el, pid: meta.pid) { break }
                }
                let mapping = axes[holdAxis]
                let increment = target > cur
                guard postPlainArrowKey(vk: increment ? mapping.incVk : mapping.decVk, pid: meta.pid) else { break }
                steps += 1
                var changed = false
                var newVal = cur
                for _ in 0..<5 {
                    Thread.sleep(forTimeInterval: 0.03)
                    if let n = sliderReadback(el) {
                        newVal = n
                        if abs(n - cur) > tolerance { changed = true; break }
                    }
                }
                if matches(newVal) { holdReachedValue = newVal; break }
                if changed {
                    holdNoProgress = 0
                } else {
                    holdNoProgress += 1
                    if holdNoProgress >= 2 {
                        if !holdSwitched {
                            holdAxis = 1 - holdAxis
                            holdSwitched = true
                            holdNoProgress = 0
                        } else {
                            break
                        }
                    }
                }
            }
        }
    }
    mechanismSteps["hold-focus-plain-keys"] = steps - holdStartStep
    if let v = holdReachedValue { return ("slider-hold-focus-plain-keys", steps, v, false, true) }
    if let cur = sliderReadback(el), matches(cur) { return ("slider-hold-focus-plain-keys", steps, cur, false, true) }
    // Mechanism D: slow position drag. Mouse-down at the track position
    // for the CURRENT value, interpolated move to the target position,
    // mouse-up (EventPoster.drag: 10 interpolated steps x 16ms + 12ms
    // per post ~= 316ms total, meeting the >=10-step / >=250ms bar),
    // readback, repeat from the new current position when off by a
    // small delta. Assumed range: sane AX min/max, else unit heuristics
    // from the spoken value text. Needs a live frame only.
    if let frame, frame.width > 0, frame.height > 0 {
        let slowDragStartStep = steps
        let assumedLo: Double
        let assumedHi: Double
        if let lo, let hi, hi > lo {
            assumedLo = lo
            assumedHi = hi
        } else {
            let valueText = (AX.valueString(el) ?? AX.str(el, "AXValueDescription") ?? "").lowercased()
            if valueText.contains("second") || valueText.contains("minute") {
                assumedLo = 0; assumedHi = 59
            } else if valueText.contains("hour") {
                assumedLo = 0; assumedHi = 23
            } else {
                assumedLo = 0; assumedHi = 100 // "%" and default
            }
        }
        let assumedSpan = assumedHi - assumedLo
        func pointForValue(_ v: Double) -> CGPoint {
            let frac = min(1, max(0, (v - assumedLo) / assumedSpan))
            return horizontalPrimary
                ? CGPoint(x: frame.origin.x + frac * frame.width, y: frame.origin.y + frame.height / 2)
                : CGPoint(x: frame.origin.x + frame.width / 2, y: frame.origin.y + (1 - frac) * frame.height)
        }
        let widD = Background.windowID(of: el)
        let winD = widD > 0 ? widD : Background.windowAt(pointForValue(target), meta.pid)
        var noSlowProgress = 0
        while steps < maxSteps {
            guard let cur = sliderReadback(el) else { break }
            if matches(cur) { return ("slider-slow-drag", steps, cur, false, true) }
            Background.withKeyWindow(meta.pid) {
                EventPoster.drag(from: pointForValue(cur), to: pointForValue(target), pid: meta.pid, window: winD)
            }
            steps += 1
            var changed = false
            var newVal = cur
            for _ in 0..<5 {
                Thread.sleep(forTimeInterval: 0.03)
                if let n = sliderReadback(el) {
                    newVal = n
                    if abs(n - cur) > tolerance { changed = true; break }
                }
            }
            if matches(newVal) { return ("slider-slow-drag", steps, newVal, false, true) }
            if changed {
                noSlowProgress = 0
            } else {
                noSlowProgress += 1
                if noSlowProgress >= 2 { break }
            }
        }
        mechanismSteps["drag-slow-position"] = steps - slowDragStartStep
        if let cur = sliderReadback(el), matches(cur) { return ("slider-slow-drag", steps, cur, false, true) }
    }
    // Final mechanism: transient activation tier (LAST RESORT, only after
    // every background mechanism above has failed). NOTE: set_value on
    // sliders may transiently front the target app here — frontmost is
    // saved, activation verified (AXFrontmost poll <=1s), presses happen
    // in that scope, and the previous frontmost is restored (verified)
    // BEFORE returning. fronted/restored are always reported honestly.
    // Skipped entirely when strict_background was passed, or when no
    // previous frontmost pid can be recorded to restore to.
    if !strictBackground, steps < maxSteps {
        let actStartStep = steps
        let prevFrontPid = Background.frontmostPid()
        if prevFrontPid != 0 {
            activationFronted = prevFrontPid != meta.pid
            func restorePreviousFrontmost() {
                guard activationFronted else { activationRestored = true; return }
                _ = AppLifecycle.activate(pid: prevFrontPid, waitMs: 250)
                let restoreDeadline = Date().addingTimeInterval(1.0)
                while Date() < restoreDeadline {
                    if Background.isFront(prevFrontPid) { break }
                    Thread.sleep(forTimeInterval: 0.05)
                }
                activationRestored = Background.isFront(prevFrontPid)
            }
            var frontVerified = prevFrontPid == meta.pid
            if activationFronted {
                _ = AppLifecycle.activate(pid: meta.pid, waitMs: 250)
                let frontDeadline = Date().addingTimeInterval(1.0)
                while Date() < frontDeadline {
                    if Background.isFront(meta.pid) { frontVerified = true; break }
                    Thread.sleep(forTimeInterval: 0.05)
                }
            }
            if frontVerified {
                var clickFocused = false
                if let frame, frame.width > 0, frame.height > 0, let cur0 = sliderReadback(el) {
                    let (alo, ahi) = sliderAssumedRange(el)
                    let pt = sliderPointForValue(frame: frame, horizontal: horizontalPrimary, lo: alo, hi: ahi, value: cur0)
                    let widF = Background.windowID(of: el)
                    let winF = widF > 0 ? widF : Background.windowAt(pt, meta.pid)
                    EventPoster.click(at: pt, pid: meta.pid, button: "left", count: 1, window: winF)
                    for _ in 0..<4 {
                        if sliderIsStrictlyFocused(el, pid: meta.pid) { clickFocused = true; break }
                        Thread.sleep(forTimeInterval: 0.05)
                    }
                }
                var reachedValue: Double? = nil
                var activateDragReached = false
                if clickFocused {
                    var actAxis = horizontalPrimary ? 0 : 1
                    var actSwitched = false
                    var actNoProgress = 0
                    var actRefocused = false
                    while steps < maxSteps {
                        guard let cur = sliderReadback(el) else { break }
                        if matches(cur) { reachedValue = cur; break }
                        if !sliderIsStrictlyFocused(el, pid: meta.pid) {
                            if actRefocused { break }
                            actRefocused = true
                            _ = focusSlider(el, meta: meta)
                            if !sliderIsStrictlyFocused(el, pid: meta.pid) { break }
                        }
                        let mapping = axes[actAxis]
                        let increment = target > cur
                        guard postHIDArrowKey(vk: increment ? mapping.incVk : mapping.decVk, pid: meta.pid) else { break }
                        steps += 1
                        var changed = false
                        var newVal = cur
                        for _ in 0..<5 {
                            Thread.sleep(forTimeInterval: 0.03)
                            if let n = sliderReadback(el) {
                                newVal = n
                                if abs(n - cur) > tolerance { changed = true; break }
                            }
                        }
                        if matches(newVal) { reachedValue = newVal; break }
                        if changed {
                            actNoProgress = 0
                        } else {
                            actNoProgress += 1
                            if actNoProgress >= 2 {
                                if !actSwitched {
                                    actAxis = 1 - actAxis
                                    actSwitched = true
                                    actNoProgress = 0
                                } else {
                                    break
                                }
                            }
                        }
                    }
                }
                // Arrow keys (every delivery) do not move Clock wells even
                // focused+frontmost; wells respond to pointer drags.
                // Slow position drag UNDER activation first (same assumed
                // range/heuristic as mechanism D), then position clicks.
                if reachedValue == nil, let frame, frame.width > 0, frame.height > 0 {
                    let actLo: Double
                    let actHi: Double
                    if let lo, let hi, hi > lo {
                        actLo = lo
                        actHi = hi
                    } else {
                        let valueText = (AX.valueString(el) ?? AX.str(el, "AXValueDescription") ?? "").lowercased()
                        if valueText.contains("second") || valueText.contains("minute") {
                            actLo = 0; actHi = 59
                        } else if valueText.contains("hour") {
                            actLo = 0; actHi = 23
                        } else {
                            actLo = 0; actHi = 100
                        }
                    }
                    let actSpan = actHi - actLo
                    func actPointForValue(_ v: Double) -> CGPoint {
                        let frac = min(1, max(0, (v - actLo) / actSpan))
                        return horizontalPrimary
                            ? CGPoint(x: frame.origin.x + frac * frame.width, y: frame.origin.y + frame.height / 2)
                            : CGPoint(x: frame.origin.x + frame.width / 2, y: frame.origin.y + (1 - frac) * frame.height)
                    }
                    let widA = Background.windowID(of: el)
                    let winA = widA > 0 ? widA : Background.windowAt(actPointForValue(target), meta.pid)
                    let actDragStartStep = steps
                    var noActDragProgress = 0
                    while steps < maxSteps {
                        guard let cur = sliderReadback(el) else { break }
                        if matches(cur) { reachedValue = cur; activateDragReached = true; break }
                        hidSliderDrag(from: actPointForValue(cur), to: actPointForValue(target), pid: meta.pid, window: winA)
                        steps += 1
                        var changed = false
                        var newVal = cur
                        for _ in 0..<5 {
                            Thread.sleep(forTimeInterval: 0.03)
                            if let n = sliderReadback(el) {
                                newVal = n
                                if abs(n - cur) > tolerance { changed = true; break }
                            }
                        }
                        if matches(newVal) { reachedValue = newVal; activateDragReached = true; break }
                        if changed {
                            noActDragProgress = 0
                        } else {
                            noActDragProgress += 1
                            if noActDragProgress >= 2 { break }
                        }
                    }
                    mechanismSteps["activate-drag"] = steps - actDragStartStep
                    if reachedValue == nil {
                        let actClickStartStep = steps
                        var clickPt = actPointForValue(target)
                        var clickAttempts = 0
                        var noClickProgress = 0
                        while steps < maxSteps, clickAttempts < 10 {
                            guard let cur = sliderReadback(el) else { break }
                            if matches(cur) { reachedValue = cur; break }
                            EventPoster.click(at: clickPt, pid: meta.pid, button: "left", count: 1, window: winA)
                            steps += 1
                            clickAttempts += 1
                            var changed = false
                            var newVal = cur
                            for _ in 0..<5 {
                                Thread.sleep(forTimeInterval: 0.03)
                                if let n = sliderReadback(el) {
                                    newVal = n
                                    if abs(n - cur) > tolerance { changed = true; break }
                                }
                            }
                            if matches(newVal) { reachedValue = newVal; break }
                            if changed {
                                noClickProgress = 0
                                let fracRemaining = (target - newVal) / actSpan
                                if horizontalPrimary {
                                    clickPt.x += fracRemaining * frame.width
                                } else {
                                    clickPt.y -= fracRemaining * frame.height
                                }
                            } else {
                                noClickProgress += 1
                                if noClickProgress >= 2 { break }
                            }
                        }
                        mechanismSteps["activate-position-click"] = steps - actClickStartStep
                    }
                }
                restorePreviousFrontmost()
                mechanismSteps["activate-fallback"] = steps - actStartStep
                if let reachedValue {
                    return (activateDragReached ? "slider-activate-drag-hid" : "slider-activate-fallback", steps, reachedValue, activationFronted, activationRestored)
                }
                if let cur = sliderReadback(el), matches(cur) {
                    return ("slider-activate-fallback", steps, cur, activationFronted, activationRestored)
                }
            } else {
                restorePreviousFrontmost()
                mechanismSteps["activate-fallback"] = steps - actStartStep
            }
        } else {
            mechanismSteps["activate-fallback"] = 0
        }
    }
    let final = sliderReadback(el)
    if let final, matches(final) { return ("slider-arrow-keys", steps, final, false, true) }
    let finalText = final.map { String($0) } ?? "<unreadable>"
    throw ToolFailure("EVENT_NOT_DELIVERED", "Slider did not reach requested value \(target) after \(steps) step(s) across AX set/increment/arrow/plain-key/hold-focus/drag/activate mechanisms (final readback: \(finalText)).", details: failureDetails(final: final, steps: steps))
}

// MARK: - set_value

func handleSetValue(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    guard a["value"] != nil else { throw Err.invalidParams("set_value needs a value (string|number|boolean).") }
    if let s = a["value"] as? String, s.count > 200_000 { throw Err.invalidParams("set_value value capped at 200000 chars.") }
    guard let (eid, el, meta) = try resolveTarget(a, session: session) else {
        throw Err.invalidParams("set_value needs element_id or match.")
    }
    if meta.isSecure && !Safety.secureInputAllowed {
        throw ToolFailure("SAFETY_SECURE_FIELD", "Refusing to set a secure (password) field. (COREUSE_ALLOW_SECURE_FIELD_INPUT=1 overrides for throwaway credentials.)")
    }
    try denyCheck(a, pid: meta.pid, meta: meta)
    try Safety.requireConfirmIfDestructive(title: meta.title, confirm: a.bool("confirm"))
    try revalidateRole(el, meta: meta, eid: eid)

    let raw = a["value"]!
    if meta.role == "AXSlider" {
        guard let target = sliderDoubleValue(raw) else {
            throw Err.invalidParams("set_value for AXSlider needs a numeric value (number or numeric string).")
        }
        // Live re-resolve (belt-and-braces): snapshot ids are per-walk seq
        // and the store is replaced by later snapshots (async warm /
        // return_state / force_fresh), so a caller-held element_id can
        // flip to a sibling slider between the caller's snapshot and
        // actuation (candidate-8: seconds requests incremented minutes).
        // Re-resolve by role + parsed current value + unit from a fresh
        // snapshot taken NOW; on a unique match actuate the live element.
        var liveEl = el
        var liveMeta = meta
        if let preValue = sliderReadback(el), let rna = AppLifecycle.runningApp(pid: meta.pid) {
            let preUnit = sliderUnitText(AX.valueString(el) ?? "")
            let queryUnit = a.dict("match")?.str("query").map { sliderUnitText($0) } ?? ""
            let intendedUnit = queryUnit.isEmpty ? preUnit : queryUnit
            let liveSnap = snapshotObject(session: session, app: AppLifecycle.describe(rna),
                                          a: ["full": true, "max_elements": 800, "window_index": 0], forceFresh: true)
            let liveElems = (liveSnap["elements"] as? [[String: Any]]) ?? []
            var cands = liveElems.filter { e in
                guard (e["role"] as? String) == "AXSlider",
                      let v = sliderDoubleValue(e["value"] ?? "") else { return false }
                guard sliderUnitText((e["value"] as? String) ?? "") == intendedUnit else { return false }
                return intendedUnit == preUnit ? abs(v - preValue) <= 0.000001 : true
            }
            if !queryUnit.isEmpty, queryUnit != preUnit, cands.isEmpty {
                throw ToolFailure("EVENT_NOT_DELIVERED", "match query names unit '\(queryUnit)' but the resolved slider unit is '\(preUnit)' and no '\(queryUnit)' slider exists in a fresh snapshot; refusing to actuate the wrong well.", details: ["element_id": eid, "role": meta.role, "query_unit": queryUnit, "resolved_unit": preUnit, "requested_value": target])
            }
            if cands.count > 1, let mf = meta.frame {
                cands = cands.filter { e in
                    guard let f = e["frame"] as? [String: Any],
                          let fx = f["x"] as? NSNumber, let fy = f["y"] as? NSNumber,
                          let fw = f["w"] as? NSNumber, let fh = f["h"] as? NSNumber else { return false }
                    return abs(fx.doubleValue - mf.origin.x) <= 2 && abs(fy.doubleValue - mf.origin.y) <= 2
                        && abs(fw.doubleValue - mf.width) <= 2 && abs(fh.doubleValue - mf.height) <= 2
                }
            }
            if cands.count == 1, let lid = cands[0]["id"] as? String {
                do {
                    let (lel, lmeta) = try session.lookup(lid, expectedGeneration: liveSnap["generation"] as? Int)
                    liveEl = lel
                    liveMeta = lmeta
                } catch {
                    // Keep the originally resolved element; mechanism
                    // readbacks fail honestly if it is the wrong node.
                }
            }
        }
        let slider = try setSliderValue(liveEl, eid: eid, meta: liveMeta, target: target, strictBackground: a.bool("strict_background"))
        var obj: [String: Any] = ["set": true, "via": slider.via, "verified": true, "pid": Int(meta.pid), "element_id": eid,
                                  "value": target, "final_value": slider.finalValue, "steps": slider.steps,
                                  "fronted": slider.fronted, "restored": slider.restored,
                                  "value_chars": -1, "snapshot_id": session.snapshotId, "generation": session.generation]
        if a.bool("submit") {
            let liveActions = liveMeta.actions.isEmpty ? AX.actionNames(liveEl) : liveMeta.actions
            if slider.via == "ax", liveActions.contains("AXConfirm") {
                _ = AX.perform(liveEl, kAXConfirmAction)
            } else {
                _ = try pressOneKey(vk: 36, flags: [], rawKey: "return", pid: meta.pid, confirm: a.bool("confirm"))
            }
            obj["submitted"] = true as Any
        }
        var outcome = ToolOutcome(object: obj)
        appendReturnState(a, session: session, into: &outcome, pid: meta.pid, bundleId: meta.bundleId)
        return outcome
    }
    var via = "ax"
    var verified = false
    do {
        var err: AXError = .actionUnsupported
        if let b = raw as? Bool, meta.role == "AXCheckBox" {
            err = AX.setAttr(el, kAXValueAttribute, NSNumber(value: b) as CFTypeRef)
        } else if let n = raw as? NSNumber {
            err = AX.setAttr(el, kAXValueAttribute, n as CFTypeRef)
        } else if let s = raw as? String {
            err = AX.setAttr(el, kAXValueAttribute, s as CFString)
            if err == .success {
                Thread.sleep(forTimeInterval: 0.03)
                verified = (AX.valueString(el) == s)
            }
        } else {
            throw Err.invalidParams("value must be a string, number, or boolean.")
        }
        if err != .success {
            // Fallback for text-like fields: focus + select-all + unicode type.
            guard let s = raw as? String else {
                throw ToolFailure("ACTION_UNSUPPORTED",
                    "AX value-set failed (\(err.rawValue)) for role \(meta.role) and the value is not text to fall back to typing.",
                    details: ["element_id": eid, "role": meta.role])
            }
            _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
            var fallbackDone = false
            if !a.bool("activate") {
                // AX select-all + replace selection, verified by readback.
                let curLen = ((AX.valueString(el) ?? "") as NSString).length
                var range = CFRange(location: 0, length: curLen)
                var rangeSet = false
                withUnsafeMutablePointer(to: &range) { ptr in
                    if let axv = AXValueCreate(.cfRange, UnsafeRawPointer(ptr)) {
                        rangeSet = AX.setAttr(el, kAXSelectedTextRangeAttribute, axv) == .success
                    }
                }
                if rangeSet, AX.setAttr(el, kAXSelectedTextAttribute, s as CFString) == .success {
                    Thread.sleep(forTimeInterval: 0.03)
                    if AX.valueString(el) == s { via = "ax-select-insert"; fallbackDone = true; verified = true }
                }
                if !fallbackDone {
                    Background.withKeyWindow(meta.pid) {
                        _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
                        EventPoster.pressKey(vk: 0, flags: [.maskCommand], pid: meta.pid) // Cmd+A (stamped)
                        EventPoster.typeKeysStamped(s, pid: meta.pid)
                    }
                    Thread.sleep(forTimeInterval: 0.03)
                    if AX.valueString(el) == s { via = "key-window-type"; fallbackDone = true; verified = true }
                }
            }
            if !fallbackDone {
                if a.bool("activate") {
                    _ = AppLifecycle.activate(pid: meta.pid, waitMs: 150)
                    EventPoster.pressKey(vk: 0, flags: [.maskCommand], pid: meta.pid)
                    EventPoster.typeUnicode(s, pid: meta.pid)
                    Thread.sleep(forTimeInterval: 0.08)
                    guard AX.valueString(el) == s else {
                        throw ToolFailure("ACTION_UNSUPPORTED", "Activate-mode typing did not set the field (readback mismatch).", details: ["element_id": eid, "role": meta.role])
                    }
                    verified = true
                    via = "focused-type"
                } else {
                    throw ToolFailure("ACTION_UNSUPPORTED",
                        "AX value-set and background typing both failed to set the field (verified by readback). Retry with activate=true if this app truly needs the front.",
                        details: ["element_id": eid, "role": meta.role])
                }
            }
        }
    }

    var valueChars = -1
    if let s = raw as? String { valueChars = s.count }
    var obj: [String: Any] = ["set": true, "via": via, "verified": verified, "pid": Int(meta.pid), "element_id": eid,
                              "value_chars": valueChars, "snapshot_id": session.snapshotId,
                              "generation": session.generation]
    if a.bool("submit") {
        let liveActions = meta.actions.isEmpty ? AX.actionNames(el) : meta.actions
        if via == "ax", liveActions.contains("AXConfirm") {
            _ = AX.perform(el, kAXConfirmAction)
        } else {
            _ = try pressOneKey(vk: 36, flags: [], rawKey: "return", pid: meta.pid, confirm: a.bool("confirm"))
        }
        obj["submitted"] = true as Any
    }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: meta.pid, bundleId: meta.bundleId)
    return outcome
}

// MARK: - select_text

func handleSelectText(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    guard let (eid, el, meta) = try resolveTarget(a, session: session) else {
        throw Err.invalidParams("select_text needs element_id or match.")
    }
    try denyCheck(a, pid: meta.pid, meta: meta)
    _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
    var obj: [String: Any] = ["selected": true, "element_id": eid, "snapshot_id": session.snapshotId]
    if let start = a.int("start") {
        let valueLen = ((AX.valueString(el) ?? "") as NSString).length // UTF-16 units for CFRange
        let len = a.int("length") ?? max(0, valueLen - start)
        var range = CFRange(location: start, length: len)
        var done = false
        withUnsafeMutablePointer(to: &range) { p in
            if let axv = AXValueCreate(.cfRange, UnsafeRawPointer(p)) {
                done = AX.setAttr(el, kAXSelectedTextRangeAttribute, axv) == .success
            }
        }
        if done {
            obj["via"] = "ax-range"; obj["start"] = start; obj["length"] = len
            var outcome = ToolOutcome(object: obj)
            appendReturnState(a, session: session, into: &outcome, pid: meta.pid, bundleId: meta.bundleId)
            return outcome
        }
        obj["note"] = "AX range selection unsupported for this element; fell back to select-all."
    }
    Background.withKeyWindow(meta.pid) {
        EventPoster.pressKey(vk: 0, flags: [.maskCommand], pid: meta.pid) // Cmd+A (stamped)
    }
    obj["via"] = "cmd+a"
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: meta.pid, bundleId: meta.bundleId)
    return outcome
}

// MARK: - close_window

func handleCloseWindow(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    let app = try resolveAppArg(a)
    let appEl = AX.appElement(pid: app.pid)
    let windows = AX.elements(AX.copyAttr(appEl, kAXWindowsAttribute))
    guard !windows.isEmpty else {
        throw ToolFailure("WINDOW_NOT_FOUND", "\(app.name) has no AX windows to close.")
    }
    try denyCheck(a, pid: app.pid)
    var idx = a.int("window_index") ?? windows.firstIndex(where: { AX.boolAttr($0, kAXMainAttribute, default: false) }) ?? 0
    guard idx >= 0 && idx < windows.count else {
        throw ToolFailure("WINDOW_NOT_FOUND",
            "window_index \(idx) out of range for \(app.name) (\(windows.count) window(s)).",
            details: ["window_index": idx, "window_count": windows.count])
    }
    let win = windows[idx]
    let title = AX.str(win, kAXTitleAttribute) ?? ""
    let targetFrame = AX.frame(win)
    func sig(_ w: AXUIElement) -> String {
        let t = AX.str(w, kAXTitleAttribute) ?? ""
        if let f = AX.frame(w) { return "\(t)|\(Int(f.origin.x)),\(Int(f.origin.y))" }
        return t
    }
    let beforeSigs = Set(windows.map(sig))
    enum CloseOutcome { case gone, dialog, stillPending }
    func closeOutcome() -> CloseOutcome {
        // Poll every ~50ms up to ~1.5s with early exit: a single 200ms
        // check misclassified slow closes as stillPending and escalated
        // through every tier (Stickies-class false negatives).
        let deadline = Date().addingTimeInterval(1.5)
        while Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
            let now = AX.elements(AX.copyAttr(appEl, kAXWindowsAttribute))
            if now.count < windows.count { return .gone }
            var targetStillThere = false
            for w in now {
                let t = AX.str(w, kAXTitleAttribute) ?? ""
                if t == title, let f = AX.frame(w), let tf = targetFrame,
                   abs(f.origin.x - tf.origin.x) < 2, abs(f.origin.y - tf.origin.y) < 2 { targetStillThere = true }
            }
            if !targetStillThere { return .gone }
            // A new window appeared (Save dialog/sheet): close was initiated and
            // is now pending the app's own dialog — report it, don't escalate.
            if now.contains(where: { !beforeSigs.contains(sig($0)) }) { return .dialog }
        }
        return .stillPending
    }
    // Collect close-button candidates in the window subtree (BFS depth 10):
    // subrole AXCloseButton, then description "close", then traffic-light geometry.
    struct Item { let el: AXUIElement; let depth: Int }
    var queue: [Item] = AX.children(win).map { Item(el: $0, depth: 1) }
    var head = 0
    var subroleBtns: [AXUIElement] = []
    var descBtns: [AXUIElement] = []
    var cornerBtns: [(Double, AXUIElement)] = []
    while head < queue.count {
        let item = queue[head]; head += 1
        if (AX.str(item.el, kAXRoleAttribute) ?? "") == "AXButton" {
            let sub = AX.str(item.el, kAXSubroleAttribute) ?? ""
            if sub == "AXCloseButton" { subroleBtns.append(item.el) }
            else {
                let d = (AX.str(item.el, kAXDescriptionAttribute) ?? "").lowercased()
                if d == "close" || d.contains("close") { descBtns.append(item.el) }
                else if let wf = targetFrame, let f = AX.frame(item.el),
                        f.minX >= wf.minX, f.minX < wf.minX + 28,
                        f.minY >= wf.minY, f.minY < wf.minY + 28,
                        f.width <= 32, f.height <= 32, f.width > 0 {
                    cornerBtns.append((f.minX + f.minY, item.el))
                }
            }
        }
        if item.depth < 10 {
            for kid in AX.children(item.el) { queue.append(Item(el: kid, depth: item.depth + 1)) }
        }
    }
    cornerBtns.sort { $0.0 < $1.0 }
    let attempts: [(AXUIElement, String)] =
        subroleBtns.map { ($0, "ax-close-button") } +
        descBtns.map { ($0, "ax-close-desc-button") } +
        cornerBtns.prefix(4).map { ($0.1, "ax-close-corner-button") }

    var via: String? = nil
    // Tier 1+2 (background): AXClose / menu Close Window / button presses /
    // window-stamped mouse click, all inside a focus-without-raise session.
    var dialogPending = false
    Background.withKeyWindow(app.pid) {
        if AX.actionNames(win).contains("AXClose") {
            if AX.perform(win, "AXClose") == .success {
                switch closeOutcome() {
                case .gone: via = "ax-close"
                case .dialog: via = "ax-close"; dialogPending = true
                case .stillPending: break
                }
            }
        }
        if via == nil {
            if let barVal = AX.copyAttr(appEl, kAXMenuBarAttribute),
               CFGetTypeID(barVal) == AXUIElementGetTypeID() {
                let bar = unsafeBitCast(barVal, to: AXUIElement.self)
                var menuItem: AXUIElement? = nil
                func scanMenu(_ node: AXUIElement, _ depth: Int) {
                    if menuItem != nil || depth > 4 { return }
                    for item in menuChildren(node) {
                        let t = (AX.str(item, kAXTitleAttribute) ?? "")
                        if t == "Close Window" || t == "Close" || t.lowercased().hasPrefix("close ") { menuItem = item; return }
                        scanMenu(item, depth + 1)
                    }
                }
                scanMenu(bar, 0)
                if let item = menuItem, AX.perform(item, kAXPressAction) == .success {
                    switch closeOutcome() {
                    case .gone: via = "menu-close-window"
                    case .dialog: via = "menu-close-window"; dialogPending = true
                    case .stillPending: break
                    }
                }
            }
        }
        for (btn, kind) in attempts where via == nil {
            if AX.perform(btn, kAXPressAction) == .success {
                switch closeOutcome() {
                case .gone: via = kind
                case .dialog: via = kind; dialogPending = true
                case .stillPending: continue
                }
                break
            }
        }
        if via == nil, let (btn, _) = attempts.first {
            if let f = AX.frame(btn) {
                let c = CGPoint(x: f.origin.x + f.width / 2, y: f.origin.y + f.height / 2)
                let wid = Background.windowID(of: win)
                EventPoster.click(at: c, pid: app.pid, button: "left", count: 1, window: wid > 0 ? wid : nil)
                switch closeOutcome() {
                case .gone: via = "mouse-close-button"
                case .dialog: via = "mouse-close-button"; dialogPending = true
                case .stillPending: break
                }
            }
        }
    }
    // Tier 3 (opt-in only): some apps only honor close while active.
    // Transiently activate, press, then restore the previous frontmost app
    // BEFORE returning (frontmost unchanged at return; reported in via).
    // Pure-background by default: requires activate:true.
    // Prev-frontmost comes from Background.frontmostPid() (AXFrontmost, live
    // in this runloop-less process) — NSWorkspace.frontmostApplication goes
    // stale here (Background.swift:24-28): stale==target (or nil) silently
    // skipped tier 3. Computed only when tier 3 is flag-eligible.
    if via == nil, a.bool("activate"), !a.bool("strict_background") {
        let prevPid = Background.frontmostPid()
        if prevPid != 0, prevPid != app.pid {
            _ = AppLifecycle.activate(pid: app.pid, waitMs: 200)
            var tier3: String? = nil
            if AX.actionNames(win).contains("AXClose") {
                if AX.perform(win, "AXClose") == .success {
                    switch closeOutcome() {
                    case .gone: tier3 = "activate-restore-ax-close"
                    case .dialog: tier3 = "activate-restore-ax-close"; dialogPending = true
                    case .stillPending: break
                    }
                }
            }
            if tier3 == nil, let (btn, _) = attempts.first {
                if AX.perform(btn, kAXPressAction) == .success {
                    switch closeOutcome() {
                    case .gone: tier3 = "activate-restore-button"
                    case .dialog: tier3 = "activate-restore-button"; dialogPending = true
                    case .stillPending: break
                    }
                }
            }
            _ = AppLifecycle.runningApp(pid: prevPid)?.activate()
            _ = AppLifecycle.activate(pid: prevPid, waitMs: 120)
            via = tier3
        }
    }
    guard let how = via else {
        throw ToolFailure("ACTION_UNSUPPORTED",
            "Window \(idx) of \(app.name) did not close: AXClose/close-button presses were ignored even in a key-window session. Nothing was closed.",
            details: ["window_index": idx, "title": title])
    }
    var obj: [String: Any] = ["closed": !dialogPending, "via": how, "window_index": idx,
                              "title": title, "pid": Int(app.pid), "snapshot_id": session.snapshotId]
    if dialogPending { obj["dialog_pending"] = true }
    if how.hasPrefix("activate-restore") { obj["activated_transiently"] = true }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: app.pid, bundleId: app.bundleId)
    return outcome
}

// MARK: - type_text

/// Deliver text inside a key-window session via a CHECKED per-char ladder
/// (round-6 unicode batches regressed: stamps mostly failed and the
/// plain-unicode fallback was dropped by background Terminal):
///   1. stamped-vk WITH the actual character populated (no target-side
///      layout translation needed) — result checked, never discarded
///   2. plain-posted vk directly to pid (postPlainKeyEvent)
///   3. stamped-vk retry (transient window-id lookup failures)
///   4. stamped unicode (vk 0 + chars)
///   5. plain-posted unicode (pid)
/// Chars with no vk mapping go straight to the unicode tiers (4/5 plus
/// a stamped retry). Returns dropped_chars: characters for which EVERY
/// tier failed to post (posted-but-wrong readback is the garbled bucket,
/// computed by the caller from delta).
/// Chunk tier (round 23, PRIMARY): text sends in <=20-char chunks;
/// window resolved ONCE per chunk, then per-char stamped-vk events
/// with the actual character populated (checked result per char;
/// failures fall to the tier ladder below). Verified cumulative per
/// chunk (contains-new-occurrence AND delta==cumulative length) with
/// cheap single-element reads. No vk-0 chunk transaction: Terminal
/// translated vk0 to a stray 'a' (cand21).
/// Caller keeps end-to-end
/// verification unchanged and fails honestly on mismatch.
func typeTextKeyWindowLadder(_ text: String, pid: pid_t, target: AXUIElement?, before: String?) -> Int {
    var dropped = 0
    func postPlainUnicode(_ chStr: String) -> Bool {
        let units = Array(chStr.utf16)
        guard pid > 0,
              let d = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true),
              let u = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: false) else { return false }
        d.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
        u.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
        d.postToPid(pid)
        u.postToPid(pid)
        return true
    }
    func deliverChar(_ ch: Character) {
        let chStr = String(ch)
        let attempts: [() -> Bool]
        if let (vk, shift) = KeyCodes.forCharacter(ch) {
            let flags: CGEventFlags = shift ? [.maskShift] : []
            attempts = [
                { EventPoster.pressKeyStamped(vk: vk, flags: flags, pid: pid, chars: chStr) },
                { postPlainKeyEvent(vk: vk, flags: flags, pid: pid) },
                { EventPoster.pressKeyStamped(vk: vk, flags: flags, pid: pid, chars: chStr) },
                { EventPoster.pressKeyStamped(vk: 0, flags: [], pid: pid, chars: chStr) },
                { postPlainUnicode(chStr) },
            ]
        } else {
            attempts = [
                { EventPoster.pressKeyStamped(vk: 0, flags: [], pid: pid, chars: chStr) },
                { postPlainUnicode(chStr) },
                { EventPoster.pressKeyStamped(vk: 0, flags: [], pid: pid, chars: chStr) },
            ]
        }
        for attempt in attempts where attempt() { return }
        dropped += 1
    }
    let beforeStripped = before.map { strippedForVerification($0) }
    var cumulative = ""
    func chunkLanded(_ cumulativeText: String) -> Bool {
        guard let target else { return true }
        let want = strippedForVerification(cumulativeText)
        if want.isEmpty { return true }
        for delay in [0.0, 0.03, 0.07] {
            if delay > 0 { Thread.sleep(forTimeInterval: delay) }
            guard let cur = AX.valueString(target) else { continue }
            if typingLanded(beforeRaw: before, beforeStripped: beforeStripped, want: want, current: cur) { return true }
            if let before, cur.count - before.count == cumulativeText.count,
               strippedForVerification(cur).contains(want) { return true }
        }
        return false
    }
    func flushChunk(_ chars: [Character]) {
        guard !chars.isEmpty else { return }
        cumulative += String(chars)
        let window = Background.focusedWindowID(pid)
        var primaryClean = true
        for ch in chars {
            let chStr = String(ch)
            var mapped: (vk: UInt16, shift: Bool)? = KeyCodes.forCharacter(ch)
            if mapped == nil && ch == " " { mapped = (49, false) }
            var delivered = false
            if let (vk, shift) = mapped {
                let flags: CGEventFlags = shift ? [.maskShift] : []
                delivered = window > 0 && postStampedKeyWithWindow(vk: vk, flags: flags, pid: pid, chars: chStr, window: window)
            }
            if !delivered {
                // Inline fallback AT THIS POSITION (round 24): deferring
                // failures to after the chunk loop transposed unmapped
                // chars (space) past their neighbours — cand22 landed
                // "echoCOREUSE_FM_TEST 123" for "echo COREUSE_FM_TEST123".
                primaryClean = false
                deliverChar(ch)
                Thread.sleep(forTimeInterval: 0.002)
            }
        }
        if primaryClean && !chunkLanded(cumulative) {
            // Posted but delta/landing mismatch: resend via the per-char
            // ladder ONLY if this chunk demonstrably never arrived
            // (delta below prior cumulative) — resending a partially
            // landed chunk would duplicate text on append-only fields.
            if let target, let before,
               let curCount = AX.valueString(target).map({ $0.count }),
               curCount - before.count < cumulative.count - chars.count {
                for ch in chars {
                    deliverChar(ch)
                    Thread.sleep(forTimeInterval: 0.002)
                }
            }
        }
    }
    let segments = text.split(separator: "\n", omittingEmptySubsequences: false)
    for (idx, seg) in segments.enumerated() {
        if idx > 0 {
            if !EventPoster.pressKeyStamped(vk: 36, flags: [], pid: pid, chars: "\r") {
                EventPoster.pressKey(vk: 36, flags: [], pid: pid)
            }
        }
        var chunkChars: [Character] = []
        for ch in seg {
            chunkChars.append(ch)
            if chunkChars.count >= 20 {
                flushChunk(chunkChars)
                chunkChars = []
            }
        }
        flushChunk(chunkChars)
    }
    return dropped
}

func handleTypeText(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    guard let text = a.str("text") else { throw Err.invalidParams("type_text needs text.") }
    guard text.count <= 200_000 else { throw Err.invalidParams("type_text text capped at 200000 chars.") }

    if a.bool("replace") {
        guard a.str("element_id") != nil || a.dict("match") != nil else {
            throw Err.invalidParams("type_text replace=true needs element_id or match (it replaces that field's whole value via set_value).")
        }
        var sub = a
        sub["value"] = text
        return try handleSetValue(sub)
    }

    var pid: pid_t
    var meta: ElementMeta? = nil
    var targetedElement: AXUIElement? = nil
    var resolvedEid: String? = nil
    if let (eid, el, m) = try resolveTarget(a, session: session) {
        resolvedEid = eid
        targetedElement = el
        if m.isSecure && !Safety.secureInputAllowed { throw ToolFailure("SAFETY_SECURE_FIELD", "Refusing to type into a secure (password) field. (COREUSE_ALLOW_SECURE_FIELD_INPUT=1 overrides for throwaway credentials.)") }
        try denyCheck(a, pid: m.pid, meta: m)
        _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
        meta = m
        pid = m.pid
    } else if a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil {
        let app = try resolveAppArg(a)
        try denyCheck(a, pid: app.pid)
        pid = app.pid
        if let fel = AX.focusedElement(pid: pid), isSecureElement(fel), !Safety.secureInputAllowed {
            throw ToolFailure("SAFETY_SECURE_FIELD", "The focused element in '\(app.name)' looks like a secure field. Refusing to type; pass element_id for a normal field.")
        }
    } else {
        pid = workingPid(a, session: session)
        guard pid > 0 else {
            throw Err.invalidParams("type_text needs element_id, match, app/pid/bundle_id, or a prior get_app_state in this session (no live working app).")
        }
        try denyCheck(a, pid: pid)
    }

    // Background-first typing: AX insertion at the caret (verified), else real
    // stamped keystrokes inside a focus-without-raise window-key session.
    // The frontmost app never changes unless activate:true was passed.
    var via = "events"
    let insertTarget: AXUIElement? = targetedElement ?? AX.focusedElement(pid: pid).flatMap {
        AXWalk.textRoles.contains(AX.str($0, kAXRoleAttribute) ?? "") ? $0 : nil
    }
    if let insertTarget, isSecureElement(insertTarget), !Safety.secureInputAllowed {
        throw ToolFailure("SAFETY_SECURE_FIELD", "Refusing to type into a secure (password) field. (COREUSE_ALLOW_SECURE_FIELD_INPUT=1 overrides for throwaway credentials.)")
    }
    var verified = false
    if a.bool("activate") {
        _ = AppLifecycle.activate(pid: pid, waitMs: 150)
        if let insertTarget, tryAXInsert(insertTarget, text) {
            via = "ax-insert"; verified = true
        } else {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
            via = "events+activate"
            if let insertTarget {
                verified = pollValueLanded(insertTarget, text: text, before: nil)
            }
        }
    } else if let insertTarget, tryAXInsert(insertTarget, text) {
        via = "ax-insert"; verified = true
    } else {
        let beforeVal = insertTarget.flatMap { AX.valueString($0) }
        var typingDroppedChars = 0
        Background.withKeyWindow(pid) {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            // Stamp+focus settle before the first character: withKeyWindow's
            // SkyLight records get only 5ms (Background.swift:143) before
            // this closure runs, and the AX focus set needs IPC time too —
            // under load the first event can beat both and drop. Poll the
            // focused-element verification immediately (check-first,
            // then poll, cap 150ms) instead of a fixed 50ms floor.
            let settleDeadline = Date().addingTimeInterval(0.15)
            while Date() < settleDeadline {
                if let insertTarget {
                    if sliderIsFocused(insertTarget, pid: pid) { break }
                } else if Background.focusedWindowID(pid) > 0 { break }
                Thread.sleep(forTimeInterval: 0.05)
            }
            typingDroppedChars = typeTextKeyWindowLadder(text, pid: pid, target: insertTarget, before: beforeVal)
        }
        via = "key-window"
        if let insertTarget {
            let first = pollValueMatchesExpected(insertTarget, expected: text, before: beforeVal)
            // Delta-equality gate (round 23): contains alone would pass a
            // stray-prefixed landing ("aecho..." contains "echo...").
            // For single-line text with readable before/after, the landed
            // delta must equal expected exactly; newline/submit flows and
            // unreadable values keep the contains+changed rule.
            let deltaOk: Bool = {
                guard let before = beforeVal, let actual = first.actual, !text.contains("\n") else { return true }
                if actual.count - before.count == text.count { return true }
                let want = strippedForVerification(text)
                let afterT = strippingTrailingWhitespace(strippedForVerification(actual))
                let beforeT = strippingTrailingWhitespace(strippedForVerification(before))
                return afterT.hasSuffix(want)
                    && (!beforeT.hasSuffix(want) || strippedOccurrences(afterT, needle: want) > strippedOccurrences(beforeT, needle: want))
            }()
            if first.matched && deltaOk {
                verified = true
            } else {
                // Wrong/missing chars (e.g. "hi" -> "gi") must not pass on
                // any-change grounds: retry ONLY when clearInsertedRange
                // provably reconstructs the before-value (pure insertion,
                // clear verified by readback). Append-only fields
                // (Terminal/shell scrollback) never reconstruct that way:
                // do NOT retype into them — fail honestly with excerpts.
                guard let before = beforeVal, let actual = first.actual else {
                    throw ToolFailure("EVENT_NOT_DELIVERED", "Key-window typing could not be verified against the expected text (no readable before/after value to identify any wrong insertion safely); refusing to claim success.", details: ["expected_chars": text.count, "before_excerpt": beforeVal.map { verificationExcerpt($0) } ?? "<unreadable>", "after_excerpt": first.actual.map { verificationExcerpt($0) } ?? "<unreadable>", "before_suffix": beforeVal.map { verificationSuffix($0) } ?? "<unreadable>", "after_suffix": first.actual.map { verificationSuffix($0) } ?? "<unreadable>", "dropped_chars": typingDroppedChars, "garbled_chars": -1])
                }
                let clearResult = clearInsertedRange(insertTarget, pid: pid, before: before, current: actual)
                guard clearResult == .cleared || clearResult == .nothingToClear else {
                    throw ToolFailure("EVENT_NOT_DELIVERED", "Key-window typing did not verify against the expected text and the inserted range does not provably reconstruct the before-value (append-only field or non-pure insertion); not retyping into this field and refusing to claim success.", details: ["expected_chars": text.count, "delta_chars": actual.count - before.count, "before_chars": before.count, "after_chars": actual.count, "before_excerpt": verificationExcerpt(before), "after_excerpt": verificationExcerpt(actual), "before_suffix": verificationSuffix(before), "after_suffix": verificationSuffix(actual), "dropped_chars": typingDroppedChars, "garbled_chars": max(0, text.count - typingDroppedChars - max(0, actual.count - before.count)), "first_mismatch_index": firstMismatchIndex(expected: text, before: before, actual: actual)])
                }
                _ = tryAXInsert(insertTarget, text)
                let retry = pollValueMatchesExpected(insertTarget, expected: text, before: before)
                guard retry.matched else {
                    let retryDelta = (retry.actual.map { $0.count } ?? before.count) - before.count
                    throw ToolFailure("EVENT_NOT_DELIVERED", "Typing did not land the expected text: key-window attempt mismatched, the inserted range was cleared, and the AX-insert retry also mismatched after 800ms. Refusing to claim success.", details: ["expected_chars": text.count, "delta_chars": retryDelta, "before_chars": before.count, "after_chars": retry.actual.map { $0.count } ?? -1, "before_excerpt": verificationExcerpt(before), "after_excerpt": retry.actual.map { verificationExcerpt($0) } ?? "<unreadable>", "before_suffix": verificationSuffix(before), "after_suffix": retry.actual.map { verificationSuffix($0) } ?? "<unreadable>", "dropped_chars": typingDroppedChars, "garbled_chars": max(0, text.count - max(0, retryDelta)), "first_mismatch_index": firstMismatchIndex(expected: text, before: before, actual: retry.actual ?? "")])
                }
                verified = true
                via = "ax-insert-retry"
            }
        }
    }
    if a.bool("submit") {
        _ = try pressOneKey(vk: 36, flags: [], rawKey: "return", pid: pid, confirm: a.bool("confirm"))
    }
    var obj: [String: Any] = ["typed": true, "chars": text.count, "via": via, "verified": verified,
                              "pid": Int(pid), "snapshot_id": session.snapshotId]
    if let eid = resolvedEid ?? a.str("element_id") { obj["element_id"] = eid }
    if a.bool("submit") { obj["submitted"] = true as Any }
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pid, bundleId: meta?.bundleId ?? bundleOfPid(pid))
    return outcome
}

// MARK: - Background key routing (menu items first, then window-stamped keys)

func menuChildren(_ el: AXUIElement) -> [AXUIElement] {
    let kids = AX.children(el)
    if kids.count == 1, (AX.str(kids[0], kAXRoleAttribute) ?? "") == "AXMenu" {
        return AX.children(kids[0])
    }
    return kids
}

/// The app's own menu item for a shortcut (cmd+s -> File > Save), found by
/// walking its menu bar. Pressing it works in the background (cu-core technique).
/// Shortcut maps are cached per pid (60s TTL): a cold scan costs ~200 AX calls,
/// a cached lookup is free. Evicted when a cached press fails.
private var menuShortcutCache: [pid_t: (at: Date, items: [(String, Int, AXUIElement)])] = [:]

func menuItemForKeyChar(_ keyChar: String, flags: CGEventFlags, pid: pid_t) -> AXUIElement? {
    guard (flags.contains(.maskCommand) || flags.contains(.maskControl)), keyChar.count == 1 else { return nil }
    var want = flags.contains(.maskCommand) ? 0 : 8
    if flags.contains(.maskShift) { want |= 1 }
    if flags.contains(.maskAlternate) { want |= 2 }
    if flags.contains(.maskControl) { want |= 4 }
    if let hit = menuShortcutCache[pid], Date().timeIntervalSince(hit.at) < 60 {
        return hit.items.first { $0.0 == keyChar && $0.1 == want }?.2
    }
    let appEl = AX.appElement(pid: pid)
    guard let barVal = AX.copyAttr(appEl, kAXMenuBarAttribute) else { return nil }
    let bar = unsafeBitCast(barVal, to: AXUIElement.self)
    var items: [(String, Int, AXUIElement)] = []
    func scan(_ node: AXUIElement, _ depth: Int) {
        if depth > 4 { return }
        for item in menuChildren(node) {
            if let ch = AX.str(item, "AXMenuItemCmdChar"), !ch.isEmpty,
               let mods = (AX.copyAttr(item, "AXMenuItemCmdModifiers") as? NSNumber)?.intValue {
                items.append((ch.lowercased(), mods, item))
            }
            scan(item, depth + 1)
        }
    }
    scan(bar, 0)
    menuShortcutCache[pid] = (Date(), items)
    return items.first { $0.0 == keyChar && $0.1 == want }?.2
}

func evictMenuCache(_ pid: pid_t) { menuShortcutCache[pid] = nil }

/// Press one key: menu item (cmd/ctrl shortcuts) -> focused element's
/// AXConfirm/AXCancel (Return/Escape) -> window-stamped pid key event inside
/// a focus-without-raise window-key session. Frontmost app never changes.
func pressOneKey(vk: UInt16, flags: CGEventFlags, rawKey: String, pid: pid_t, confirm: Bool = false) throws -> String {
    guard pid > 0 else { throw Err.invalidParams("press_key needs a valid target pid (resolve the app first).") }
    let frontBefore = Background.frontmostPid()
    let creatingChord = flags.contains(.maskCommand) && [45, 31, 17].contains(vk)
    let windowsBefore = creatingChord ? AX.elements(AX.copyAttr(AX.appElement(pid: pid), kAXWindowsAttribute)).count : 0
    var resultVia: String? = nil
    let t0 = Date()
    func seg(_ label: String) {
        if ProcessInfo.processInfo.environment["COREUSE_TIMING"] == "1" {
            logErr("pressOneKey \(label): \(Int(Date().timeIntervalSince(t0) * 1000))ms")
        }
    }
    let base = rawKey.split(separator: "+").last.map { $0.trimmingCharacters(in: .whitespaces).lowercased() } ?? ""
    // Secure-field gate: text-producing keys (single char, no cmd/ctrl/alt)
    // must not land in a password field via press_key either.
    let textProducing = base.count == 1 && !flags.contains(.maskCommand) && !flags.contains(.maskControl) && !flags.contains(.maskAlternate)
    if textProducing, !Safety.secureInputAllowed,
       let f = AX.focusedElement(pid: pid), isSecureElement(f) {
        throw ToolFailure("SAFETY_SECURE_FIELD", "Refusing to press text keys into a secure (password) field. (COREUSE_ALLOW_SECURE_FIELD_INPUT=1 overrides for throwaway credentials.)")
    }
    // AXConfirm probe only when backgrounded: a frontmost target receives the
    // plain key event directly, and the probe costs two slow AX round-trips.
    if flags.isEmpty, vk == 36 || vk == 53, !Background.isFront(pid),
       let f = AX.focusedElement(pid: pid) {
        let action = vk == 36 ? "AXConfirm" : "AXCancel"
        if AX.actionNames(f).contains(action) {
            let fTitle = AX.str(f, kAXTitleAttribute) ?? AX.str(f, kAXDescriptionAttribute) ?? ""
            if Safety.isDestructiveTitle(fTitle), !confirm {
                throw ToolFailure("SAFETY_CONFIRM_REQUIRED",
                    "Focused element '\(fTitle)' looks destructive; refusing AXConfirm without confirm:true.")
            }
            if AX.perform(f, action) == .success {
                seg("ax-confirm")
                resultVia = vk == 36 ? "ax-confirm" : "ax-cancel"
            }
        }
    }
    seg("after-confirm-probe")
    // Window-stamped pid events first: empirically these land in background
    // apps (Calculator cmd+q) where menu AXPress from a bare CLI process can
    // report success yet be ignored. Menu routing is the fallback.
    let stamped = Background.withKeyWindow(pid) { () -> Bool in
        if Background.isFront(pid) {
            EventPoster.pressKey(vk: vk, flags: flags, pid: pid)
            return true
        }
        return EventPoster.pressKeyStamped(vk: vk, flags: flags, pid: pid)
    }
    seg("after-stamped")
    if stamped {
        resultVia = "events"
    } else if base.count == 1, let item = menuItemForKeyChar(base, flags: flags, pid: pid) {
        let ok = Background.withKeyWindow(pid) { AX.perform(item, kAXPressAction) == .success }
        seg("after-menu")
        if ok { resultVia = "menu" }
        evictMenuCache(pid)
    }
    guard resultVia != nil else {
        throw ToolFailure("EVENT_NOT_DELIVERED", "Key \(rawKey) could not be delivered to pid \(pid) by any route (stamped events and menu both failed).")
    }
    // Frontmost-restore guard for window chords (cmd+n/o/t/w): AppKit often
    // activates the target app asynchronously when a new window orders front
    // (observed 0.3-4s after the key event under load). Poll for the steal
    // and hand frontmost back; exit early once a new window has appeared and
    // no activation followed within a grace period.
    if let via = resultVia, frontBefore != 0, frontBefore != pid,
       flags.contains(.maskCommand), [45, 31, 17, 13].contains(vk) {
        let creating = creatingChord
        let appEl = AX.appElement(pid: pid)
        let beforeCount = windowsBefore
        var increaseAt: Date? = nil
        let deadline = Date().addingTimeInterval(creating ? 6.0 : 1.5)
        var restored = false
        while Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
            if Background.isFront(pid) {
                _ = AppLifecycle.activate(pid: frontBefore, waitMs: 120)
                seg("front-restored")
                restored = true
                break
            }
            if creating, increaseAt == nil,
               AX.elements(AX.copyAttr(appEl, kAXWindowsAttribute)).count > beforeCount {
                increaseAt = Date()
            } else if let inc = increaseAt, Date().timeIntervalSince(inc) > 0.5 {
                break
            }
        }
        if restored { return via + "+front-restored" }
        if creating {
            // Late-activation backstop: under load, new-window activation can
            // land seconds after the key event (past any sane blocking poll).
            // Re-check at +8s and hand frontmost back if the target took it.
            let targetPid = pid
            let restorePid = frontBefore
            // NSRunningApplication.activate() from a non-main thread is
            // unreliable here (our main thread blocks in readLine), so
            // restore via an osascript activation subprocess (by app name —
            // bundle-id form silently fails for Finder). Two checks: late
            // activations under load can land after the first one.
            let restoreName = AppLifecycle.runningApp(pid: restorePid)?.localizedName
            // Detached thread (not GCD/main queue: our main thread blocks in
            // readLine, which can starve queued blocks in this CLI process).
            Thread.detachNewThread {
                // Single late check at +8s: long enough for slow new-window
                // activations, short enough not to fight a deliberate user
                // app-switch long after this press completed.
                for delay in [8.0] {
                    Thread.sleep(forTimeInterval: 8.0)
                    guard Background.isFront(targetPid) else { continue }
                    if let name = restoreName {
                        let proc = Process()
                        proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
                        proc.arguments = ["-e", "tell application \"\(name)\" to activate"]
                        try? proc.run()
                        proc.waitUntilExit()
                    } else {
                        _ = AppLifecycle.activate(pid: restorePid, waitMs: 150)
                    }
                }
            }
            return via + "+late-restore-armed"
        }
    }
    return resultVia!
}

/// AX insertion at the caret (replaces selection): instant, any length,
/// background-safe. Verified by readback.
func tryAXInsert(_ el: AXUIElement?, _ text: String) -> Bool {
    guard let el else { return false }
    var settable = DarwinBoolean(false)
    guard AXUIElementIsAttributeSettable(el, kAXSelectedTextAttribute as CFString, &settable) == .success,
          settable.boolValue else { return false }
    _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
    guard AX.setAttr(el, kAXSelectedTextAttribute, text as CFString) == .success else { return false }
    Thread.sleep(forTimeInterval: 0.03)
    return (AX.valueString(el) ?? "").contains(text)
}

// MARK: - press_key

func handlePressKey(_ a: [String: Any]) throws -> ToolOutcome {
    try requireAX()
    let session = sessionOf(a)
    if let keys = a["keys"] as? [String], !keys.isEmpty {
        let pid0: pid_t = (a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil) ? try resolveAppArg(a).pid : workingPid(a, session: session)
        guard pid0 > 0 else { throw Err.invalidParams("press_key needs app/pid/bundle_id or a prior get_app_state in this session (no live working app).") }
        try denyCheck(a, pid: pid0)
        guard keys.count <= 100 else { throw Err.invalidParams("keys sequence capped at 100 (got \(keys.count)).") }
        // Pre-validate the WHOLE sequence before pressing anything: a bad
        // entry must not leave a pressed prefix behind.
        var extra: CGEventFlags = []
        if let mods = a["modifiers"] as? [String] {
            for mm in mods {
                switch mm.lowercased() {
                case "cmd", "command", "meta": extra.insert(.maskCommand)
                case "ctrl", "control": extra.insert(.maskControl)
                case "alt", "option": extra.insert(.maskAlternate)
                case "shift": extra.insert(.maskShift)
                case "fn": extra.insert(.maskSecondaryFn)
                default: throw Err.invalidParams("Unknown modifier '\(mm)'. Use cmd|shift|alt|ctrl|fn.")
                }
            }
        }
        var parsedSeq: [(String, UInt16, CGEventFlags)] = []
        for k in keys {
            guard let p0 = KeyCodes.parse(k) else {
                throw ToolFailure("INVALID_PARAMS", "Unknown key '\(k)' in sequence. \(KeyCodes.supportedHint)")
            }
            let merged = p0.flags.union(extra)
            if KeyCodes.isDestructiveChord(vk: p0.vk, flags: merged), !a.bool("confirm") {
                throw ToolFailure("SAFETY_CONFIRM_REQUIRED", "'\(k)' is a quit/lock chord. Re-issue with confirm=true if intended.")
            }
            parsedSeq.append((k, p0.vk, merged))
        }
        var seqVias: [String] = []
        for (k, seqVk, seqFlags) in parsedSeq {
            let p0 = (vk: seqVk, flags: seqFlags)
            do {
                seqVias.append(try pressOneKey(vk: p0.vk, flags: p0.flags, rawKey: k, pid: pid0, confirm: a.bool("confirm")))
                continue
            } catch let f as ToolFailure {
                var det = f.details ?? [:]
                det["completed_vias"] = seqVias
                det["failed_index"] = seqVias.count
                throw ToolFailure(f.code, f.message + " (sequence stopped at index \(seqVias.count); completed: \(seqVias.joined(separator: ",")))", details: det)
            }
        }
        var outcome = ToolOutcome(object: ["pressed": true, "sequence": keys, "sequence_via": seqVias, "count": keys.count, "pid": Int(pid0), "snapshot_id": session.snapshotId])
        appendReturnState(a, session: session, into: &outcome, pid: pid0, bundleId: bundleOfPid(pid0))
        return outcome
    }
    guard let key = a.str("key") else { throw Err.invalidParams("press_key needs key (or keys array).") }
    var parsedOpt = KeyCodes.parse(key)
    if let mods = a["modifiers"] as? [String], !mods.isEmpty {
        var extra: CGEventFlags = []
        for m in mods {
            switch m.lowercased() {
            case "cmd", "command", "meta": extra.insert(.maskCommand)
            case "ctrl", "control": extra.insert(.maskControl)
            case "alt", "option": extra.insert(.maskAlternate)
            case "shift": extra.insert(.maskShift)
            case "fn": extra.insert(.maskSecondaryFn)
            default: throw Err.invalidParams("Unknown modifier '\(m)'. Use cmd|shift|alt|ctrl|fn.")
            }
        }
        if let p = parsedOpt { parsedOpt = (p.vk, p.flags.union(extra)) }
    }
    guard let parsed = parsedOpt else {
        throw ToolFailure("INVALID_PARAMS", "Unknown key '\(key)'. \(KeyCodes.supportedHint)",
                          details: ["supported": KeyCodes.supportedHint])
    }
    if KeyCodes.isDestructiveChord(vk: parsed.vk, flags: parsed.flags), !a.bool("confirm") {
        throw ToolFailure("SAFETY_CONFIRM_REQUIRED",
            "'\(key)' is a quit/lock chord. Re-issue with confirm=true if intended.")
    }
    let pid: pid_t
    if a["pid"] != nil || a["app"] != nil || a["bundle_id"] != nil {
        pid = try resolveAppArg(a).pid
    } else {
        pid = workingPid(a, session: session)
    }
    guard pid > 0 else { throw Err.invalidParams("press_key needs app/pid/bundle_id or a prior get_app_state in this session (no live working app).") }
    try denyCheck(a, pid: pid)
    let pressVia = try pressOneKey(vk: parsed.vk, flags: parsed.flags, rawKey: key, pid: pid, confirm: a.bool("confirm"))
    var obj: [String: Any] = ["pressed": true, "key": key, "via": pressVia, "vk": Int(parsed.vk),
                              "pid": Int(pid), "snapshot_id": session.snapshotId]
    var outcome = ToolOutcome(object: obj)
    appendReturnState(a, session: session, into: &outcome, pid: pid, bundleId: bundleOfPid(pid))
    return outcome
}
