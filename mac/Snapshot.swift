// Reading an app's UI: walk the accessibility tree once, print one short line per useful element,
// and give every element an id that stays the same for as long as the element exists.
import AppKit
import ApplicationServices
import Foundation
import QuartzCore

/// Names in order, each once: an app can have dozens of windows with the same title.
func tally(_ names: [String], most: Int = 20) -> String {
    var order: [String] = [], count: [String: Int] = [:]
    for n in names { if count[n] == nil { order.append(n) }; count[n, default: 0] += 1 }
    return order.prefix(most).map { count[$0]! > 1 ? "\($0) ×\(count[$0]!)" : $0 }.joined(separator: ", ") + (order.count > most ? " and \(order.count - most) more (all:true lists them)" : "")
}

/// What an id points at: an AX element, or a screen point from text recognition.
enum Target { case element(AXUIElement), point(CGPoint) }

struct Entry {
    var id: String?            // nil for notes ("# window ...")
    var text: String           // the printed line without its id
    var role = ""
    var label = ""
    var also = ""              // what stands before it, for a box that is only called by its hint
    var target: Target?
    var cells: [AXUIElement] = []  // rows only: e12c2 is column 2 of row e12
    var columns: [String] = []     // rows only: what its columns are called
    var headings: [String] = []    // the same for a row of a page's table, whose boxes go by row and column already
    var enabled = true
    var value = ""             // as the app gives it, whole
    var focused = false, selected = false
    var place: CGRect?  // on screen, when asked for: never part of `text`, or a mere read would look like a change
    var line: String { id.map { "\($0) \(text)" } ?? text }
    /// Does it have this (in small letters) in it anywhere, also past where its line is cut short?
    func says(_ q: String) -> Bool {
        if text.lowercased().contains(q) { return true }
        guard value.utf16.count > 60 || label.utf16.count > 60 || q.contains("⏎") || q.contains("\n") else { return false }
        let q = q.replacingOccurrences(of: "⏎", with: "\n")
        return value.range(of: q, options: .caseInsensitive) != nil || label.range(of: q, options: .caseInsensitive) != nil
    }
    var isControl: Bool { actionable.contains(role) }
    var element: AXUIElement? { if case .element(let e)? = target { return e }; return nil }
    /// Out of view or not, it is still a part of its app.
    var isThere: Bool { element.map(attached) ?? false }
}

final class Snapshot {
    var entries: [Entry] = []
    var partial = false        // the app was too slow to read in time
    var unanswered = false     // the app did not answer, or not in time: what is missing here can still be on screen
    var busy = false           // a spinner, or a page still loading
    var hasWebContent = false
    var hasPage = false          // a page, though it may be empty
    var short = false            // a search ran out of time before it had seen every row
    var loading = false        // a page still loading
    var long = false           // a long page: what is out of view was not read, but for what was looked for
    var cut = false            // more siblings or search results than are read
    var unreadablePage = false
    var searchCut = false      // what was looked for is in more places than are read: another one may fit better
    var narrowed = false       // read while searching: a table's rows are the hits, not what is in view, and a long page has the hits too
    var takenAt: CFTimeInterval = 0
    var focusedWindow: AXUIElement?
    var windows: [ElementKey] = []  // windows and sheets read, to notice when a dialog opened
    var lines: [String] { entries.map(\.line) }
    var elementCount: Int { entries.reduce(0) { $0 + ($1.id == nil ? 0 : 1) } }
}

/// Everything remembered about one app between calls.
final class AppMemory {
    let life: Int                        // of all the apps that had this number, the how manieth
    init(_ life: Int) { self.life = life }
    var latest: Snapshot?
    var idOf: [ElementKey: String] = [:]
    var targets: [String: Entry] = [:]   // every id handed out, so an older id still works while its element lives
    var nextId = 0
    var spinning = false                 // a spinner here goes on and on: no reason to wait for it each time
    var longPages = Set<ElementKey>()    // pages that a walk did not get through
    var examined = Set<ElementKey>()     // windows already checked for parts that are only a picture
    var popup: AXUIElement?              // the drop-down or menu that was pressed last, if nothing was done since
    var menu: (of: AXUIElement, options: [String])?  // the same for the menu of a button in an app
    var list: (of: AXUIElement, options: [String])?  // the drop-down of a web page that was opened last, and what it offers
    var window: AXUIElement?             // the window this agent works in, whatever the app or the user focuses
    var fading: (menu: AXUIElement, until: CFTimeInterval)?  // a menu that something was chosen from
    var wrote: (window: AXUIElement, looks: String, at: CFTimeInterval)?  // text just written into a document, and its title bar before
    var wroteAt: CFTimeInterval = 0      // when text was last written through accessibility
    var saysNothing: AXUIElement?  // a window whose title bar did not show that its text had changed, though it was given time
    var shotScale: (window: CGWindowID, origin: CGPoint, perPixel: CGFloat)?  // how pixels of the last picture map to the screen
}

let skipRoles: Set<String> = ["ScrollBar", "ValueIndicator", "MenuBar", "Splitter", "GrowArea", "Ruler", "RulerMarker"]
let layoutRoles: Set<String> = ["Group", "SplitGroup", "ScrollArea", "LayoutArea", "LayoutItem", "Unknown", "Image", "Matte", "Toolbar", "Window", "Sheet", "Column", "Grid", "Menu"]
let actionable: Set<String> = [
    "Button", "TextField", "TextArea", "CheckBox", "RadioButton", "PopUpButton", "MenuButton", "MenuItem", "Link",
    "Tab", "Slider", "ComboBox", "SearchField", "Row", "Cell", "Incrementor", "DisclosureTriangle", "ColorWell",
    "DateField", "TimeField", "Stepper", "SegmentedControl", "Switch", "Toggle", "Heading",
]
let toggles: Set<String> = ["CheckBox", "RadioButton", "Switch", "Toggle"]
/// Controls that are meaningless without a name: when they have none, the text just before them is it.
let holdsValue: Set<String> = ["PopUpButton", "ComboBox", "TextField", "TextArea", "SearchField"]
let wantsCaption: Set<String> = ["PopUpButton", "MenuButton", "TextField", "TextArea", "SearchField", "ComboBox", "Slider", "Incrementor", "Stepper", "DateField", "TimeField", "ColorWell", "Switch", "Toggle"]
let subroleNames = ["IncrementArrow": "increment", "DecrementArrow": "decrement", "CloseButton": "close window",
                    "MinimizeButton": "minimize window", "ZoomButton": "zoom window", "FullScreenButton": "full screen"]

private enum A: Int, CaseIterable {
    case role, subrole, title, description, value, placeholder, enabled, children, min, max, selected, help, identifier, titleElement, disclosing, index, expanded
    var name: String {
        switch self {
        case .role: return kAXRoleAttribute
        case .subrole: return kAXSubroleAttribute
        case .title: return kAXTitleAttribute
        case .description: return kAXDescriptionAttribute
        case .value: return kAXValueAttribute
        case .placeholder: return kAXPlaceholderValueAttribute
        case .enabled: return kAXEnabledAttribute
        case .children: return kAXChildrenAttribute
        case .min: return kAXMinValueAttribute
        case .max: return kAXMaxValueAttribute
        case .selected: return kAXSelectedAttribute
        case .help: return kAXHelpAttribute
        case .identifier: return kAXIdentifierAttribute
        case .titleElement: return kAXTitleUIElementAttribute
        case .disclosing: return kAXDisclosingAttribute
        case .index: return kAXIndexAttribute
        case .expanded: return kAXExpandedAttribute
        }
    }
}
private let attributeNames = A.allCases.map(\.name) as CFArray

func text(_ value: AnyObject?) -> String {
    switch value {
    case let s as String: return s
    case let n as NSNumber: return n.stringValue
    default: return ""
    }
}

