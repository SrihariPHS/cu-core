import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

# ---------- pressOneKey: throws, secure gate, destructive confirm, delivery failure ----------
patch("Actions.swift", [(
"""func pressOneKey(vk: UInt16, flags: CGEventFlags, rawKey: String, pid: pid_t) -> String {""",
"""func pressOneKey(vk: UInt16, flags: CGEventFlags, rawKey: String, pid: pid_t, confirm: Bool = false) throws -> String {
    guard pid > 0 else { throw Err.invalidParams("press_key needs a valid target pid (resolve the app first).") }"""),
(
"""    let base = rawKey.split(separator: "+").last.map { $0.trimmingCharacters(in: .whitespaces).lowercased() } ?? \"\"""",
"""    let base = rawKey.split(separator: "+").last.map { $0.trimmingCharacters(in: .whitespaces).lowercased() } ?? ""
    // Secure-field gate: text-producing keys (single char, no cmd/ctrl/alt)
    // must not land in a password field via press_key either.
    let textProducing = base.count == 1 && !flags.contains(.maskCommand) && !flags.contains(.maskControl) && !flags.contains(.maskAlternate)
    if textProducing, !Safety.secureInputAllowed,
       let f = AX.focusedElement(pid: pid), isSecureElement(f) {
        throw ToolFailure("SAFETY_SECURE_FIELD", "Refusing to press text keys into a secure (password) field. (COREUSE_ALLOW_SECURE_FIELD_INPUT=1 overrides for throwaway credentials.)")
    }"""),
(
"""    if flags.isEmpty, vk == 36 || vk == 53, !Background.isFront(pid),
       let f = AX.focusedElement(pid: pid) {
        let action = vk == 36 ? "AXConfirm" : "AXCancel"
        if AX.actionNames(f).contains(action), AX.perform(f, action) == .success {
            seg("ax-confirm")
            resultVia = vk == 36 ? "ax-confirm" : "ax-cancel"
        }
    }""",
"""    if flags.isEmpty, vk == 36 || vk == 53, !Background.isFront(pid),
       let f = AX.focusedElement(pid: pid) {
        let action = vk == 36 ? "AXConfirm" : "AXCancel"
        if AX.actionNames(f).contains(action) {
            let fTitle = AX.str(f, kAXTitleAttribute) ?? AX.str(f, kAXDescriptionAttribute) ?? ""
            if Safety.isDestructiveTitle(fTitle), !confirm {
                throw ToolFailure("SAFETY_CONFIRM_REQUIRED",
                    "Focused element '\\(fTitle)' looks destructive; refusing AXConfirm without confirm:true.")
            }
            if AX.perform(f, action) == .success {
                seg("ax-confirm")
                resultVia = vk == 36 ? "ax-confirm" : "ax-cancel"
            }
        }
    }"""),
(
"""    if resultVia == nil { resultVia = "events" }""",
"""    guard resultVia != nil else {
        throw ToolFailure("EVENT_NOT_DELIVERED", "Key \\(rawKey) could not be delivered to pid \\(pid) by any route (stamped events and menu both failed).")
    }"""),
# call sites -> try + confirm passthrough
(
"""            seqVias.append(pressOneKey(vk: p0.vk, flags: p0.flags, rawKey: k, pid: pid0))""",
"""            seqVias.append(try pressOneKey(vk: p0.vk, flags: p0.flags, rawKey: k, pid: pid0, confirm: a.bool("confirm")))"""),
(
"""    let pressVia = pressOneKey(vk: parsed.vk, flags: parsed.flags, rawKey: key, pid: pid)""",
"""    let pressVia = try pressOneKey(vk: parsed.vk, flags: parsed.flags, rawKey: key, pid: pid, confirm: a.bool("confirm"))"""),
(
"""            _ = pressOneKey(vk: 36, flags: [], rawKey: "return", pid: meta.pid)""",
"""            _ = try pressOneKey(vk: 36, flags: [], rawKey: "return", pid: meta.pid, confirm: a.bool("confirm"))"""),
(
"""        _ = pressOneKey(vk: 36, flags: [], rawKey: "return", pid: pid)""",
"""        _ = try pressOneKey(vk: 36, flags: [], rawKey: "return", pid: pid, confirm: a.bool("confirm"))"""),
# sequence pre-validation: cap + strict modifiers + parse-all-first
(
"""        var seqVias: [String] = []
        for k in keys {
            guard var p0 = KeyCodes.parse(k) else {
                throw ToolFailure("INVALID_PARAMS", "Unknown key '\\(k)' in sequence. \\(KeyCodes.supportedHint)")
            }
            if let mods = a["modifiers"] as? [String] {
                var extra: CGEventFlags = []
                for mm in mods {
                    switch mm.lowercased() {
                    case "cmd", "command", "meta": extra.insert(.maskCommand)
                    case "ctrl", "control": extra.insert(.maskControl)
                    case "alt", "option": extra.insert(.maskAlternate)
                    case "shift": extra.insert(.maskShift)
                    case "fn": extra.insert(.maskSecondaryFn)
                    default: break
                    }
                }
                p0 = (p0.vk, p0.flags.union(extra))
            }
            if KeyCodes.isDestructiveChord(vk: p0.vk, flags: p0.flags), !a.bool("confirm") {
                throw ToolFailure("SAFETY_CONFIRM_REQUIRED", "'\\(k)' is a quit/lock chord. Re-issue with confirm=true if intended.")
            }""",
"""        guard keys.count <= 100 else { throw Err.invalidParams("keys sequence capped at 100 (got \\(keys.count)).") }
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
                default: throw Err.invalidParams("Unknown modifier '\\(mm)'. Use cmd|shift|alt|ctrl|fn.")
                }
            }
        }
        var parsedSeq: [(String, UInt16, CGEventFlags)] = []
        for k in keys {
            guard let p0 = KeyCodes.parse(k) else {
                throw ToolFailure("INVALID_PARAMS", "Unknown key '\\(k)' in sequence. \\(KeyCodes.supportedHint)")
            }
            let merged = p0.flags.union(extra)
            if KeyCodes.isDestructiveChord(vk: p0.vk, flags: merged), !a.bool("confirm") {
                throw ToolFailure("SAFETY_CONFIRM_REQUIRED", "'\\(k)' is a quit/lock chord. Re-issue with confirm=true if intended.")
            }
            parsedSeq.append((k, p0.vk, merged))
        }
        var seqVias: [String] = []
        for (k, seqVk, seqFlags) in parsedSeq {
            let p0 = (vk: seqVk, flags: seqFlags)"""),
])

