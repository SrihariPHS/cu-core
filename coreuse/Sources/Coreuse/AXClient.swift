import ApplicationServices
import CoreGraphics
import Foundation

// MARK: - AX attribute helpers

enum AX {
    static var messagingTimeout: Float {
        if let s = ProcessInfo.processInfo.environment["COREUSE_AX_TIMEOUT"],
           let v = Float(s) { return v }
        return 2.0
    }

    static func copyAttr(_ el: AXUIElement, _ attr: String) -> CFTypeRef? {
        var v: CFTypeRef? = nil
        let err = AXUIElementCopyAttributeValue(el, attr as CFString, &v)
        guard err == .success else { return nil }
        return v
    }
    static func str(_ el: AXUIElement, _ attr: String) -> String? {
        guard let v = copyAttr(el, attr) else { return nil }
        return v as? String
    }
    static func boolAttr(_ el: AXUIElement, _ attr: String, default def: Bool) -> Bool {
        guard let v = copyAttr(el, attr) else { return def }
        if let n = v as? NSNumber { return n.boolValue }
        return def
    }
    /// Stringified kAXValueAttribute (redaction handled by caller for secure fields).
    static func valueString(_ el: AXUIElement) -> String? {
        guard let v = copyAttr(el, kAXValueAttribute) else { return nil }
        if let s = v as? String { return s }
        if let n = v as? NSNumber { return n.stringValue }
        return nil
    }
    static func point(_ el: AXUIElement, _ attr: String) -> CGPoint? {
        guard let v = copyAttr(el, attr) else { return nil }
        let axv = unsafeBitCast(v, to: AXValue.self)
        guard AXValueGetType(axv) == .cgPoint else { return nil }
        var p = CGPoint.zero
        AXValueGetValue(axv, .cgPoint, &p)
        return p
    }
    static func size(_ el: AXUIElement, _ attr: String) -> CGSize? {
        guard let v = copyAttr(el, attr) else { return nil }
        let axv = unsafeBitCast(v, to: AXValue.self)
        guard AXValueGetType(axv) == .cgSize else { return nil }
        var s = CGSize.zero
        AXValueGetValue(axv, .cgSize, &s)
        return s
    }
    static func frame(_ el: AXUIElement) -> CGRect? {
        guard let p = point(el, kAXPositionAttribute), let s = size(el, kAXSizeAttribute) else { return nil }
        return CGRect(origin: p, size: s)
    }
    static func elements(_ v: CFTypeRef?) -> [AXUIElement] {
        guard let v, CFGetTypeID(v) == CFArrayGetTypeID() else { return [] }
        let arr = unsafeBitCast(v, to: CFArray.self)
        let n = CFArrayGetCount(arr)
        var out: [AXUIElement] = []
        out.reserveCapacity(n)
        for i in 0..<n {
            if let raw = CFArrayGetValueAtIndex(arr, i) {
                out.append(Unmanaged<AXUIElement>.fromOpaque(raw).takeUnretainedValue())
            }
        }
        return out
    }
    static func children(_ el: AXUIElement, fallbackNav: Bool = false) -> [AXUIElement] {
        var kids = elements(copyAttr(el, kAXChildrenAttribute))
        if kids.isEmpty && fallbackNav {
            kids = elements(copyAttr(el, "AXChildrenInNavigationOrder"))
        }
        return kids
    }
    static func actionNames(_ el: AXUIElement) -> [String] {
        var v: CFArray? = nil
        guard AXUIElementCopyActionNames(el, &v) == .success,
              let arr = v else { return [] }
        var out: [String] = []
        for i in 0..<CFArrayGetCount(arr) {
            if let raw = CFArrayGetValueAtIndex(arr, i) {
                out.append(Unmanaged<CFString>.fromOpaque(raw).takeUnretainedValue() as String)
            }
        }
        return out.filter { !$0.contains(where: { $0.isWhitespace }) && $0.hasPrefix("AX") }
    }
    static func setAttr(_ el: AXUIElement, _ attr: String, _ value: CFTypeRef) -> AXError {
        AXUIElementSetAttributeValue(el, attr as CFString, value)
    }
    static func perform(_ el: AXUIElement, _ action: String) -> AXError {
        AXUIElementPerformAction(el, action as CFString)
    }
    static func appElement(pid: pid_t) -> AXUIElement {
        let el = AXUIElementCreateApplication(pid)
        _ = AXUIElementSetMessagingTimeout(el, messagingTimeout)
        return el
    }
    static func focusedElement(pid: pid_t) -> AXUIElement? {
        guard let v = copyAttr(appElement(pid: pid), kAXFocusedUIElementAttribute) else { return nil }
        if CFGetTypeID(v) == CFArrayGetTypeID() { return nil }
        return unsafeBitCast(v, to: AXUIElement.self)
    }
}