/// A date the way it can be set: only the parts of it that are there. `parts` are the bits of NSDatePicker's elements.
func day(_ date: Date, parts: Int) -> String {
    let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.calendar = Calendar(identifier: .gregorian)
    f.dateFormat = [parts & 0xE0 == 0xE0 ? "yyyy-MM-dd" : parts & 0xC0 != 0 ? "yyyy-MM" : "", parts & 0x02 != 0 ? "HH:mm:ss" : parts & 0x0C != 0 ? "HH:mm" : ""].filter { !$0.isEmpty }.joined(separator: " ")
    return f.string(from: date)
}

func clip(_ s: String, _ n: Int = 160) -> String {
    let flat = s.replacingOccurrences(of: "\n", with: "⏎")
    return flat.count > n ? String(flat.prefix(n)) + "…" : flat
}

/// Electron and Chromium apps ship "<Name> Framework.framework" (Electron Framework, Google Chrome Framework...).
func isChromium(_ pid: pid_t) -> Bool {
    if let known = sharedLock.withLock({ chromium[pid] }) { return known }
    guard let url = NSRunningApplication(processIdentifier: pid)?.bundleURL?.appendingPathComponent("Contents/Frameworks"),
          let items = try? FileManager.default.contentsOfDirectory(atPath: url.path) else { return false }
    let answer = items.contains { $0.hasSuffix(" Framework.framework") }
    sharedLock.withLock { chromium[pid] = answer }
    return answer
}
var chromium = [pid_t: Bool]()

// MARK: - Fetching

/// One element with everything needed to print it, read in a single round trip.
private final class Node {
    let element: AXUIElement
    var values: [AnyObject] = []
    var role = "", subrole = ""
    var children: [Node] = []
    var hiddenChildren = 0
    var searched = 0  // rows or items looked through when searching
    var loading = false
    var submenu = false
    var page: Page?                 // on a long page: which of the things in it are read
    var gaps = Set<Int>()           // the children before which some were left out
    var more = 0                    // things in it in all, when they are not all read
    var chosen: [AXUIElement] = []  // what a list says is chosen in it
    var table: (columns: [String], total: Int)?
    var unheard = false             // the app was too busy to say anything about it
    init(_ e: AXUIElement) { element = e }
    subscript(_ a: A) -> AnyObject? { values.isEmpty ? nil : values[a.rawValue] }
    var lost: Bool { values.isEmpty }
    var titleElement: AXUIElement? {
        guard let t = self[.titleElement], CFGetTypeID(t) == AXUIElementGetTypeID() else { return nil }
        return (t as! AXUIElement)
    }

    func load(_ options: ReadOptions) {
        var raw: CFArray?
        let said = asking(element) { AXUIElementCopyMultipleAttributeValues(element, attributeNames, AXCopyMultipleAttributeOptions(rawValue: 0), &raw) }
        unheard = said == .cannotComplete
        guard said == .success,
              let v = raw as? [AnyObject], v.count == A.allCases.count else { return }
        values = v
        role = text(v[A.role.rawValue]).replacingOccurrences(of: "AX", with: "")
        subrole = text(v[A.subrole.rawValue]).replacingOccurrences(of: "AX", with: "")
        if skipRoles.contains(role) { return }
        var kids = (v[A.children.rawValue] as? [AXUIElement]) ?? []
        // A submenu that is not open: say it is there, don't list it.
        if role == "MenuItem", !kids.isEmpty, (v[A.selected.rawValue] as? Bool) != true { submenu = true; kids = [] }
        switch role {
        case "Table", "Outline":
            var total: CFIndex = 0
            AXUIElementGetAttributeValueCount(element, kAXRowsAttribute as CFString, &total)
            var rows = page.map { $0.part(of: attrList(element, kAXRowsAttribute), in: role).kept } ?? attrList(element, kAXVisibleRowsAttribute)
            if rows.isEmpty { rows = Array(attrList(element, kAXRowsAttribute).prefix(200)) }
            if rows.isEmpty { rows = Array(kids.filter { roleOf($0) == "Row" }.prefix(200)) }
            if page == nil, let q = options.search, rows.count < total { (rows, searched) = matching(attrList(element, kAXRowsAttribute), q, first: options.first, limit: options.searchLimit) }
            // A selected row matters even when it is scrolled away: it is what the next command acts on.
            for r in attrList(element, kAXSelectedRowsAttribute).prefix(5) where !rows.contains(where: { same($0, r) }) { rows.append(r) }
            let header = attrElement(element, "AXHeader")
            let titles = header.map { attrList($0, kAXChildrenAttribute).map { attrString($0, kAXTitleAttribute) ?? attrString($0, kAXDescriptionAttribute) ?? "" } } ?? []
            table = (titles.contains { !$0.isEmpty } ? titles : [], max(total, rows.count))
            // Everything that is not a row or a column: usually nothing, sometimes a header with sort buttons.
            kids = rows + (kids.count - total < 20 ? kids.suffix(20).filter { k in !rows.contains { same($0, k) } && !["Row", "Column"].contains(roleOf(k)) && !same(k, header) } : [])
        case "List", "Collection":
            if !kids.isEmpty { chosen = attrList(element, kAXSelectedChildrenAttribute) }
            if page != nil { break }
            var visible = attrList(element, kAXVisibleChildrenAttribute)
            if visible.isEmpty, kids.count > 40 { visible = inView(kids, of: element) }
            if !visible.isEmpty, visible.count < kids.count {
                let all = kids
                if let q = options.search { (kids, searched) = matching(all, q, first: options.first, limit: options.searchLimit) } else { kids = visible }
                hiddenChildren = all.count - kids.count
            }
        case "WebArea": loading = (attr(element, "AXLoaded") as? Bool) == false
        default: break
        }
        if let page, table == nil, role != "Row" {
            let part = page.part(of: kids, in: role)
            if role == "WebArea", part.kept.isEmpty { self.page = nil } else { (kids, gaps) = part }
        }
        take(kids)
    }
    private func take(_ kids: [AXUIElement]) {
        children = kids.prefix(1000).map(Node.init)
        more = kids.count > 1000 ? kids.count : 0
        // A row is read whole.
        if role != "Row" { for c in children { c.page = page } }
    }
    /// Read this page by what is in view and what is looked for.
    func shorten(_ options: ReadOptions, _ time: PageTime) {
        guard let p = Page(element, words: options.words + (options.search.map { [$0] } ?? []), also: options.also, controls: options.controls, time: time), !time.expired else { return }
        page = p
        let part = p.part(of: attrList(element, kAXChildrenAttribute), in: role)
        gaps = part.gaps
        take(part.kept)
    }
}

/// The items of a long list that are in view, for lists that do not say it themselves, such as the columns of a file
/// browser: worked out from the height of one item, with the chosen ones kept. Nothing if they are not all alike.
private func inView(_ items: [AXUIElement], of list: AXUIElement) -> [AXUIElement] {
    guard let port = attrElement(list, kAXParentAttribute).flatMap(frame), let a = frame(items[0]), let b = frame(items[1]), a.minX == b.minX, b.minY - a.minY > 4 else { return [] }
    let pitch = b.minY - a.minY, from = max(0, Int((port.minY - a.minY) / pitch)), to = min(items.count, Int(((port.maxY - a.minY) / pitch).rounded(.up)))
    guard from < to, let check = frame(items[to - 1]), abs(check.minY - (a.minY + pitch * CGFloat(to - 1))) < pitch else { return [] }
    return Array(items[from..<to]) + attrList(list, kAXSelectedChildrenAttribute).filter { chosen in !items[from..<to].contains { same($0, chosen) } }
}

/// What rows out of view said when they were last read. An app can take milliseconds to make up each one, so a long list is
/// read once: the next search looks where this says first, and one that ran out of time goes on where it stopped.
private var rowTexts = [ElementKey: (text: String, at: CFTimeInterval)]()

