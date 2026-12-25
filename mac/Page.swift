// Long web pages. Walking one takes seconds and thousands of questions, but browsers search their pages themselves, for screen
// readers: in one call, and all of it. So of a long page only this is read: what is in view, what a search finds anywhere in it,
// and what lies around that. What is left out leaves a gap, and nothing gets its name from across one.
import ApplicationServices
import Foundation

private func ask(_ page: AXUIElement, _ words: String? = nil, inView: Bool = false, kind: String = "AXAnyTypeSearchKey", limit: Int) -> [AXUIElement]? {
    var q: [String: Any] = ["AXDirection": "AXDirectionNext", "AXResultsLimit": limit, "AXSearchKey": [kind], "AXVisibleOnly": inView, "AXImmediateDescendantsOnly": false]
    if let words { q["AXSearchText"] = words }
    var out: CFTypeRef?
    // The half second that any other question gets is too short for a search of 100,000 elements.
    AXUIElementSetMessagingTimeout(page, words == nil && !inView ? 0.5 : 3)
    defer { AXUIElementSetMessagingTimeout(page, 0) }
    guard AXUIElementCopyParameterizedAttributeValue(page, "AXUIElementsForSearchPredicate" as CFString, q as CFDictionary, &out) == .success else { return nil }
    return out as? [AXUIElement]
}

/// More on it than a walk gets through: today's limit is 6000 elements or two seconds.
func isLong(_ page: AXUIElement) -> Bool { (ask(page, limit: 5000)?.count ?? 0) >= 5000 }
/// Can it be searched at all, and is it worth it?
func canSearch(_ page: AXUIElement) -> Bool { (ask(page, limit: 500)?.count ?? 0) >= 500 }

/// What to search a page for when something is called `name`: one line of it, as the browser has each line by itself, and for
/// "Water, February" also the row.
func wordsFor(_ name: String) -> [String] {
    let line = name.components(separatedBy: CharacterSet(charactersIn: "\n⏎")).max { $0.count < $1.count } ?? name
    let whole = line.trimmingCharacters(in: CharacterSet(charactersIn: ": …"))
    return [whole, name.range(of: ", ", options: .backwards).map { String(name[..<$0.lowerBound]) } ?? ""].filter { !$0.isEmpty }
}

/// The part of a long page that is read.
final class Page {
    private let page: AXUIElement
    private(set) var many: [(words: String, count: Int)] = []  // found in more places than are read
    private var keep = Set<ElementKey>(), kids: [ElementKey: [AXUIElement]] = [:]

    /// Nil when the browser does not answer that, and then the page is walked as far as time allows.
    init?(_ page: AXUIElement, words: [String], also: [AXUIElement], controls: Bool) {
        self.page = page
        guard let shown = ask(page, inView: true, limit: 3000), !shown.isEmpty else { return nil }
        var found: [AXUIElement] = [], boxes: [AXUIElement] = []
        if !words.isEmpty { guard let all = ask(page, kind: "AXTextFieldSearchKey", limit: 20000) else { return nil }; boxes = all }
        // The search does not look at the hint in an empty box.
        let hints = texts(boxes, [kAXPlaceholderValueAttribute, kAXHelpAttribute, kAXIdentifierAttribute]), most = 200
        for w in words {
            guard let hits = ask(page, w, limit: 5000) else { return nil }
            let q = w.lowercased(), hinted = zip(boxes, hints).filter { $1.contains { $0.contains(q) } }.map(\.0)
            // Of very many, those that are called exactly that come first.
            let exact = hits.count > most ? zip(hits, texts(hits, [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute])).filter { $1.contains(q) }.map(\.0) : []
            found += exact.prefix(most) + hinted.prefix(most) + hits.prefix(most)
            if hits.count > most { many.append((w, hits.count)) }
        }
        if controls { guard let all = ask(page, kind: "AXControlSearchKey", limit: 5000), all.count < 5000 else { return nil }; found += all }
        keep = Set(shown.map(ElementKey.init))
        for (i, e) in (also + found).enumerated() { add(e, around: i < also.count + 60) }
        kids = [:]
    }

    /// Those of `all` that are read, and before which of them something was left out (all.count: after the last).
    func part(of all: [AXUIElement], in parent: String) -> (kept: [AXUIElement], gaps: Set<Int>) {
        // What a page in a page hangs on. It is asked by itself where this one does not know what is in it.
        if parent == "ScrollArea" { return (all, []) }
        var kept: [AXUIElement] = [], gaps = Set<Int>(), left = false
        for e in all { if keep.contains(ElementKey(e)) { if left { gaps.insert(kept.count); left = false }; kept.append(e) } else { left = true } }
        if left { gaps.insert(kept.count) }
        return (kept, gaps)
    }

    /// `e` with what is in it and what it hangs on. `around`: also what comes right after it, as the words before a box are its name.
    private func add(_ e: AXUIElement, around: Bool) {
        var way: [AXUIElement] = [], node = e
        while !same(node, page) {
            guard way.count < 60, let up = attrElement(node, kAXParentAttribute) else { return }  // it is on another page, or on none any more
            way.append(node); node = up
        }
        guard !way.isEmpty else { return }  // the page itself
        way.forEach { keep.insert(ElementKey($0)) }
        inside(e, 40)
        guard around else { return }
        for i in way.indices.prefix(3) {
            let beside = children(i + 1 < way.count ? way[i + 1] : page)
            guard let at = beside.firstIndex(where: { same($0, way[i]) }) else { continue }
            for j in [at - 1, at + 1] where beside.indices.contains(j) { keep.insert(ElementKey(beside[j])); inside(beside[j], 12) }
        }
    }
    private func inside(_ e: AXUIElement, _ most: Int) {
        var level = [e], left = most
        while !level.isEmpty, left > 0 {
            level = Array(level.flatMap { children($0).prefix(left) }.prefix(left))
            level.forEach { keep.insert(ElementKey($0)) }
            left -= level.count
        }
    }
    private func children(_ e: AXUIElement) -> [AXUIElement] {
        if let known = kids[ElementKey(e)] { return known }
        let list = attrList(e, kAXChildrenAttribute)
        kids[ElementKey(e)] = list
        return list
    }
}

/// What these elements say under `names`, in small letters: one question for each, several at a time.
private func texts(_ all: [AXUIElement], _ names: [String]) -> [[String]] {
    var out = [[String]](repeating: [], count: all.count)
    out.withUnsafeMutableBufferPointer { b in
        let b = UncheckedBuffer(b)
        DispatchQueue.concurrentPerform(iterations: 6) { w in
            for i in stride(from: w, to: all.count, by: 6) {
                var raw: CFArray?
                AXUIElementCopyMultipleAttributeValues(all[i], names as CFArray, AXCopyMultipleAttributeOptions(rawValue: 0), &raw)
                b.base[i] = ((raw as? [AnyObject]) ?? []).compactMap { ($0 as? String)?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
            }
        }
    }
    return out
}
