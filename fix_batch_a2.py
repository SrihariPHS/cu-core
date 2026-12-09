import pathlib
ROOT = pathlib.Path("/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/coreuse/Sources/Coreuse")
def patch(fname, pairs):
    p = ROOT/fname; s = p.read_text()
    for old, new in pairs:
        assert old in s, f"{fname}: NOT FOUND {old[:90]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s); print("patched", fname)

patch("Actions.swift", [
# toggle readback on events-click path
("""        if via == nil {
            guard let c = liveCenter(el, meta: meta) else {
                throw ToolFailure("ELEMENT_STALE", "Element '\\(eid)' has no live frame to click. Re-snapshot with get_app_state.")
            }
            let winID = Background.windowID(of: el)
            let win = winID > 0 ? winID : Background.windowAt(c, meta.pid)
            Background.withKeyWindow(meta.pid) {
                EventPoster.click(at: c, pid: meta.pid, button: buttonRaw, count: clickCount, window: win)
            }
            via = "events"
        }""",
"""        if via == nil {
            guard let c = liveCenter(el, meta: meta) else {
                throw ToolFailure("ELEMENT_STALE", "Element '\\(eid)' has no live frame to click. Re-snapshot with get_app_state.")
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
                        "Clicked '\\(eid)' but its toggle state did not change (\\(afterToggle ?? "?")). Re-snapshot and check before retrying.",
                        details: ["element_id": eid, "role": meta.role])
                }
            }
        }"""),
# hover denyCheck both branches
("""    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        let wid = Background.windowID(of: el)""",
"""    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        try denyCheck(a, pid: meta.pid, meta: meta)
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        let wid = Background.windowID(of: el)"""),
("""        let pid = workingPid(a, session: session)
        EventPoster.move(to: CGPoint(x: x, y: y), pid: pid)""",
"""        let pid = workingPid(a, session: session)
        try denyCheck(a, pid: pid)
        EventPoster.move(to: CGPoint(x: x, y: y), pid: pid, window: Background.windowAt(CGPoint(x: x, y: y), pid))"""),
# scroll denyCheck element branch + fallback
("""    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        pt = c; pid = meta.pid""",
"""    if let (eid, el, meta) = try resolveTarget(a, session: session) {
        try denyCheck(a, pid: meta.pid, meta: meta)
        guard let c = liveCenter(el, meta: meta) else {
            throw ToolFailure("ELEMENT_STALE", "Element '\\(eid)' has no live frame. Re-snapshot with get_app_state.")
        }
        pt = c; pid = meta.pid"""),
("""    EventPoster.scroll(at: pt, pid: pid, dxLines: dx, dyLines: dy, window: Background.windowAt(pt, pid))""",
"""    try denyCheck(a, pid: pid)
    EventPoster.scroll(at: pt, pid: pid, dxLines: dx, dyLines: dy, window: Background.windowAt(pt, pid))"""),
# select_text deny + UTF16 length
("""    _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
    var obj: [String: Any] = ["selected": true, "element_id": eid, "snapshot_id": session.snapshotId]""",
"""    try denyCheck(a, pid: meta.pid, meta: meta)
    _ = AX.setAttr(el, kAXFocusedAttribute, kCFBooleanTrue)
    var obj: [String: Any] = ["selected": true, "element_id": eid, "snapshot_id": session.snapshotId]"""),
("""        let valueLen = AX.valueString(el)?.count ?? 0""",
"""        let valueLen = ((AX.valueString(el) ?? "") as NSString).length // UTF-16 units for CFRange"""),
# close_window index throw + denyCheck + menubar cast guard
("""    var idx = a.int("window_index") ?? windows.firstIndex(where: { AX.boolAttr($0, kAXMainAttribute, default: false) }) ?? 0
    if idx < 0 || idx >= windows.count { idx = 0 }""",
"""    try denyCheck(a, pid: app.pid)
    var idx = a.int("window_index") ?? windows.firstIndex(where: { AX.boolAttr($0, kAXMainAttribute, default: false) }) ?? 0
    guard idx >= 0 && idx < windows.count else {
        throw ToolFailure("WINDOW_NOT_FOUND",
            "window_index \\(idx) out of range for \\(app.name) (\\(windows.count) window(s)).",
            details: ["window_index": idx, "window_count": windows.count])
    }"""),
("""            if let barVal = AX.copyAttr(appEl, kAXMenuBarAttribute) {
                let bar = unsafeBitCast(barVal, to: AXUIElement.self)""",
"""            if let barVal = AX.copyAttr(appEl, kAXMenuBarAttribute),
               CFGetTypeID(barVal) == AXUIElementGetTypeID() {
                let bar = unsafeBitCast(barVal, to: AXUIElement.self)"""),
# tier3 dialog acceptance
("""        if AX.actionNames(win).contains("AXClose") {
            if AX.perform(win, "AXClose") == .success, closeOutcome() == .gone { tier3 = "activate-restore-ax-close" }
        }
        if tier3 == nil, let (btn, _) = attempts.first {
            if AX.perform(btn, kAXPressAction) == .success, closeOutcome() == .gone { tier3 = "activate-restore-button" }
        }""",
"""        if AX.actionNames(win).contains("AXClose") {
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
        }"""),
])
print("batch A2 done")