/// Rows or items whose text contains `query`, in order, wherever they are scrolled to: stops at 20 hits or after `limit`.
/// "Item 640" is most often row 640, and most lists are sorted: look there first. `first`: one row is wanted, so one that says exactly `query` ends the search.
private func matching(_ items: [AXUIElement], _ query: String, first: Bool, limit: Double) -> (hits: [AXUIElement], searched: Int) {
    // A row is printed as "first | second": look for its first column.
    let session = Session.current, stop = CACurrentMediaTime() + limit, q = query.lowercased().components(separatedBy: " | ")[0]
    let wanted = [kAXValueAttribute, kAXTitleAttribute, kAXChildrenAttribute] as CFArray
    nonisolated(unsafe) var exact = false  // only ever set to true while rows are read side by side
    func contains(_ e: AXUIElement, _ depth: Int) -> Bool {
        if CACurrentMediaTime() > stop + 0.5 { return false }  // an app that answers slowly takes half a second for each question
        var raw: CFArray?  // all three in one request: most of the time goes into the number of requests
        guard AXUIElementCopyMultipleAttributeValues(e, wanted, AXCopyMultipleAttributeOptions(rawValue: 0), &raw) == .success, let v = raw as? [AnyObject], v.count == 3 else { return false }
        if let s = [v[0], v[1]].lazy.compactMap({ $0 as? String }).first(where: { !$0.isEmpty }) { let s = s.lowercased(); if s == q { exact = true }; return s.contains(q) }
        return depth < 5 && ((v[2] as? [AXUIElement]) ?? []).contains { contains($0, depth + 1) }
    }
    /// All the texts of a row, a line for each, or nil when the app did not say in time.
    func everything(_ e: AXUIElement) -> String? {
        var texts: [String] = [], whole = true
        func add(_ e: AXUIElement, _ depth: Int) {
            guard whole, CACurrentMediaTime() < stop + 0.5 else { whole = false; return }
            var raw: CFArray?
            let answer = AXUIElementCopyMultipleAttributeValues(e, wanted, AXCopyMultipleAttributeOptions(rawValue: 0), &raw)
            guard answer == .success, let v = raw as? [AnyObject], v.count == 3 else { if answer == .cannotComplete { whole = false }; return }
            if let s = [v[0], v[1]].lazy.compactMap({ $0 as? String }).first(where: { !$0.isEmpty }) { texts.append(s.lowercased()) }
            if depth < 5 { for kid in (v[2] as? [AXUIElement]) ?? [] { add(kid, depth + 1) } }
        }
        add(e, 0)
        return whole ? texts.joined(separator: "\n") : nil
    }
    var hits: [AXUIElement] = [], searched = 0
    if let n = q.components(separatedBy: CharacterSet.decimalDigits.inverted).last(where: { !$0.isEmpty }).flatMap({ Int($0) }), n < items.count + 2 {
        for i in [n - 1, n, n + 1, n - 2] where items.indices.contains(i) { exact = false; if contains(items[i], 0) { if exact { hits = [items[i]]; break }; if !first { hits.append(items[i]) } } }
        if first, !hits.isEmpty { return (hits, items.count) }
    }
    // As in a phone book: a dozen looks instead of one at every row. In a list with another order this finds nothing, or a
    // row that says exactly this all the same.
    if hits.isEmpty, items.count > 60 {
        func words(_ e: AXUIElement, _ depth: Int) -> String? {
            var raw: CFArray?
            guard AXUIElementCopyMultipleAttributeValues(e, wanted, AXCopyMultipleAttributeOptions(rawValue: 0), &raw) == .success, let v = raw as? [AnyObject], v.count == 3 else { return nil }
            if let s = [v[0], v[1]].lazy.compactMap({ $0 as? String }).first(where: { !$0.isEmpty }) { return s }
            return depth < 5 ? ((v[2] as? [AXUIElement]) ?? []).lazy.compactMap { words($0, depth + 1) }.first : nil
        }
        // Finder keeps an empty row at the top.
        func says(_ i: Int) -> String? { [i, i + 1, i - 1].lazy.filter(items.indices.contains).compactMap { words(items[$0], 0) }.first }
        let began = CACurrentMediaTime()
        if let top = says(0), let end = says(items.count - 1) {
            let falling = top.localizedStandardCompare(end) == .orderedDescending
            var low = 0, high = items.count - 1
            while low < high, CACurrentMediaTime() - began < max(0.4, limit * 0.3), let s = says((low + high) / 2) {
                if s.localizedStandardCompare(q) == (falling ? .orderedDescending : .orderedAscending) { low = (low + high) / 2 + 1 } else { high = (low + high) / 2 }
            }
            for i in [low, low + 1, low - 1] where items.indices.contains(i) {
                exact = false
                if contains(items[i], 0) { if exact { hits = [items[i]]; break }; hits.append(items[i]) }  // a part of its name, perhaps of two
            }
            if first, exact { return (hits, items.count) }
        }
    }
    exact = false
    // What it said is a hint where to look, never an answer by itself.
    let keys = items.map(ElementKey.init), began = CACurrentMediaTime()
    let said = sharedLock.withLock { keys.map { rowTexts[$0] } }
    for (i, was) in said.enumerated() where hits.count < 20 && was?.text.contains(q) == true && !hits.contains(where: { same($0, items[i]) }) {
        if CACurrentMediaTime() > stop { break }
        if contains(items[i], 0) { if first, exact { return ([items[i]], items.count) }; hits.append(items[i]) }
    }
    let likely = hits
    exact = false
    let order = items.indices.filter { said[$0] == nil } + items.indices.filter { said[$0] != nil }
    var fresh = said.filter { $0.map { began - $0.at < 30 } ?? false }.count
    for start in stride(from: 0, to: order.count, by: 60) {
        if hits.count >= 20 || CACurrentMediaTime() > stop || session.isCancelled || (!hits.isEmpty && CACurrentMediaTime() > stop - limit * 0.8) { break }
        let batch = Array(order[start..<min(order.count, start + 60)])
        var found = [String?](repeating: nil, count: batch.count)
        found.withUnsafeMutableBufferPointer { out in
            let out = UncheckedBuffer(out)
            DispatchQueue.concurrentPerform(iterations: batch.count) { out.base[$0] = everything(items[batch[$0]]) }
        }
        let now = CACurrentMediaTime()
        sharedLock.withLock {
            if rowTexts.count > 100_000 { rowTexts.removeAll() }
            for (i, text) in zip(batch, found) where text != nil { rowTexts[keys[i]] = (text!, now) }
        }
        for (i, text) in zip(batch, found) {
            guard let text else { continue }
            if !(said[i].map { began - $0.at < 30 } ?? false) { fresh += 1 }
            if text.contains(q), !likely.contains(where: { same($0, items[i]) }) { hits.append(items[i]) }
        }
        if first, let i = zip(batch, found).first(where: { $1?.components(separatedBy: "\n").contains(q) ?? false })?.0 { return ([items[i]], items.count) }
        searched += batch.count
    }
    return (hits.sorted { a, b in (keys.firstIndex(of: ElementKey(a)) ?? 0) < (keys.firstIndex(of: ElementKey(b)) ?? 0) }, max(searched, fresh))
}
struct UncheckedBuffer<T>: @unchecked Sendable { let base: UnsafeMutableBufferPointer<T>; init(_ b: UnsafeMutableBufferPointer<T>) { base = b } }

/// Load a whole tree, one level at a time, several elements at once: the app answers queued requests in one go,
/// which is about 2.5 times faster than asking one by one. False if time ran out first.
private func fetch(_ root: Node, _ pid: pid_t, _ options: ReadOptions, _ until: CFTimeInterval, _ time: PageTime) -> Bool {
    var deadline = until + time.used
    var level = [root], seen = 0, depth = 0
    while !level.isEmpty, depth < 60 {
        if level.count == 1 { level[0].load(options) } else {
            let nodes = level, workers = min(6, nodes.count)
            DispatchQueue.concurrentPerform(iterations: workers) { w in
                for i in stride(from: w, to: nodes.count, by: workers) {
                    // A busy app (open save panel, beachball) answers each call slowly: stop on time.
                    if CACurrentMediaTime() > deadline { return }
                    nodes[i].load(options)
                }
            }
        }
        // An app that froze for a moment said nothing about some of them. That is not the same as that they are gone.
        if level.contains(where: \.unheard) {
            if answers(pid, within: max(0, min(1, deadline - CACurrentMediaTime()))) { for n in level where n.unheard { if CACurrentMediaTime() > deadline { break }; n.load(options) } }
            if level.contains(where: \.unheard) { root.unheard = true; return false }
        }
        for page in level where page.role == "WebArea" && page.page == nil {
            guard CACurrentMediaTime() < deadline else { return false }
            time.search {
                let known = memory(pid).longPages.contains(ElementKey(page.element))
                if known ? canSearch(page.element, time) : isLong(page.element, time) { page.shorten(options, time) }
            }
            if time.done { return false }
            deadline = until + time.used
        }
        seen += level.count
        if CACurrentMediaTime() > deadline || seen > 6000 || Session.current.isCancelled { return false }
        level = level.flatMap(\.children)
        depth += 1
    }
    var again = 60
    regain(root, options, deadline, &again)
    return true
}