// MARK: - Element records

struct ElementRecord {
    var id: String
    var parentId: String? = nil
    var depth: Int
    var role: String = ""
    var subrole: String = ""
    var title: String? = nil
    var desc: String? = nil
    var value: String? = nil
    var help: String? = nil
    var identifier: String? = nil
    var enabled: Bool? = nil   // nil = not read this walk (detailed only)
    var focused: Bool? = nil
    var frame: CGRect? = nil
    var actions: [String] = []
    var pruned: Bool = false

    func toObject() -> [String: Any] {
        var o: [String: Any] = ["id": id, "depth": depth, "role": role]
        if let enabled { o["enabled"] = enabled }
        if let focused { o["focused"] = focused }
        if let parentId { o["parent_id"] = parentId }
        if !subrole.isEmpty { o["subrole"] = subrole }
        if let title, !title.isEmpty { o["title"] = title }
        if let desc, !desc.isEmpty { o["description"] = desc }
        if let value { o["value"] = value }
        if let help, !help.isEmpty { o["help"] = help }
        if let identifier, !identifier.isEmpty { o["identifier"] = identifier }
        if let frame {
            o["frame"] = ["x": frame.origin.x, "y": frame.origin.y, "w": frame.width, "h": frame.height]
        }
        if !actions.isEmpty { o["actions"] = actions }
        return o
    }
}

struct WalkOutput {
    var records: [ElementRecord] = []
    var windows: [[String: Any]] = []
    var truncated: Bool = false
    var dropped: Int = 0     // queued-but-unvisited lower bound when truncated
    var matched: Int = 0     // filter matches seen during walk
}

/// Bounded BFS AX walk with a slim per-node IPC profile:
/// always role+title(+desc fallback)+children; value only for text/static roles;
/// subrole only for text roles; actions/frame/enabled/focused only for interactive
/// roles and window roots; help/identifier only when `detailed`.
/// When a filter (query and/or interactive-only) is active, `maxElements` caps
/// MATCHES returned and the scan continues to `scanCap` visited nodes (query
/// searches past the cap — munim semantics), plus a wall-clock deadline.
enum AXWalk {
    static let layoutRoles: Set<String> = ["AXGroup", "AXUnknown", "AXSplitterGroup"]
    static let interactiveRoles: Set<String> = [
        "AXButton", "AXMenuButton", "AXMenuItem", "AXTextField", "AXTextArea", "AXSearchField",
        "AXSecureTextField", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXComboBox",
        "AXSlider", "AXLink", "AXTab", "AXDisclosureTriangle", "AXColorWell", "AXPath",
        "AXMenu", "AXTextField",
    ]
    static let textRoles: Set<String> = [
        "AXTextField", "AXTextArea", "AXSearchField", "AXSecureTextField", "AXComboBox", "AXStaticText",
    ]
    static var walkTimeoutSeconds: Double {
        if let s = ProcessInfo.processInfo.environment["COREUSE_WALK_TIMEOUT"],
           let v = Double(s), v > 0 { return v }
        return 6.0
    }