# ---------- type_text: caps, default-branch deny+secure, key-window verify ----------
patch("Actions.swift", [(
"""    guard let text = a.str("text") else { throw Err.invalidParams("type_text needs text.") }""",
"""    guard let text = a.str("text") else { throw Err.invalidParams("type_text needs text.") }
    guard text.count <= 200_000 else { throw Err.invalidParams("type_text text capped at 200000 chars.") }"""),
(
"""        if let fel = AX.focusedElement(pid: pid),
           (AX.str(fel, kAXSubroleAttribute) ?? "") == "AXSecureTextFieldSubrole" {
            throw ToolFailure("SAFETY_SECURE_FIELD", "The focused element in '\\(app.name)' looks like a secure field. Refusing to type; pass element_id for a normal field.")
        }
    } else {
        pid = workingPid(a, session: session)
    }""",
"""        if let fel = AX.focusedElement(pid: pid), isSecureElement(fel), !Safety.secureInputAllowed {
            throw ToolFailure("SAFETY_SECURE_FIELD", "The focused element in '\\(app.name)' looks like a secure field. Refusing to type; pass element_id for a normal field.")
        }
    } else {
        pid = workingPid(a, session: session)
        try denyCheck(a, pid: pid)
    }"""),
(
"""    let insertTarget: AXUIElement? = targetedElement ?? AX.focusedElement(pid: pid).flatMap {
        AXWalk.textRoles.contains(AX.str($0, kAXRoleAttribute) ?? "") ? $0 : nil
    }""",
"""    let insertTarget: AXUIElement? = targetedElement ?? AX.focusedElement(pid: pid).flatMap {
        AXWalk.textRoles.contains(AX.str($0, kAXRoleAttribute) ?? "") ? $0 : nil
    }
    if let insertTarget, isSecureElement(insertTarget), !Safety.secureInputAllowed {
        throw ToolFailure("SAFETY_SECURE_FIELD", "Refusing to type into a secure (password) field. (COREUSE_ALLOW_SECURE_FIELD_INPUT=1 overrides for throwaway credentials.)")
    }"""),
(
"""        Background.withKeyWindow(pid) {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
        }
        via = "key-window\"""",
"""        Background.withKeyWindow(pid) {
            if let insertTarget { _ = AX.setAttr(insertTarget, kAXFocusedAttribute, kCFBooleanTrue) }
            EventPoster.typeKeysStamped(text, pid: pid)
        }
        via = "key-window"
        if let insertTarget {
            Thread.sleep(forTimeInterval: 0.08)
            guard (AX.valueString(insertTarget) ?? "").contains(text) else {
                throw ToolFailure("EVENT_NOT_DELIVERED", "Key-window typing did not land in the target field (readback mismatch).")
            }
        }"""),
# set_value: string cap + activate fallback verify
(
"""    guard a["value"] != nil else { throw Err.invalidParams("set_value needs a value (string|number|boolean).") }""",
"""    guard a["value"] != nil else { throw Err.invalidParams("set_value needs a value (string|number|boolean).") }
    if let s = a["value"] as? String, s.count > 200_000 { throw Err.invalidParams("set_value value capped at 200000 chars.") }"""),
(
"""            if !fallbackDone {
                if a.bool("activate") {
                    _ = AppLifecycle.activate(pid: meta.pid, waitMs: 150)
                    EventPoster.pressKey(vk: 0, flags: [.maskCommand], pid: meta.pid)
                    EventPoster.typeUnicode(s, pid: meta.pid)
                    via = "focused-type\"""",
"""            if !fallbackDone {
                if a.bool("activate") {
                    _ = AppLifecycle.activate(pid: meta.pid, waitMs: 150)
                    EventPoster.pressKey(vk: 0, flags: [.maskCommand], pid: meta.pid)
                    EventPoster.typeUnicode(s, pid: meta.pid)
                    Thread.sleep(forTimeInterval: 0.08)
                    guard AX.valueString(el) == s else {
                        throw ToolFailure("ACTION_UNSUPPORTED", "Activate-mode typing did not set the field (readback mismatch).", details: ["element_id": eid, "role": meta.role])
                    }
                    via = "focused-type\""""),
])
print("batch B2 done")