/// SwiftUI makes a row that is out of view only for as long as somebody reads it, and lets go of the one before. Read side by side,
/// some are gone by the time their words are asked for. What was lost that way is read once more, one after the other.
private func regain(_ node: Node, _ options: ReadOptions, _ deadline: CFTimeInterval, _ left: inout Int) {
    func whole(_ n: Node, _ depth: Int) { n.load(options); if depth < 12, CACurrentMediaTime() < deadline { for c in n.children { whole(c, depth + 1) } } }
    for child in node.children where left > 0 {
        if child.children.contains(where: \.lost) || child.lost { left -= 1; whole(child, 0) } else { regain(child, options, deadline, &left) }
    }
}

let maxLines = 300
/// The switch works about 2 s after it is thrown, and throwing it again starts that over. An app that was still starting, or
/// that another program switched back, needs it again; one that has no page to show is asked less and less often.
struct WebSwitch { var at: CFTimeInterval, times = 1, shown: ElementKey? = nil }  // `shown`: the window that had a page last
var webSwitch = [pid_t: WebSwitch]()

struct ReadOptions {
    var allWindows = false
    var followFocus = false   // move to the window the app has focused now
    var search: String?       // also find table rows and list items containing this, scrolled out of view or not
    var words: [String] = []  // on a long page: also what has one of these in it, in view or not
    var also: [AXUIElement] = []  // the same for these
    var controls = false      // the same for everything that can be pressed or filled in
    var first = false         // with search: stop at the first row that says exactly this
    var searchLimit = 5.0     // seconds; 0 looks only at the likeliest rows
    var frames = false        // add each element's place on screen
    var budget = 2.0          // seconds
}

/// Chromium says nothing more about a page that is out of sight (covered, or parked by Stage Manager) until something is asked of it. To
/// scroll to what is in view already changes nothing, and it tells everything within 30 ms. `e`: what is worked on, else the page seen last.
private nonisolated(unsafe) var pageSeen: [pid_t: AXUIElement] = [:]
private nonisolated(unsafe) var nudgedAt: [pid_t: CFTimeInterval] = [:]
func nudge(_ pid: pid_t, _ e: AXUIElement? = nil) {
    let box = e != nil
    guard isChromium(pid), !isFront(pid), let e = e ?? sharedLock.withLock({ pageSeen[pid] }) else { return }
    // A box on a page that can be seen brings itself into view, and must not go on doing so while somebody scrolls.
    if box, CACurrentMediaTime() - sharedLock.withLock({ nudgedAt[pid] ?? 0 }) < 0.25, !hidden(pid) { return }
    _ = AXUIElementPerformAction(e, "AXScrollToVisible" as CFString)
    sharedLock.withLock { nudgedAt[pid] = CACurrentMediaTime() }
}
/// The same as `outOfSight`, asked at most twice a second.
private nonisolated(unsafe) var sight: [pid_t: (hidden: Bool, at: CFTimeInterval)] = [:]
func forgetPage(_ pid: pid_t) { pageSeen[pid] = nil; nudgedAt[pid] = nil; sight[pid] = nil }
private func hidden(_ pid: pid_t) -> Bool {
    if let known = sharedLock.withLock({ sight[pid] }), CACurrentMediaTime() - known.at < 0.5 { return known.hidden }
    let now = outOfSight(pid)
    sharedLock.withLock { sight[pid] = (now, CACurrentMediaTime()) }
    return now
}
/// Is its window parked, or all of it under another one?
func outOfSight(_ pid: pid_t) -> Bool {
    guard !isFront(pid), let own = windowInfo(pid) else { return false }
    if own.parked { return true }
    for w in (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]) ?? [] {
        if w[kCGWindowNumber as String] as? CGWindowID == own.id { return false }
        if w[kCGWindowLayer as String] as? Int == 0, w[kCGWindowAlpha as String] as? Double == 1, let b = w[kCGWindowBounds as String] as? NSDictionary, CGRect(dictionaryRepresentation: b)?.contains(own.bounds) == true { return true }
    }
    return true  // not on this screen at all
}

/// Chromium says nothing about a page that was out of sight when its accessibility was switched on, until its window is shown
/// again. To raise, move or resize the window does not count, but an app that is hidden and comes back is taken for shown, wherever
/// its windows are. Only while Stage Manager has all of them parked: anywhere else the user could see them go and come.
private func wakePage(_ pid: pid_t) {
    let app = appElement(pid), windows = appWindows(pid).filter { $0.bounds.height > 40 }, turn = appTurn(pid), session = Session.current
    guard !isFront(pid), !windows.isEmpty, windows.allSatisfy(\.parked), turn.take(session, within: 0) else { return }
    defer { turn.give(session) }
    guard (attr(app, kAXHiddenAttribute) as? Bool) == false else { return }
    _ = setAttr(app, kAXHiddenAttribute, kCFBooleanTrue)
    nap(0.05)  // done in one go it does not notice
    // Whatever it said to the first, it must not stay hidden.
    let stop = CACurrentMediaTime() + 3
    repeat { _ = setAttr(app, kAXHiddenAttribute, kCFBooleanFalse); if (attr(app, kAXHiddenAttribute) as? Bool) == false { return }; nap(0.05) } while CACurrentMediaTime() < stop
    _ = setAttr(app, kAXHiddenAttribute, kCFBooleanFalse)
    if tracing { fputs("   could not confirm that app \(pid) was unhidden after 3 s; asked once more\n", stderr) }
}

let unseenPage = "# window note: the page in this window cannot be read yet: the browser has not shown it since it was asked to describe its pages. act with foreground:true and steps [{\"wait\":500}] shows it once and gives the front back"

/// Read the app's UI. The first look at a Chromium or Electron app also switches its accessibility on and waits
/// for the page to appear in the tree, which takes it a second or two.
func snapshot(_ pid: pid_t, _ options: ReadOptions = ReadOptions()) -> Snapshot {
    let snap = pageSnapshot(pid, options)
    guard !snap.hasPage, !snap.unanswered, isChromium(pid), sharedLock.withLock({ webSwitch[pid] != nil }), !isFront(pid), mayHavePage(snap) else { return snap }
    snap.unreadablePage = true
    snap.entries.append(Entry(id: nil, text: unseenPage))
    return snap
}

/// A question or a panel has no page, neither has an app without a window, and what lies under a sheet is not read.
private func mayHavePage(_ snap: Snapshot) -> Bool {
    guard snap.elementCount > 0, !snap.entries.contains(where: { $0.text.hasPrefix("# sheet") }), let w = snap.focusedWindow else { return false }
    return ["AXStandardWindow", ""].contains(attrString(w, kAXSubroleAttribute) ?? "") && !attrBool(w, kAXModalAttribute)
}