    static func walk(session: SessionState, pid: pid_t, bundleId: String?,
                     maxElements: Int, maxDepth: Int, pruneLayout: Bool,
                     rootIndex: Int? = nil, query: String? = nil,
                     interactiveOnly: Bool = false, detailed: Bool = false) -> WalkOutput {
        let started = Date()
        let queryLower = query?.lowercased()
        let filterActive = queryLower != nil || interactiveOnly
        let scanCap = filterActive ? min(max(maxElements * 4, 1500), 8000) : maxElements

        let appEl = AX.appElement(pid: pid)
        let windows = AX.elements(AX.copyAttr(appEl, kAXWindowsAttribute))
        var roots: [AXUIElement] = windows.isEmpty ? [appEl] : windows
        if let idx = rootIndex, roots.indices.contains(idx) { roots = [roots[idx]] }
        for w in roots { _ = AXUIElementSetMessagingTimeout(w, AX.messagingTimeout) }

        var out = WalkOutput()
        for w in roots {
            var win: [String: Any] = [:]
            if let t = AX.str(w, kAXTitleAttribute) { win["title"] = t }
            if let f = AX.frame(w) {
                win["frame"] = ["x": f.origin.x, "y": f.origin.y, "w": f.width, "h": f.height]
            }
            if let main = AX.copyAttr(w, kAXMainAttribute) as? NSNumber { win["main"] = main.boolValue }
            out.windows.append(win)
        }

        struct Item { let el: AXUIElement; let parentId: String?; let depth: Int }
        final class NodeBox {
            var role = ""; var subrole = ""; var title: String? = nil; var desc: String? = nil
            var value: String? = nil; var actions: [String] = []; var frame: CGRect? = nil
            var enabled: Bool? = nil; var focused: Bool? = nil; var children: [AXUIElement] = []
        }
        let workers: Int = {
            if let v = ProcessInfo.processInfo.environment["COREUSE_AX_WORKERS"], let n = Int(v) {
                return max(1, min(n, 8))
            }
            return 8
        }()
        var frontier: [Item] = roots.map { Item(el: $0, parentId: nil, depth: 0) }
        var seq = 0
        var matches = 0
        let deadline = started.addingTimeInterval(walkTimeoutSeconds)
        let matchLimit = queryLower != nil ? min(maxElements, 200) : maxElements

        func isMatch(role: String, title: String?, desc: String?, value: String?) -> Bool {
            if !filterActive { return true }
            if let q = queryLower {
                let hay = [role, title ?? "", desc ?? "", value ?? ""]
                if hay.contains(where: { $0.lowercased().contains(q) }) { return true }
            }
            if interactiveOnly && interactiveRoles.contains(role) { return true }
            return false
        }

        // Level-synchronous BFS: attribute fetches for one depth level run in
        // parallel chunks (AX reads are IPC to the target; overlapping them
        // cuts cold-walk latency when the target services concurrent requests).
        // Ids are assigned afterwards in frontier order, so output order and
        // id assignment stay deterministic BFS regardless of completion order.
        while !frontier.isEmpty {
            if seq >= scanCap {
                out.truncated = true; out.dropped = frontier.count; break
            }
            if filterActive && matches >= matchLimit {
                out.truncated = true; out.dropped = frontier.count; break
            }
            if seq > 0 && Date() > deadline {
                out.truncated = true; out.dropped = frontier.count; break
            }
            let boxes = frontier.map { _ in NodeBox() }
            var chunkStart = 0
            while chunkStart < frontier.count {
                let chunkEnd = min(chunkStart + workers, frontier.count)
                DispatchQueue.concurrentPerform(iterations: chunkEnd - chunkStart) { local in
                    let idx = chunkStart + local
                    let item = frontier[idx]
                    let el = item.el
                    let box = boxes[idx]
                    _ = AXUIElementSetMessagingTimeout(el, AX.messagingTimeout)
                    let isRoot = item.depth == 0
                    let role = AX.str(el, kAXRoleAttribute) ?? ""
                    box.role = role
                    let skipStatic = role == "AXStaticText" && interactiveOnly && queryLower == nil
                    let readTitle = !skipStatic && (isRoot || queryLower != nil || !interactiveOnly || !layoutRoles.contains(role))
                    let title = readTitle ? AX.str(el, kAXTitleAttribute) : nil
                    box.title = title
                    var desc: String? = nil
                    let titleHasQuery = queryLower.map { q in (title ?? "").lowercased().contains(q) } ?? false
                    let descEligible = interactiveRoles.contains(role) || role == "AXStaticText" || role == "AXWindow"
                    if !skipStatic && ((title == nil || title!.isEmpty) || (queryLower != nil && !titleHasQuery && descEligible)) {
                        desc = AX.str(el, kAXDescriptionAttribute)
                    }
                    box.desc = desc
                    let isText = textRoles.contains(role)
                    // Subroles matter beyond text fields: AXButton carries
                    // AXCloseButton/AXMinimizeButton/AXZoomButton (matchable).
                    let subrole = (isText || role == "AXButton" || detailed) ? (AX.str(el, kAXSubroleAttribute) ?? "") : ""
                    box.subrole = subrole
                    let secure = subrole == "AXSecureTextFieldSubrole"
                    let readValue = isText && (queryLower != nil || !interactiveOnly || interactiveRoles.contains(role))
                    box.value = readValue ? (secure ? "••••••" : AX.valueString(el).map { truncated($0) }) : nil
                    // Frame/actions/enabled/focused are lazy (detailed walks only;
                    // click re-reads live at action time). Roots always get a frame.
                    let rich = detailed || isRoot
                    if rich {
                        box.actions = AX.actionNames(el)
                        box.frame = AX.frame(el)
                        box.enabled = AX.boolAttr(el, kAXEnabledAttribute, default: true)
                        box.focused = AX.boolAttr(el, kAXFocusedAttribute, default: false)
                    }
                    if item.depth < maxDepth {
                        box.children = AX.children(el, fallbackNav: item.depth < 2)
                    }
                }
                chunkStart = chunkEnd
            }
            var next: [Item] = []
            var consumedAll = true
            for (idx, item) in frontier.enumerated() {
                if seq >= scanCap || (filterActive && matches >= matchLimit) {
                    consumedAll = false; break
                }
                let box = boxes[idx]
                let id = "e\(seq)"; seq += 1
                var rec = ElementRecord(id: id, parentId: item.parentId, depth: item.depth,
                                        role: box.role, subrole: box.subrole,
                                        title: box.title.map { truncated($0) },
                                        desc: box.desc.map { truncated($0) },
                                        value: box.value,
                                        help: detailed ? AX.str(item.el, kAXHelpAttribute).map { truncated($0, 200) } : nil,
                                        identifier: detailed ? AX.str(item.el, kAXIdentifierAttribute) : nil,
                                        enabled: box.enabled, focused: box.focused,
                                        frame: box.frame, actions: box.actions)
                if pruneLayout && layoutRoles.contains(box.role)
                    && (rec.title?.isEmpty ?? true) && (rec.desc?.isEmpty ?? true)
                    && box.value == nil && box.actions.isEmpty {
                    rec.pruned = true
                }
                if isMatch(role: box.role, title: box.title, desc: box.desc, value: box.value) { matches += 1 }
                out.records.append(rec)
                session.elements[id] = item.el
                session.meta[id] = ElementMeta(role: box.role, subrole: box.subrole,
                                               title: box.title ?? box.desc ?? "", pid: pid,
                                               bundleId: bundleId, frame: box.frame, actions: box.actions)
                for kid in box.children { next.append(Item(el: kid, parentId: id, depth: item.depth + 1)) }
            }
            frontier = next
            if !consumedAll {
                out.truncated = true
                out.dropped = next.count
                break
            }
        }
        out.matched = matches
        return out
    }
}
