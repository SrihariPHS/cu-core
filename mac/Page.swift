// Long web pages. Walking one takes seconds and thousands of questions, but browsers search their pages themselves, for screen
// readers: in one call, and all of it. So of a long page only this is read: what is in view, what a search finds anywhere in it,
// and what lies around that. What is left out leaves a gap, and nothing gets its name from across one.
import ApplicationServices
import Foundation
import QuartzCore

/// All the pages of one read share five seconds for searches, besides the time for the walk.
final class PageTime {
    private let session = Session.current
    private(set) var used = 0.0
    private var stop = 0.0
    var done: Bool { used >= 5 || session.isCancelled }
    var expired: Bool { CACurrentMediaTime() >= stop || session.isCancelled }
    var left: Double { stop - CACurrentMediaTime() }

    func search(_ body: () -> Void) {
        guard !done else { return }
        let start = CACurrentMediaTime()
        stop = start + (5 - used)
        body()
        used = min(5, used + (CACurrentMediaTime() - start))
    }
}

private func ask(_ time: PageTime, _ page: AXUIElement, _ words: String? = nil, inView: Bool = false, kind: String = "AXAnyTypeSearchKey", limit: Int) -> [AXUIElement]? {
    guard !time.expired else { return nil }
    var q: [String: Any] = ["AXDirection": "AXDirectionNext", "AXResultsLimit": limit, "AXSearchKey": [kind], "AXVisibleOnly": inView, "AXImmediateDescendantsOnly": false]
    if let words { q["AXSearchText"] = words }
    var out: CFTypeRef?
    // The half second that any other question gets is too short for a search of 100,000 elements.
    AXUIElementSetMessagingTimeout(page, Float(max(0.001, min(time.left, words == nil && !inView ? 0.5 : 3))))
    defer { AXUIElementSetMessagingTimeout(page, 0) }
    guard AXUIElementCopyParameterizedAttributeValue(page, "AXUIElementsForSearchPredicate" as CFString, q as CFDictionary, &out) == .success else { return nil }
    return out as? [AXUIElement]
}

/// More on it than a walk gets through: today's limit is 6000 elements or two seconds.
func isLong(_ page: AXUIElement, _ time: PageTime) -> Bool { (ask(time, page, limit: 5000)?.count ?? 0) >= 5000 }
/// Can it be searched at all, and is it worth it?
func canSearch(_ page: AXUIElement, _ time: PageTime) -> Bool { (ask(time, page, limit: 500)?.count ?? 0) >= 500 }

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
    private let time: PageTime
    private(set) var missedControls = false
    private(set) var many: [String] = []  // found in more places than are read
    private var keep = Set<ElementKey>(), kids: [ElementKey: [AXUIElement]] = [:]

    /// Nil when the browser does not answer that, and then the page is walked as far as time allows.
    init?(_ page: AXUIElement, words: [String], also: [AXUIElement], controls: Bool, time: PageTime) {
        self.time = time
        self.page = page
        guard let shown = ask(time, page, inView: true, limit: 3000), !shown.isEmpty else { return nil }
        var found: [AXUIElement] = [], boxes: [AXUIElement] = []
        if !words.isEmpty { guard let all = ask(time, page, kind: "AXTextFieldSearchKey", limit: 20000) else { return nil }; boxes = all }
        // The search does not look at the hint in an empty box.
        let hints = texts(time, boxes, [kAXPlaceholderValueAttribute, kAXHelpAttribute, kAXIdentifierAttribute]), most = 200
        var searched = Set<String>()
        for w in words where searched.insert(w.lowercased()).inserted {
            guard let hits = ask(time, page, w, limit: 5000) else { return nil }
            let q = w.lowercased()
            // Exact names first, among the hints as well as the hits.
            let hinted = zip(boxes, hints).filter { $1.contains { $0.contains(q) } }
            let exactHints = hinted.filter { $1.contains(q) }.map(\.0)
            let exact = hits.count > most ? zip(hits, texts(time, hits, [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute])).filter { $1.contains(q) }.map(\.0) : []
            guard !time.expired else { return nil }
            found += exact.prefix(most)
            found += exactHints.prefix(most)
            let taken = Set(exact.prefix(most).map(ElementKey.init))
            found += hits.lazy.filter { !taken.contains(ElementKey($0)) }.prefix(most - taken.count)
            found += hinted.lazy.filter { !$1.contains(q) }.prefix(max(0, most - exactHints.count)).map(\.0)
            if hits.count > most || hinted.count > most || boxes.count >= 20000 { many.append(w) }
        }
        if controls {
            if let all = ask(time, page, kind: "AXControlSearchKey", limit: 5000), all.count < 5000 { found += all }
            else { missedControls = true }
        }
        keep = Set(shown.map(ElementKey.init))
        for (i, e) in (also + found).enumerated() {
            guard !time.expired else { return nil }
            add(e, around: i < also.count + 60)
            if controls, i >= also.count, !keep.contains(ElementKey(e)) { missedControls = true }
        }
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
            guard !time.expired, way.count < 60, let up = attrElement(node, kAXParentAttribute) else { return }  // it is on another page, or on none any more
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
        while !level.isEmpty, left > 0, !time.expired {
            level = Array(level.flatMap { children($0).prefix(left) }.prefix(left))
            level.forEach { keep.insert(ElementKey($0)) }
            left -= level.count
        }
    }
    private func children(_ e: AXUIElement) -> [AXUIElement] {
        if let known = kids[ElementKey(e)] { return known }
        guard !time.expired else { return [] }
        let list = attrList(e, kAXChildrenAttribute)
        kids[ElementKey(e)] = list
        return list
    }
}

/// What these elements say under `names`, in small letters: one question for each, several at a time.
private func texts(_ time: PageTime, _ all: [AXUIElement], _ names: [String]) -> [[String]] {
    var out = [[String]](repeating: [], count: all.count)
    out.withUnsafeMutableBufferPointer { b in
        let b = UncheckedBuffer(b)
        DispatchQueue.concurrentPerform(iterations: 6) { w in
            for i in stride(from: w, to: all.count, by: 6) {
                guard !time.expired else { return }
                var raw: CFArray?
                AXUIElementCopyMultipleAttributeValues(all[i], names as CFArray, AXCopyMultipleAttributeOptions(rawValue: 0), &raw)
                b.base[i] = ((raw as? [AnyObject]) ?? []).compactMap { ($0 as? String)?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
            }
        }
    }
    return out
}