private func pageSnapshot(_ pid: pid_t, _ options: ReadOptions) -> Snapshot {
    if isChromium(pid), outOfSight(pid) {
        let asked = sharedLock.withLock { nudgedAt[pid] ?? 0 }
        if CACurrentMediaTime() - asked > 0.03 { nudge(pid) }
        nap(sharedLock.withLock { nudgedAt[pid] ?? 0 } + 0.03 - CACurrentMediaTime())
    }
    var snap = readOnce(pid, options)
    // Many apps only begin to put this together when they are asked for the first time, and at first have nothing but a window.
    if memory(pid).targets.count < 3 { let start = CACurrentMediaTime(); while !snap.windows.isEmpty, snap.elementCount < 3, CACurrentMediaTime() - start < 0.8 { nap(0.05); snap = readOnce(pid, options) } }
    if snap.unanswered || !isChromium(pid) { return snap }
    let window = snap.focusedWindow.map(ElementKey.init), now = CACurrentMediaTime()
    let due = sharedLock.withLock {
        guard let last = webSwitch[pid] else { webSwitch[pid] = WebSwitch(at: now); return true }
        if snap.hasWebContent { webSwitch[pid]!.shown = window; webSwitch[pid]!.times = 1; return false }
        guard mayHavePage(snap) else { return false }
        guard now - last.at > (last.shown == window ? 3 : min(60, 5 * pow(4, Double(last.times - 1)))) else { return false }
        webSwitch[pid]!.at = now; webSwitch[pid]!.times += 1; return true
    }
    guard due else { return snap }
    for name in ["AXManualAccessibility", "AXEnhancedUserInterface"] {  // reports an error but works
        AXUIElementSetAttributeValue(appElement(pid), name as CFString, kCFBooleanTrue)
    }
    var woken = false
    while !snap.hasWebContent && CACurrentMediaTime() < now + 4 {
        nap(0.1); snap = readOnce(pid, options)
        if !woken, !snap.hasPage, !snap.unanswered, CACurrentMediaTime() > now + 0.3 { woken = true; wakePage(pid) }
    }
    if snap.hasWebContent { let shown = snap.focusedWindow.map(ElementKey.init); sharedLock.withLock { webSwitch[pid]?.shown = shown; webSwitch[pid]?.times = 1 } }
    return snap
}

/// Read on while something loads, until `stop`. A spinner that turns while nothing else changes is not waited for to the end,
/// and once that is known not again. `read` answers nil when there is nothing more to read.
func loaded(_ pid: pid_t, _ first: Snapshot, by stop: CFTimeInterval, _ read: () -> Snapshot?) -> Snapshot {
    let mem = memory(pid)
    var snap = first, lines = first.lines, since = CACurrentMediaTime()
    while snap.busy, CACurrentMediaTime() < stop {
        let only = !snap.loading && !snap.unanswered  // a spinner in a page or window that is there
        if only, CACurrentMediaTime() - since > (mem.spinning ? 0.3 : 1.5) { mem.spinning = true; return snap }
        nap(0.15)
        guard let next = read() else { return snap }
        snap = next
        if snap.lines != lines { lines = snap.lines; since = CACurrentMediaTime() }
    }
    if !snap.busy { mem.spinning = false }
    return snap
}

