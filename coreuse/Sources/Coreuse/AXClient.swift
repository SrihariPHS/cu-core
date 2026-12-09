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
        guard let v = copyAttr(el, attr), CFGetTypeID(v) == AXValueGetTypeID() else { return nil }
        let axv = unsafeBitCast(v, to: AXValue.self)
        guard AXValueGetType(axv) == .cgPoint else { return nil }
        var p = CGPoint.zero
        AXValueGetValue(axv, .cgPoint, &p)
        return p
    }
    static func size(_ el: AXUIElement, _ attr: String) -> CGSize? {
        guard let v = copyAttr(el, attr), CFGetTypeID(v) == AXValueGetTypeID() else { return nil }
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
    /// One IPC for many attributes (vs one per attribute). Failed attributes
    /// come back as AXValue error placeholders — callers' String/NSNumber
    /// casts and AXValue type checks reject them naturally.
    static func multiAttrValues(_ el: AXUIElement, _ attrs: [String]) -> [CFTypeRef?] {
        var values: CFArray? = nil
        guard AXUIElementCopyMultipleAttributeValues(el, attrs as CFArray, [], &values) == .success,
              let values else { return Array(repeating: nil, count: attrs.count) }
        var out: [CFTypeRef?] = []
        out.reserveCapacity(attrs.count)
        for i in 0..<attrs.count {
            if i < CFArrayGetCount(values), let raw = CFArrayGetValueAtIndex(values, i) {
                out.append(Unmanaged<CFTypeRef>.fromOpaque(raw).takeUnretainedValue())
            } else { out.append(nil) }
        }
        return out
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
        guard let v = copyAttr(appElement(pid: pid), kAXFocusedUIElementAttribute),
              CFGetTypeID(v) == AXUIElementGetTypeID() else { return nil }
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
    var truncatedReason: String? = nil // scan_cap | match_limit | walk_timeout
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
        for (wi, w) in roots.enumerated() {
            var win: [String: Any] = [:]
            if let t = AX.str(w, kAXTitleAttribute) { win["title"] = t }
            if let f = AX.frame(w) {
                win["frame"] = ["x": f.origin.x, "y": f.origin.y, "w": f.width, "h": f.height]
            }
            if let main = AX.copyAttr(w, kAXMainAttribute) as? NSNumber { win["main"] = main.boolValue }
            win["index"] = wi
            let wid = Background.windowID(of: w)
            if wid > 0 { win["window_id"] = Int(wid) }
            out.windows.append(win)
        }

        struct Item { let el: AXUIElement; let parentId: String?; let depth: Int }
        final class NodeBox {
            var role = ""; var subrole = ""; var title: String? = nil; var desc: String? = nil
            var value: String? = nil; var help: String? = nil; var identifier: String? = nil
            var actions: [String] = []; var frame: CGRect? = nil
            var enabled: Bool? = nil; var focused: Bool? = nil; var children: [AXUIElement] = []
        }
        // One multi-attribute IPC per node (role/title/desc/subrole/value/
        // enabled/focused[/help/identifier]/position/size) — measured ~2x
        // faster than per-attribute copies with identical results.
        let bundleAttrs: [String] = detailed
            ? [kAXRoleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXSubroleAttribute, kAXValueAttribute, kAXEnabledAttribute, kAXFocusedAttribute, kAXHelpAttribute, kAXIdentifierAttribute, kAXPositionAttribute, kAXSizeAttribute]
            : [kAXRoleAttribute, kAXTitleAttribute, kAXDescriptionAttribute, kAXSubroleAttribute, kAXValueAttribute, kAXEnabledAttribute, kAXFocusedAttribute, kAXPositionAttribute, kAXSizeAttribute]
        func pointFrom(_ v: CFTypeRef?) -> CGPoint? {
            guard let v, CFGetTypeID(v) == AXValueGetTypeID() else { return nil }
            let axv = unsafeBitCast(v, to: AXValue.self)
            guard AXValueGetType(axv) == .cgPoint else { return nil }
            var pt = CGPoint.zero; AXValueGetValue(axv, .cgPoint, &pt); return pt
        }
        func sizeFrom(_ v: CFTypeRef?) -> CGSize? {
            guard let v, CFGetTypeID(v) == AXValueGetTypeID() else { return nil }
            let axv = unsafeBitCast(v, to: AXValue.self)
            guard AXValueGetType(axv) == .cgSize else { return nil }
            var sz = CGSize.zero; AXValueGetValue(axv, .cgSize, &sz); return sz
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

        // Collected tree for deterministic DFS emission (ids assigned
        // afterwards in strict DFS pre-order, independent of parallel
        // completion order and of BFS level timing).
        struct TreeNode { let el: AXUIElement; let box: NodeBox; let depth: Int; var childIndices: [Int] = [] }
        var treeNodes: [TreeNode] = []
        var rootNodeIndices: [Int] = []
        var nodeIndexByProvisionalId: [String: Int] = [:]

        // Level-synchronous BFS: attribute fetches for one depth level run in
        // parallel chunks (AX reads are IPC to the target; overlapping them
        // cuts cold-walk latency when the target services concurrent requests).
        // Fetched boxes are linked into a tree during consumption; ids are
        // assigned afterwards in DFS pre-order (see emission below).
        while !frontier.isEmpty {
            if seq >= scanCap {
                out.truncated = true; out.truncatedReason = "scan_cap"; out.dropped = frontier.count; break
            }
            if filterActive && matches >= matchLimit {
                out.truncated = true; out.truncatedReason = "match_limit"; out.dropped = frontier.count; break
            }
            if seq > 0 && Date() > deadline {
                out.truncated = true; out.truncatedReason = "walk_timeout"; out.dropped = frontier.count; break
            }
            let boxes = frontier.map { _ in NodeBox() }
            var chunkStart = 0
            var aborted = false
            while chunkStart < frontier.count {
                if Date() > deadline { aborted = true; break }
                let chunkEnd = min(chunkStart + workers, frontier.count)
                DispatchQueue.concurrentPerform(iterations: chunkEnd - chunkStart) { local in
                    let idx = chunkStart + local
                    let item = frontier[idx]
                    let el = item.el
                    let box = boxes[idx]
                    _ = AXUIElementSetMessagingTimeout(el, AX.messagingTimeout)
                    let isRoot = item.depth == 0
                    let vals = AX.multiAttrValues(el, bundleAttrs)
                    func sv(_ i: Int) -> String? { i < vals.count ? (vals[i] as? String) : nil }
                    func bv(_ i: Int, _ def: Bool) -> Bool {
                        guard i < vals.count, let v = vals[i], let n = v as? NSNumber else { return def }
                        return n.boolValue
                    }
                    let role = sv(0) ?? ""
                    box.role = role
                    box.title = sv(1)
                    box.desc = sv(2)
                    box.subrole = sv(3) ?? ""
                    let secure = role == "AXSecureTextField" || box.subrole == "AXSecureTextFieldSubrole"
                    if secure {
                        box.value = "••••••"
                    } else if let rv = vals.count > 4 ? vals[4] : nil {
                        if let str = rv as? String { box.value = truncated(str) }
                        else if let num = rv as? NSNumber { box.value = num.stringValue }
                    }
                    box.enabled = (vals.count > 5 ? vals[5] : nil).flatMap { ($0 as? NSNumber)?.boolValue }
                    box.focused = bv(6, false)
                    let posIdx = detailed ? 9 : 7
                    // Frame populated only where the output/meta use it (interactive
                    // or root or detailed); the values are already fetched free.
                    if detailed || isRoot || interactiveRoles.contains(role) {
                        if let pt = pointFrom(vals.count > posIdx ? vals[posIdx] : nil),
                           let sz = sizeFrom(vals.count > posIdx + 1 ? vals[posIdx + 1] : nil) {
                            box.frame = CGRect(origin: pt, size: sz)
                        }
                    }
                    if detailed {
                        box.help = sv(7).map { truncated($0, 200) }
                        box.identifier = sv(8)
                        box.actions = AX.actionNames(el)
                    }
                    if item.depth < maxDepth {
                        box.children = AX.children(el, fallbackNav: item.depth < 2)
                    }
                }
                chunkStart = chunkEnd
            }
            if aborted {
                out.truncated = true; out.truncatedReason = "walk_timeout"; out.dropped = frontier.count; break
            }
            var next: [Item] = []
            var consumedAll = true
            for (idx, item) in frontier.enumerated() {
                if seq >= scanCap || (filterActive && matches >= matchLimit) {
                    consumedAll = false; break
                }
                let box = boxes[idx]
                let provisionalId = "e\(seq)"; seq += 1
                let nodeIdx = treeNodes.count
                treeNodes.append(TreeNode(el: item.el, box: box, depth: item.depth))
                nodeIndexByProvisionalId[provisionalId] = nodeIdx
                if let parentId = item.parentId, let parentIdx = nodeIndexByProvisionalId[parentId] {
                    treeNodes[parentIdx].childIndices.append(nodeIdx)
                } else if item.depth == 0 {
                    rootNodeIndices.append(nodeIdx)
                }
                if isMatch(role: box.role, title: box.title, desc: box.desc, value: box.value) { matches += 1 }
                for kid in box.children { next.append(Item(el: kid, parentId: provisionalId, depth: item.depth + 1)) }
            }
            frontier = next
            if !consumedAll {
                out.truncated = true
                out.truncatedReason = out.truncatedReason ?? "scan_cap"
                out.dropped = next.count
                break
            }
        }
        // Deterministic DFS pre-order emission: same tree -> same ids on
        // every walk, regardless of parallel fetch completion order.
        var emitSeq = 0
        func emitNode(_ nodeIdx: Int, _ parentId: String?) {
            let node = treeNodes[nodeIdx]
            let box = node.box
            let id = "e\(emitSeq)"; emitSeq += 1
            var rec = ElementRecord(id: id, parentId: parentId, depth: node.depth,
                                    role: box.role, subrole: box.subrole,
                                    title: box.title.map { truncated($0) },
                                    desc: box.desc.map { truncated($0) },
                                    value: box.value,
                                    help: box.help,
                                    identifier: box.identifier,
                                    enabled: box.enabled, focused: box.focused,
                                    frame: box.frame, actions: box.actions)
            if pruneLayout && layoutRoles.contains(box.role)
                && (rec.title?.isEmpty ?? true) && (rec.desc?.isEmpty ?? true)
                && box.value == nil && box.actions.isEmpty {
                rec.pruned = true
            }
            out.records.append(rec)
            session.elements[id] = node.el
            session.meta[id] = ElementMeta(role: box.role, subrole: box.subrole,
                                           title: box.title ?? box.desc ?? "", pid: pid,
                                           bundleId: bundleId, frame: box.frame, actions: box.actions)
            for childIdx in node.childIndices { emitNode(childIdx, id) }
        }
        for rootIdx in rootNodeIndices { emitNode(rootIdx, nil) }
        out.matched = matches
        return out
    }
}