private func readOnce(_ pid: pid_t, _ options: ReadOptions) -> Snapshot {
    let snap = Snapshot()
    let app = appElement(pid)
    AXUIElementSetMessagingTimeout(app, 0.5)
    snap.takenAt = CACurrentMediaTime()
    snap.narrowed = options.search != nil
    let time = PageTime()
    var deadline = snap.takenAt + options.budget
    // An app that is stuck would let every question below run into its time limit. What was on screen before still counts.
    var list: CFTypeRef?
    if asking(app, { AXUIElementCopyAttributeValue(app, kAXWindowsAttribute as CFString, &list) }) == .cannotComplete {
        snap.partial = true; snap.busy = true; snap.unanswered = true
        snap.entries = [Entry(id: nil, text: "(the app is not answering)")]
        return snap
    }
    let focused = focusedElement(pid), mem = memory(pid)
    var options = options
    if let focused { options.also.append(focused) }
    var lastLabel = "", windowTitle = ""
    var chosenBefore: [Int] = []  // lines marked in the columns further left of a file browser

    func note(_ line: String) { snap.entries.append(Entry(id: nil, text: line)) }

    /// `row` collects the plain text of a table row, printed as one line instead of one per cell.
    final class RowText {
        var columns: [String] = [], cell: [String] = [], column = 0, picture = ""
        var name: String { (columns + cell).first { !$0.isEmpty } ?? "" }
        /// An icon and the text beside it often say the same; two cells with the same number are two numbers.
        func add(_ s: String, picture isPicture: Bool) {
            if cell.last != s, picture != s { cell.append(s) }
            picture = isPicture ? s : ""
        }
        /// An empty cell keeps its place where its column can be told, or everything after it would seem to stand one to the left.
        func end(keep: Bool) { columns += cell.isEmpty && keep ? [""] : cell; cell = [] }
        func line(tidy: Bool) -> String {
            // A table that only places things on the page is mostly empty cells.
            if tidy, columns.count < 3 || columns.filter({ !$0.isEmpty }).count * 2 < columns.count { columns.removeAll { $0.isEmpty } }
            while columns.last == "" { columns.removeLast() }; return columns.joined(separator: " | ")
        }
    }
    var webDepth = 0, headings: [String] = []  // of the table being read
    var noted: Page?
    var edge = 0  // of a long page something was left out here: what stands before it is no name for what follows
    func gap() { edge = snap.entries.count; lastLabel = "" }

    func noteSearch(_ node: Node, of total: Int) {
        if node.searched > 0, node.searched < total { snap.short = true; note("# window note: looked through \(node.searched) of \(total) rows so far; the same again goes on from there, or use the app's own search") }
    }

    func show(_ node: Node, cell: String = "", row: RowText? = nil) {
        let role = node.role, subrole = node.subrole, element = node.element
        if role == "WebArea" { webDepth += 1 }
        defer {
            if role == "WebArea" { webDepth -= 1 }
            if node.gaps.contains(node.children.count) { gap() }
            // The last choice of a list is no name for the box after it: a click on it would go into the box.
            if role == "List", subrole.isEmpty { edge = snap.entries.count }
        }
        if skipRoles.contains(role) || ["MinimizeButton", "ZoomButton", "FullScreenButton"].contains(subrole) { return }
        if role == "Sheet" || role == "Drawer" { snap.windows.append(ElementKey(element)) }
        if role == "Sheet", !node.children.contains(where: { $0.role == "Sheet" }) { note("# sheet \"\(clip(text(node[.description]), 40))\" (answer it first)") }
        if role == "BusyIndicator" || (role == "ProgressIndicator" && text(node[.value]).isEmpty) || node.loading { snap.busy = true }
        if node.loading { snap.loading = true }
        if node.more > 0 { snap.cut = true; note("# window note: only the first 1000 of \(node.more) things here are listed; scroll or use the app's own search for the rest") }

        if role == "WebArea" { snap.hasPage = true }
        if role == "WebArea", !node.children.isEmpty { if !snap.hasWebContent { sharedLock.withLock { pageSeen[pid] = node.element } }; snap.hasWebContent = true }
        if role == "WebArea", node.page != nil, !snap.long { snap.long = true; note("# a long page: only what is in view is listed; state with find searches all of it, and steps find things by name anywhere on it") }
        if role == "WebArea", let page = node.page, page !== noted {
            if page.missedControls { snap.cut = true }
            for words in page.many {
                snap.cut = true; snap.searchCut = true
                note("# window note: only some matches for \"\(clip(words, 40))\" were read; the search stops at 200 matches or hints and checks at most 20000 fields")
            }
            noted = page
        }

        if ["ApplicationDialog", "ApplicationAlertDialog"].contains(subrole) {
            let name = [text(node[.title]), text(node[.description])].first { !$0.isEmpty } ?? ""
            note("# a dialog is open on the page\(name.isEmpty ? "" : ": \"\(clip(name, 60))\""). Answer or close it before using what is behind it")
        }

        // The arrows beside a date belong to it and say nothing: half of one.
        if role == "Incrementor", let last = snap.entries.last, ["DateField", "TimeField"].contains(last.role), case .element(let d)? = last.target, roleOf(d) == "DateTimeArea" { return }
        let parts = role == "DateTimeArea" ? (attr(element, "AXDateTimeComponents") as? NSNumber)?.intValue ?? 0xE0 : 0
        let shownRole = role == "StaticText" ? "Text" : role == "DateTimeArea" ? (parts & 0xE0 == 0 ? "TimeField" : "DateField") : (["Switch", "SearchField", "Toggle"].contains(subrole) ? subrole : role)
        var label = [text(node[.title]), text(node[.description]), text(node[.placeholder])].first { !$0.isEmpty } ?? ""
        var value = (node[.value] as? Date).map { day($0, parts: parts == 0 ? 0xE0 : parts) } ?? text(node[.value])
        // Said twice is noise, but a box called "Colour" that holds "Colour" is not empty. (Some give their placeholder as value.)
        if value == label, !(holdsValue.contains(shownRole) && [text(node[.title]), text(node[.description])].contains(label)) { value = "" }
        if role == "StaticText" && label.isEmpty { label = value; value = "" }
        if role == "Heading" { value = "" }  // its level
        if layoutRoles.contains(role) && label == windowTitle || role == "StaticText" && label == windowTitle { label = "" }
        let isActionable = actionable.contains(shownRole)
        var also = ""
        if isActionable && role != "Cell" && role != "Row" {
            if label.isEmpty, let t = node.titleElement { label = attrString(t, kAXValueAttribute) ?? attrString(t, kAXTitleAttribute) ?? "" }
            if label.isEmpty { label = subroleNames[subrole] ?? "" }
            if wantsCaption.contains(shownRole), row == nil, snap.entries.count > edge, let last = snap.entries.last, last.role == "Text", last.id != nil, last.label.count <= 40 {
                let caption = last.label.trimmingCharacters(in: CharacterSet(charactersIn: ": "))
                if label.isEmpty { label = caption } else if label == text(node[.placeholder]) { also = caption }
                if label.trimmingCharacters(in: CharacterSet(charactersIn: ": ")) == caption { snap.entries.removeLast() }  // now the control's own name
            }
            if label.isEmpty { label = text(node[.help]) }
            // A box in a table of a page is known by where it stands: "Water, February".
            if label.isEmpty, webDepth > 0, let row, wantsCaption.contains(shownRole) {
                label = [row.name, row.column < headings.count ? headings[row.column] : ""].filter { !$0.isEmpty }.map { clip($0, 60) }.joined(separator: ", ")
            }
            if label.isEmpty { let i = text(node[.identifier]); if !i.isEmpty && !i.hasPrefix("_") && !i.hasPrefix("NS") { label = i } }
        }
        if role == "MenuItem" && label.isEmpty { return }  // separator

        let isFocused = same(focused, element)
        // Inside a table row plain text joins the row's own line; anything you can operate keeps its own id.
        if let row, !isFocused || role == "StaticText", ["StaticText", "Image", "Cell"].contains(role) || (role == "TextField" && webDepth == 0 && !(value.isEmpty && label.isEmpty)) {
            let s = value.isEmpty ? label : value
            if role != "Cell", !s.isEmpty { row.add(clip(s, 80), picture: role == "Image") }
            for child in node.children { show(child, cell: cell, row: row) }
            return
        }

        let interesting = role != "Window" && role != "Sheet" && role != "Cell" && (isActionable || !label.isEmpty || !value.isEmpty)
        let duplicateText = !isActionable && (label.isEmpty ? value : label) == lastLabel
        if interesting && !(layoutRoles.contains(role) && label.isEmpty && value.isEmpty) && !duplicateText {
            var key = shownRole + cell
            if !label.isEmpty { key += " \"\(clip(label))\"" }
            if toggles.contains(shownRole) {
                key += value == "1" ? " on" : (value == "0" ? " off" : (value == "2" ? " mixed" : ""))
            } else if role == "DisclosureTriangle" { key += value == "1" ? " open" : " closed"
            } else if role == "Button", let open = node[.expanded] as? Bool { key += open ? " open" : isChromium(pid) ? "" : " closed"  // Chromium says "closed" of every button
            } else if !value.isEmpty { key += " = \"\(clip(value, 300))\"" }
            if ["Slider", "Stepper"].contains(role) {
                let lo = text(node[.min]), hi = text(node[.max])
                if !lo.isEmpty || !hi.isEmpty { key += " [\(lo)..\(hi)]" }
            }
            if isFocused {
                key += " *focused"
                // Show a text selection: it is otherwise invisible, and agents need it to verify select/replace.
                if let s = attrString(element, kAXSelectedTextAttribute), !s.isEmpty { key += " (selected \"\(clip(s, 60))\")" }
            }
            if (node[.selected] as? Bool) == true { key += " *selected" }
            if node.submenu { key += " (submenu)" }
            let enabled = (node[.enabled] as? Bool) != false
            if !enabled { key += " (disabled)" }
            snap.entries.append(Entry(id: "", text: key, role: shownRole, label: label, also: also, target: .element(element), enabled: enabled, value: text(node[.value]),
                                      focused: isFocused, selected: (node[.selected] as? Bool) == true, place: options.frames ? frame(element) : nil))
            lastLabel = label.isEmpty ? value : label
        }

        if let table = node.table {
            if !table.columns.isEmpty { note("# columns: " + table.columns.enumerated().map { "c\($0.offset + 1) \($0.element)" }.joined(separator: " | ")) }
            let rows = node.children.filter { $0.role == "Row" }
            func number(_ r: Node, _ i: Int) -> Int { ((r[.index] as? NSNumber)?.intValue ?? i) + 1 }
            if rows.count < table.total, options.search == nil, let a = rows.first, let b = rows.last(where: { ($0[.selected] as? Bool) != true }) {
                note("# rows \(number(a, 0))-\(number(b, rows.count - 1)) of \(table.total) in view (state with find searches all)")
            }
            noteSearch(node, of: table.total)
            let outer = headings
            headings = table.columns
            defer { headings = outer }
            // The row that says what the columns of a page's table are called can be scrolled out of view.
            if webDepth > 0, headings.isEmpty, let first = rows.first, number(first, 0) > 1, let top = attrList(element, kAXRowsAttribute).first {
                func words(_ e: AXUIElement, _ depth: Int) -> String {
                    let own = roleOf(e) == "StaticText" ? text(attr(e, kAXValueAttribute)) : ""
                    if !own.isEmpty || depth == 0 { return own }
                    return attrList(e, kAXChildrenAttribute).prefix(6).lazy.map { words($0, depth - 1) }.first { !$0.isEmpty } ?? ""
                }
                headings = attrList(top, kAXChildrenAttribute).prefix(60).map { words($0, 3) }
            }
            for (i, r) in rows.enumerated() {
                if r.more > 0 { snap.cut = true; note("# window note: only the first 1000 cells of this row are listed") }
                let number = number(r, i)
                let slot = snap.entries.count
                snap.entries.append(Entry(id: "", text: "", role: "Row", target: .element(r.element), cells: r.children.map(\.element), columns: table.columns, place: options.frames ? frame(r.element) : nil))
                let collected = RowText()
                let written = snap.entries.count
                for (c, cell) in r.children.enumerated() {
                    collected.column = c
                    show(cell, cell: "[r\(number),c\(c + 1)]", row: collected)
                    collected.end(keep: webDepth > 0 || c < table.columns.count && !table.columns[c].isEmpty)
                }
                if webDepth > 0, i == 0, headings.isEmpty, snap.entries.count == written { headings = collected.columns }
                let joined = collected.line(tidy: webDepth > 0)
                var line = "Row[r\(number)]" + (joined.isEmpty ? "" : " \"\(joined)\"")
                if (r[.selected] as? Bool) == true { line += " *selected" }
                if (r[.disclosing] as? Bool) == true { line += " (expanded)" }
                snap.entries[slot].text = line
                snap.entries[slot].label = joined
                if webDepth > 0 { snap.entries[slot].headings = headings }
                snap.entries[slot].selected = (r[.selected] as? Bool) == true
                // A row that only wraps one control (a settings sidebar) is that control: one line, not two.
                if joined.isEmpty, snap.entries.count == slot + 2, snap.entries[slot + 1].id != nil, snap.entries[slot + 1].isControl {
                    let state = line.dropFirst("Row[r\(number)]".count)
                    if !snap.entries[slot + 1].text.contains(" *selected") || !state.contains("*selected") { snap.entries[slot + 1].text += state }
                    if snap.entries[slot].selected { snap.entries[slot + 1].selected = true }
                    snap.entries.remove(at: slot)
                } else if joined.isEmpty, snap.entries.count == slot + 1, (r[.selected] as? Bool) != true {
                    snap.entries.removeLast()  // a gap between groups
                }
            }
            for child in node.children where child.role != "Row" { show(child) }
            return
        }
        noteSearch(node, of: node.children.count + node.hiddenChildren)
        if node.hiddenChildren > 0, options.search == nil { note("# showing \(node.children.count) of \(node.children.count + node.hiddenChildren) items in view (state with find searches all)") }
        // Nothing behind an open sheet can be used until it is answered, so only the sheet is worth reading.
        let sheets = role == "Window" || role == "Sheet" ? node.children.filter { $0.role == "Sheet" } : []
        if role == "Browser" { chosenBefore = [] }
        // In column view a choice in a further column is the one that counts; the folders on the way there are only open.
        if role == "List", !node.chosen.isEmpty {
            for i in chosenBefore { snap.entries[i].text = snap.entries[i].text.replacingOccurrences(of: " *selected", with: ""); snap.entries[i].selected = false }
            chosenBefore = []
        }
        for (i, child) in (sheets.isEmpty ? node.children : sheets).enumerated() {
            if node.gaps.contains(i) { gap() }
            let from = snap.entries.count
            show(child, cell: cell, row: row)
            // Finder can say of every file that it is not selected while its list has them right.
            guard node.chosen.contains(where: { same($0, child.element) }), let i = snap.entries.indices.dropFirst(from).first(where: { snap.entries[$0].id != nil }) else { continue }
            if !snap.entries[i].selected { snap.entries[i].text += " *selected"; snap.entries[i].selected = true }
            if role == "List" { chosenBefore.append(i) }
        }
    }

    func pagesIn(_ n: Node) -> [Node] { n.role == "WebArea" ? [n] : n.children.flatMap(pagesIn) }
    func cut(_ n: Node) -> Bool { n.more > 0 || n.children.contains(where: cut) }
    func walk(_ element: AXUIElement) {
        var root = Node(element), whole = fetch(root, pid, options, deadline, time)
        // Too much for the time there is, or for one list: then as a long page, and from now on.
        var pages: [Node] = []
        if !whole || cut(root) {
            for p in pagesIn(root) where p.page == nil && !mem.longPages.contains(ElementKey(p.element)) {
                time.search { if canSearch(p.element, time) { pages.append(p) } }
                if time.done { whole = false; break }
            }
        }
        if !pages.isEmpty, !time.done {
            pages.forEach { mem.longPages.insert(ElementKey($0.element)) }
            root = Node(element); deadline = CACurrentMediaTime() + options.budget - time.used
            whole = fetch(root, pid, options, deadline, time)
        }
        if !whole { snap.partial = true; if root.unheard || time.done || CACurrentMediaTime() > deadline + time.used { snap.unanswered = true } }
        if root.values.isEmpty { snap.unanswered = true }
        show(root)
    }

    // Main window first: helper windows (e.g. Writing Tools) must not come first.
    let main = attrElement(app, kAXMainWindowAttribute)
    var allWindows = orMain((list as? [AXUIElement]) ?? [], app).sorted { a, b in same(a, main) && !same(b, main) }
    // By default read only the window the user/agent is working in plus any dialogs: far fewer
    // tokens and AX calls than every window. Others are named so the agent can ask for them.
    let focusedWindow = attrElement(app, kAXFocusedWindowAttribute)
    snap.focusedWindow = focusedWindow
    var behind: AXUIElement?  // our document, in a tab that is not in front: read all the same
    if !options.followFocus, let own = mem.window, isBehindTab(own, pid) { behind = own; allWindows.insert(own, at: 0) }
    var windows = allWindows
    // This agent's own window if it has one and it still exists; else the one the app has focused.
    var working = topWindow(focusedWindow) ?? main ?? allWindows.first
    if !options.followFocus, let own = mem.window, allWindows.contains(where: { same($0, own) }) { working = own }
    mem.window = working
    if !options.allWindows, allWindows.count > 1 {
        let keep = allWindows.filter { w in
            same(working, w) || attrBool(w, kAXModalAttribute)
                || ["AXDialog", "AXSystemDialog", "AXFloatingWindow"].contains(attrString(w, kAXSubroleAttribute) ?? "")
        }
        if !keep.isEmpty {
            windows = keep
            let others = allWindows.filter { w in !keep.contains { same($0, w) } && !isOverlay(w) }.map { "\"" + clip(attrString($0, kAXTitleAttribute) ?? "", 40) + "\"" }
            if !others.isEmpty { note("# other windows ({window:\"title\"} step switches): " + tally(others)) }
        }
    }
    for window in windows {
        snap.windows.append(ElementKey(window))
        windowTitle = attrString(window, kAXTitleAttribute) ?? ""
        note("# window \"\(clip(windowTitle, 80))\"" + (same(window, behind) ? " (in a background tab)" : "") + (attrBool(window, kAXModalAttribute) ? " (modal: answer it first)" : ""))
        walk(window)
    }
    // An open context menu hangs off the app, not a window.
    for child in attrList(app, kAXChildrenAttribute) where roleOf(child) == "Menu" {
        if let f = mem.fading, CACurrentMediaTime() < f.until, same(f.menu, child) { continue }
        note("# open menu"); walk(child)
    }
    if let focused, windows.isEmpty { walk(focused) }
    // A file's name being edited is a field of its own, laid over the window.
    else if let focused, textRoles.contains(roleOf(focused)), let top = topWindow(attrElement(focused, kAXWindowAttribute)), isOverlay(top), !windows.contains(where: { same($0, top) }) { walk(focused) }
    if windows.isEmpty && snap.entries.isEmpty { note("(no windows)") }

    if snap.long, !options.words.isEmpty || options.controls { snap.narrowed = true }
    assignIds(snap, mem)
    return snap
}

/// A helper surface rather than a window to work in, such as the little one Finder edits a file name in.
func isOverlay(_ w: AXUIElement) -> Bool {
    roleOf(w) != "Sheet" && !["AXStandardWindow", "AXDialog", "AXSystemDialog"].contains(attrString(w, kAXSubroleAttribute) ?? "") && (attrString(w, kAXTitleAttribute) ?? "").isEmpty
}

// MARK: Documents in tabs. macOS lists only the front tab of a window as a window ("Prefer tabs when opening documents:
// Always" makes that every document). The others still exist: they can be read, and brought to the front of their tabs.

private func windowsOf(_ pid: pid_t) -> [AXUIElement] { windowList(appElement(pid)) }
func title(_ e: AXUIElement) -> String { attrString(e, kAXTitleAttribute) ?? "" }

/// The tab buttons of a window. They sit near the top of the tree; a web page's own tabs are not looked at.
func tabButtons(_ e: AXUIElement, _ depth: Int = 0) -> [AXUIElement] {
    attrList(e, kAXChildrenAttribute).prefix(40).flatMap { child -> [AXUIElement] in
        switch roleOf(child) {
        case "TabGroup": return attrList(child, kAXChildrenAttribute).filter { roleOf($0) == "RadioButton" }
        case "Group", "SplitGroup", "Toolbar": return depth < 5 ? tabButtons(child, depth + 1) : []
        default: return []
        }
    }
}

/// This window is a tab with another tab in front of it.
func isBehindTab(_ w: AXUIElement, _ pid: pid_t) -> Bool {
    let listed = windowsOf(pid)
    guard !listed.contains(where: { same($0, w) }), roleOf(w) == "Window" else { return false }
    let name = title(w)
    return !name.isEmpty && listed.contains { tabButtons($0).contains { title($0) == name } }
}

/// Switch to a window's tab by pressing it, which moves and raises nothing.
func showTab(_ w: AXUIElement, _ pid: pid_t) -> Bool {
    let name = title(w)
    func shown(_ seconds: Double) -> Bool {
        let stop = Date().addingTimeInterval(seconds)
        repeat { if windowsOf(pid).contains(where: { same($0, w) }) { return true }; nap(0.02) } while Date() < stop
        return false
    }
    // Two documents can have the same name: go on until it is really this one.
    for tab in windowsOf(pid).flatMap({ tabButtons($0) }) where title(tab) == name { if perform(tab, kAXPressAction), shown(0.6) { return true } }
    return perform(w, kAXRaiseAction) && shown(0.6)
}

/// The window or tab with this title; a tab is switched to.
func window(titled wanted: String, _ pid: pid_t) throws -> AXUIElement {
    let q = wanted.lowercased()
    func best(_ list: [AXUIElement]) -> AXUIElement? { list.first { title($0).lowercased() == q } ?? list.first { title($0).lowercased().contains(q) } }
    let all = windowsOf(pid)
    let inTabs = all.map { ($0, tabButtons($0)) }
    // Part of a title that fits several windows does not say which one is meant.
    let titles = Set((all + inTabs.flatMap(\.1)).map { title($0) }), fit = titles.filter { $0.lowercased().contains(q) }
    if !titles.contains(where: { $0.lowercased() == q }), fit.count > 1 { throw CUError("\"\(wanted)\" fits several windows, give the whole title: " + fit.sorted().joined(separator: ", ")) }
    if let w = best(all) { return w }
    for (w, list) in inTabs {
        guard let tab = best(list), perform(tab, kAXPressAction) else { continue }
        let stop = Date().addingTimeInterval(1)
        while Date() < stop { if let now = best(windowsOf(pid)) { return now }; nap(0.03) }
        return w
    }
    let names = (all + inTabs.flatMap(\.1)).map(title).filter { !$0.isEmpty }
    throw CUError("no window \"\(wanted)\"; have: " + Array(Set(names)).sorted().joined(separator: ", "))
}

/// Hold an app's input for a moment outside an act, for something that has to switch tabs.
func withTurn<T>(_ pid: pid_t, _ body: () throws -> T) throws -> T {
    let turn = appTurn(pid), session = Session.current
    guard turn.take(session, within: 10) else { throw CUError("another agent kept this app busy; try again") }
    defer { turn.give(session) }
    return try body()
}

/// The window a sheet belongs to (a window is its own).
func topWindow(_ e: AXUIElement?) -> AXUIElement? {
    var node = e
    for _ in 0..<4 { if let n = node, roleOf(n) == "Sheet" { node = attrElement(n, kAXParentAttribute) } }
    return node
}

/// Same element, same id. An app that rebuilds its elements on every read (some do) is matched by looks instead.
private func assignIds(_ snap: Snapshot, _ mem: AppMemory) {
    var claimed = Set<String>()
    var pending: [Int] = []
    for i in snap.entries.indices where snap.entries[i].id != nil {
        guard case .element(let e)? = snap.entries[i].target else { continue }
        if let id = mem.idOf[ElementKey(e)], claimed.insert(id).inserted { snap.entries[i].id = id } else { pending.append(i) }
    }
    if !pending.isEmpty {
        var byText: [String: [String]] = [:]
        for old in mem.latest?.entries ?? [] { if let id = old.id, !claimed.contains(id), !snap.long || !old.isThere { byText[old.text, default: []].append(id) } }
        if mem.targets.count > 20000 { mem.idOf = [:]; mem.targets = [:] }
        // An app that rebuilds its elements adds new keys for the same ids on every read.
        if mem.idOf.count > 20000 { mem.idOf = mem.idOf.filter { claimed.contains($0.value) } }
        // Lines that read the same ("Delete", three times) can only be told apart by their order, and that says nothing once
        // there are more or fewer of them.
        let counts = Dictionary(pending.map { (snap.entries[$0].text, 1) }, uniquingKeysWith: +)
        for (text, ids) in byText where ids.count != counts[text] ?? 0 && (ids.count > 1 || counts[text] ?? 0 > 1) { byText[text] = nil }
        // Drawn anew and changed in one go, such as the choice that was just made: the same thing, if nothing else is called that.
        var byName: [String: [String]] = [:], named: [String: Int] = [:]
        // A box that reads something else can be the same box of the next record: that is another thing.
        let name = { (e: Entry) in e.role + "\u{1}" + e.label + (holdsValue.contains(e.role) ? "\u{1}" + e.value : "") }
        let titles = { (s: Snapshot) in s.entries.filter { $0.role == "Heading" || $0.id == nil && $0.text.hasPrefix("# window ") }.map(\.text) }
        if let last = mem.latest, last.windows == snap.windows, !snap.long, titles(last) == titles(snap) {
            let same = Set(byText.values.joined())
            for old in last.entries { if let id = old.id, !old.label.isEmpty, !claimed.contains(id) { byName[name(old), default: []].append(same.contains(id) && counts[old.text] != nil ? "" : id) } }
            for e in snap.entries where e.id != nil { named[name(e), default: 0] += 1 }
        }
        for i in pending {
            let id: String, called = name(snap.entries[i])
            if var ids = byText[snap.entries[i].text], !ids.isEmpty { id = ids.removeFirst(); byText[snap.entries[i].text] = ids }
            else if named[called] == 1, let ids = byName[called], ids.count == 1, !ids[0].isEmpty { id = ids[0] }
            else { mem.nextId += 1; id = "e\(mem.nextId)" }
            snap.entries[i].id = id
            if case .element(let e)? = snap.entries[i].target { mem.idOf[ElementKey(e)] = id }
        }
    }
    for e in snap.entries { if let id = e.id { mem.targets[id] = e } }
    mem.latest = snap
}

/// What changed between two reads. Elements are followed by id, so a changed value is one "~" line, not two.
func diff(_ before: Snapshot, _ after: Snapshot) -> String {
    let old = Dictionary(before.entries.compactMap { e in e.id.map { ($0, e.text) } }, uniquingKeysWith: { a, _ in a })
    let ids = Set(after.entries.compactMap(\.id))
    var oldNotes = Set(before.entries.filter { $0.id == nil }.map(\.text))
    var out: [String] = []
    var gone: [String] = [], away = false
    // When another window or sheet took over, everything before it is gone from view: saying so line by line is noise.
    let sameWindows = before.windows == after.windows
    for e in before.entries where sameWindows { if let id = e.id, !ids.contains(id) { if after.long, e.isThere { away = true } else { gone.append("- " + e.line) } } }
    for e in after.entries {
        guard let id = e.id else { if oldNotes.remove(e.text) == nil && !e.text.hasPrefix("# rows") { out.append(e.text) }; continue }
        if let was = old[id] { if was != e.text { out.append("~ " + e.line) } } else { out.append("+ " + e.line) }
    }
    // As many things in each list as before, and others of them in view: it scrolled, and what is out of view is still there.
    let totals = { (s: Snapshot) in s.entries.filter { $0.id == nil && ($0.text.hasPrefix("# showing ") || $0.text.hasPrefix("# rows ")) }.compactMap { $0.text.components(separatedBy: " of ").last?.split(separator: " ").first.flatMap { Int($0) } } }
    let isRow = { (l: String) in l.contains(" Row") || l.contains("[r") }
    if gone.contains(where: isRow), out.contains(where: { $0.hasPrefix("+ ") && isRow($0) }), !totals(before).isEmpty, totals(before) == totals(after) {
        gone.removeAll(where: isRow)
        out.append("# this list has as many items as before: rows with + came into view")
    }
    if away, out.contains(where: { $0.hasPrefix("+ ") }) { out.append("# this long page scrolled: a line with + is new or came into view") }
    if out.isEmpty && gone.isEmpty { return "" }
    if out.count > 80 {
        let shown = after.lines.prefix(120)
        let rest = after.entries.count > shown.count ? "\n(+\(after.entries.count - shown.count) more lines: state with find to narrow)" : ""
        return "(large change: new state)\n" + shown.joined(separator: "\n") + rest
    }
    // What disappeared matters less than what is there now: name a few, count the rest.
    if gone.count > 8 { gone = gone.prefix(4) + ["- (and \(gone.count - 4) more gone)"] }
    return (gone + out).joined(separator: "\n")
}
