// Running a batch of steps. Labels are looked up when their step runs, so one batch can open a dialog and
// fill it in. A step that turns out to have done nothing is reported, never passed over in silence.
import AppKit
import ApplicationServices
import Foundation

let actBudget = 26.0  // seconds; the caller gives up at 30

/// Symbols on keys and buttons, and the names accessibility gives them.
private let sameName: [Set<String>] = [
    ["×", "✕", "*", "x", "multiply", "multiply by", "times"], ["÷", "/", "divide", "divide by"],
    ["−", "–", "-", "subtract", "minus"], ["+", "add", "plus"], ["=", "equals", "equal"],
    ["%", "per cent", "percent", "percentage"], ["±", "+/-", "+/−", "⁺⁄₋", "change sign", "plus minus", "positive negative", "negate"],
    ["(", "open bracket", "open parenthesis", "left parenthesis"], [")", "close bracket", "close parenthesis", "right parenthesis"],
    [".", "decimal", "point", "decimal point", "decimal separator"], ["√", "square root"], ["c", "ac", "clear", "all clear"],
    ["×", "✕", "x", "close"], ["…", "⋯", "•••", "more", "more options"], ["←", "‹", "back"], ["save as", "save as:", "export as", "export as:"], ["→", "›", "forward"],
]

/// What does something when it is pressed; a row or a field is only chosen.
private let presses: Set<String> = ["Button", "MenuItem", "MenuButton", "Link", "PopUpButton", "RadioButton", "CheckBox", "Tab", "MenuBarItem", "Switch", "Toggle"]

final class Act {
    private(set) var app: NSRunningApplication
    private var pid: pid_t { app.processIdentifier }
    private var mem: AppMemory { memory(pid) }
    private var focus = KeyFocus()
    private let deadline = CACurrentMediaTime() + actBudget
    private let session = Session.current
    private var turn: Turn?           // this app's input, while we have it
    private var focusedBefore: AXUIElement?  // to notice that our own steps moved the app to another window
    private let start: [String: String]      // what was on screen before the first step: id and line
    private var acted = false                // a step that can change the screen has run
    private var wereAway = false             // the app does not list its windows, because they are on another desktop
    private var known: Set<ElementKey>?      // the app's windows so far, to notice the ones our steps open
    private var mayOpen = false              // a step has run that can open or switch windows; others appear by themselves
    private var handovers = 0
    private var userTab: AXUIElement?  // the tab the user was looking at, put back afterwards
    private var commanded = false     // the last step gave a command that should show, by its shortcut or in the menu
    private var waitedInVain = false  // a wait ran out, so there is no point in giving the app still more time
    private var confirmed = false  // all that was done is to give things a value, which is only over once they have it
    private var pressedAny = false
    private var chosenFrom: AXUIElement?  // the drop-down that something was just chosen from
    private var menuPressed = false, choicePressed = false  // the second: one that opens no menu of its own
    private var itemPressed: AXUIElement?                    // the item itself, but not on a page: there it can stay for good
    private var menuAsked = false  // the last step that did something opened a menu, which can take a moment to be there
    private var stale = false      // a step ran since the last read
    private var waited = false     // the step before this one only waited
    private var nothingOpens = false  // what this step names is there already, if at all: the step before opened nothing
    private var opener: (step: String, focus: AXUIElement?, sure: Bool)?  // the step just before this one, if it may open a place to type
    private var placesBefore: Set<ElementKey>?  // the windows and sheets there were before the last step that did something
    private let gone = "it is not on screen any more. A list, menu or calendar closes when an act ends: open it and choose in the same act"
    private var pressedLast: String?
    private var filledWith: String?
    private var offered = Set<String>()  // what was on screen when it was filled, by kind and name, and by id
    private var filled: AXUIElement?  // the box on a page that was written into last, and has not been left since
    private var justLeft = false  // a box on a page, on the way to what is pressed now
    private var pressedBox: AXUIElement?  // and that was a text box
    private var clickedInto: (box: AXUIElement, all: Bool)?  // the text box that was clicked last, if only keys came after it, and whether all of it is chosen
    private var pressedOnPage: CFTimeInterval?  // when something on a page was pressed, if nothing was done since
    private var inMenu = false     // the last shortcut is a command in the app's menu
    /// The last step gave a command whose name ends in "…", which means that the app asks something first: the command, and what was there before.
    private var question: (command: String, there: Set<ElementKey>, focus: AXUIElement?)?
    private(set) var notes: [String] = []
    private var used: [AXUIElement] = []  // what the steps named: on a long page it is read too, in view or not
    private(set) var lookBefore: [UInt8]?  // the window's picture before the first step that may only show in pixels

    init(_ app: NSRunningApplication, before: Snapshot? = nil) {
        self.app = app
        start = Dictionary((before?.entries ?? []).compactMap { e in e.id.map { ($0, e.text) } }, uniquingKeysWith: { a, _ in a })
    }

    // MARK: Finding things

    @discardableResult
    private func read(_ options: ReadOptions = ReadOptions()) -> Snapshot {
        stale = false
        var options = options
        followNewWindow()
        // Our own step switched to another window: follow it. Changes made by others are ignored.
        let now = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute))
        if turn != nil, mayOpen, let now, !sameWindow(now, focusedBefore), !isOverlay(now) { options.followFocus = true; focusedBefore = now }
        options.also += used.suffix(12)
        let seen = snapshot(pid, options)
        if let e = seen.entries.first(where: { $0.focused && textRoles.contains($0.role) }), case .element(let box)? = e.target { caretWent(to: box, pid) }
        return seen
    }

    /// A window that appears while our steps run, even during a wait, is where we work next (cmd+n, an Open panel).
    /// Unless another agent used the app in between: then it may be theirs. Or nothing we did can have opened it: an app
    /// that was just started goes on bringing back its old windows for a while.
    private func followNewWindow() {
        let all = windowList(appElement(pid)).filter { !isOverlay($0) }
        // The user came back from a full-screen app, or went to one: that shows and hides windows, and opens none.
        let away = !all.isEmpty && attrList(appElement(pid), kAXWindowsAttribute).isEmpty
        if away != wereAway { wereAway = away; known = (known ?? []).union(all.map(ElementKey.init)) }
        let new = known == nil ? [] : all.filter { !known!.contains(ElementKey($0)) }
        known = (known ?? []).union(all.map(ElementKey.init))
        let passed = appTurn(pid).handovers
        defer { handovers = passed }
        guard mayOpen, !new.isEmpty, passed == handovers else { return }
        // Several at once: an app that is still bringing back its windows. The one it works in is the one that was asked for.
        let at = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute))
        work(in: new.first { same($0, at) } ?? new[0])
    }
    private func work(in window: AXUIElement) {
        mem.window = window
        if focus.reaches(pid) { focus.release(); focus.take(pid, window) }
        // A busy app can say for a while that the caret is still in the window before.
        _ = settledFor(0.6) {
            same(topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute)), window) && focusedElement(pid).map { same(topWindow(attrElement($0, kAXWindowAttribute)), window) } ?? true
        }
        stale = true
    }

    /// Wait for our turn in this app (agents sharing an app alternate) and hold it until a wait or the end.
    private func enter(key: Bool) throws {
        if turn == nil {
            let t = appTurn(pid)
            guard t.take(session, within: max(0.1, deadline - CACurrentMediaTime())) else {
                throw CUError(session.isCancelled ? "stopped" : "another agent kept this app busy; try again")
            }
            turn = t
            userKeys.begin(pid)
            if !session.asked, !isFront(pid), let url = app.bundleURL { frontGuard.keepBehind(url, 30, start: true) }
            if let mine = lentKeys.back(pid, session) { focus = mine }
            if known == nil { handovers = t.handovers }
            followNewWindow()
            if let own = mem.window, isBehindTab(own, pid) {
                // Another agent's document, or the user's, is in front of ours in the same window.
                let front = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute))
                guard showTab(own, pid) else { throw CUError("could not switch to the tab \"\(attrString(own, kAXTitleAttribute) ?? "")\"") }
                if isFront(pid) { userTab = userTab ?? front }
                known = (known ?? []).union(windowList(appElement(pid)).map(ElementKey.init))
                stale = true
            }
            focusedBefore = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute))
        }
        if key {
            // A step of ours just opened or switched to this window (cmd+n, a dialog): that is where keys go now.
            let now = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute))
            if let now, !sameWindow(now, focusedBefore) {
                focusedBefore = now
                if isOverlay(now) { return }
                if mayOpen { mem.window = now }
            }
            // While Finder edits a file name it reports no focused window at all: taking the key again would end the edit.
            if now.map(isOverlay) ?? true, focus.reaches(pid) { return }
            focus.take(pid, memory(pid).window)
            focusedBefore = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute))
        }
    }

    /// Keys go wherever the app's caret is, and after switching windows it takes the app a moment to move it.
    /// So before any key: the caret must be in this agent's window. Typing into someone else's is never acceptable.
    private func confirmCaret() throws {
        guard let own = mem.window, windowList(appElement(pid)).count > 1 else { return }
        guard settledFor(0.3, { attr(own, kAXRoleAttribute) != nil }) else { mem.window = nil; throw CUError("your window in this app is closed; nothing was typed. Call state to see what is there, or open a window of your own") }
        func here() -> Bool {
            let window = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute))
            if window.map(isOverlay) ?? true { return true }
            // A question on a panel on our window does not always say what it hangs on.
            if let raw = attrElement(appElement(pid), kAXFocusedWindowAttribute), roleOf(raw) == "Sheet", nested(on: [own]).contains(where: { same($0, raw) }) { return true }
            guard same(window, own) else { return false }
            guard let f = focusedElement(pid), let top = topWindow(attrElement(f, kAXWindowAttribute)) else { return true }
            return same(top, own)
        }
        if settledFor(0.4, here) { return }
        _ = setAttr(own, kAXMainAttribute, kCFBooleanTrue)
        focus.release(); focus.take(pid, own)
        guard settledFor(0.6, here) else { throw CUError("the app did not move its caret to your window \"\(attrString(own, kAXTitleAttribute) ?? "")\"; nothing was typed") }
    }

    /// A shortcut that is greyed out and did nothing is only said when the rest can go on without it, like a copy with nothing chosen.
    /// It cannot after one that brings or closes the place for what comes next, or while the app waits for an answer: the text and the
    /// name meant for a new document would go into an old one, and each line end would press a button of the question.
    private func stopIfLost(_ key: String, _ item: String) throws {
        let (flags, name) = parseCombo(key)
        guard flags.contains(.maskCommand) else { return }
        let asking = windowList(appElement(pid)).first { attrBool($0, kAXModalAttribute) } ?? nested(on: mem.window.map { [$0] }).first
        let moves = ["n", "t", "o", "w"].contains(name), edits = flags == .maskCommand && ["a", "c", "x", "v", "z"].contains(name)
        guard moves || asking != nil && !edits else { return }
        throw CUError("\(key) is \"\(item)\" in the menu, which is greyed out, and nothing changed: it did nothing, so what comes after it would go to the wrong place" + (asking == nil ? "" : ". The app is asking something: answer that first"))
    }

    /// An app that draws a part of itself anew just after a box was clicked takes the caret away with the box, and what is typed next
    /// goes nowhere, without a word. It is put back into the one that stands there now.
    private func keepCaret() throws {
        guard let (box, all) = clickedInto else { return }
        // Wherever else the app has put the caret, it wants it there.
        func lost() -> Bool { !hasCaret(box) && focusedElement(pid).map { ["Window", "WebArea", "Application", "Group"].contains(roleOf($0)) } ?? true }
        guard lost(), !isWeb(box) || !attached(box) else { return }
        let now = successor(box)
        guard attached(now) else { throw CUError("the box that was clicked is gone, and nothing has the caret: nothing was typed") }
        clickedInto = (now, all)
        guard !hasCaret(now) else { return }
        try focusField(now)
        guard settledFor(0.5, { hasCaret(now) }) else { throw CUError("the app drew \"\(clip(nameOf(now), 40))\" anew and took the caret out of it: nothing was typed") }
        if all { _ = try pressKey("cmd+a", pid, keys: focus.reaches(pid)); syncEvents() }
    }

    /// An open menu closes as soon as the app loses the keys, so a wait for what is in it has to keep them.
    private func holdsMenu() -> Bool {
        let open = { self.read().entries.contains { $0.text == "# open menu" || self.menuAsked && $0.role == "MenuItem" } }
        return menuAsked ? settledFor(0.5, open) : open()
    }

    /// Let others use the app; anything we still need is taken again by the next step.
    /// `done`: the act is over. A box of its own that closes without the keys keeps them until the next one.
    func leave(done: Bool = false) {
        syncEvents()
        if done, turn != nil, focus.reaches(pid), !isFront(pid), let w = attrElement(appElement(pid), kAXFocusedWindowAttribute), roleOf(w) == "Window", !isOverlay(w), attrString(w, kAXSubroleAttribute) != "AXStandardWindow" {
            lentKeys.lend(focus, pid, session)
            focus = KeyFocus()
        }
        focus.release()
        if turn != nil, let userTab, isFront(pid), !same(userTab, mem.window), isBehindTab(userTab, pid) { _ = showTab(userTab, pid) }
        userTab = nil
        if turn != nil { userKeys.end(pid); if let url = app.bundleURL { frontGuard.keepBehind(url, 3, start: false) } }
        turn?.give(session); turn = nil
    }

    /// Everything that can hold a question: the app's windows, and what hangs on them.
    private func places() -> [AXUIElement] { windowList(appElement(pid)) + nested() }
    /// The sheets on them, and the ones on those: a panel that asks whether to replace a file.
    private func nested(on windows: [AXUIElement]? = nil, _ depth: Int = 0) -> [AXUIElement] {
        (windows ?? windowList(appElement(pid))).flatMap { w in
            let sheets = attrList(w, kAXChildrenAttribute).filter { roleOf($0) == "Sheet" }
            return sheets + (sheets.isEmpty || depth > 2 ? [] : nested(on: sheets, depth + 1))
        }
    }

    /// Something that only has a few buttons and something to say: nothing goes on until it is answered.
    private func isQuestion(_ w: AXUIElement) -> Bool {
        guard roleOf(w) == "Sheet" || attrBool(w, kAXModalAttribute) || attrString(w, kAXSubroleAttribute) == "AXDialog" else { return false }
        var level = [w], roles: [String: Int] = [:]
        for _ in 0..<6 {
            for e in level { roles[roleOf(e), default: 0] += 1 }
            level = Array(level.flatMap { roleOf($0) == "Button" ? [] : attrList($0, kAXChildrenAttribute).prefix(12) }.prefix(60))
        }
        return (1...6).contains(roles["Button"] ?? 0) && roles["StaticText"] != nil
            && !["TextField", "TextArea", "ComboBox", "Table", "Outline", "List", "Browser", "WebArea", "ProgressIndicator", "BusyIndicator"].contains { roles[$0] != nil }
    }

    /// Called with a menu command right before it is given. An app may hang its question on the window that lies on top of its
    /// others, whichever has the keys: that has to be this agent's, or the question comes up in somebody else's.
    private func willAsk(_ item: AXUIElement) {
        inMenu = true
        let name = nameOf(item)
        guard question == nil, name.hasSuffix("…") || name.hasSuffix("...") else { return }
        let real = { (w: AXUIElement) in attrString(w, kAXSubroleAttribute) == "AXStandardWindow" }, top = { windowList(appElement(self.pid)).first(where: real) }
        if let own = mem.window, real(own), let first = top(), !same(first, own), perform(own, kAXRaiseAction) { _ = settledFor(0.3) { same(top(), own) } }
        question = (name.trimmingCharacters(in: CharacterSet(charactersIn: " ….")), Set(places().map(ElementKey.init)), focusedElement(pid))
    }

    /// Keys that follow such a command are meant for what it asks, and until that is there the window behind would get them.
    private func awaitQuestion() throws {
        guard let q = question else { return }
        question = nil
        syncEvents()
        let inText = { (e: AXUIElement?) in e.map { textRoles.contains(roleOf($0)) } ?? false }
        let new = { self.places().first { !q.there.contains(ElementKey($0)) } }
        guard settledFor(inText(q.focus) ? 0.8 : 1.2, { new() != nil || inText(focusedElement(pid)) && !same(focusedElement(pid), q.focus) }) else { return }
        _ = settledFor(0.3) { inText(focusedElement(pid)) }
        if let sheet = new(), roleOf(sheet) == "Sheet", let on = topWindow(sheet), let own = mem.window, !same(on, own) {
            throw CUError("what \"\(q.command)\" asks came up in another window of the app, \"\(attrString(on, kAXTitleAttribute) ?? "")\"; nothing more was pressed. That window may be someone else's: open one of your own, or go there with {window:\"title\"}")
        }
    }

    private func current() -> Snapshot { mem.latest ?? read() }

    /// The last read still describes the screen well enough to press `e`: same windows, and `e` still exists.
    private func stillValid(_ e: AXUIElement, _ snap: Snapshot) -> Bool {
        guard attached(e) else { return false }
        guard stale else { return true }
        let windows = windowList(appElement(pid))
        guard windows.count <= snap.windows.count + 1, snap.windows.isEmpty || windows.contains(where: { w in snap.windows.contains(ElementKey(w)) }),
              sameWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute), snap.focusedWindow) else { return false }
        return true
    }

    /// The element itself, or what stands in its place: many apps draw a part of themselves anew after every change. Of several that
    /// are called the same it is the one at the same place among them, as long as there are as many.
    private func successor(_ e: AXUIElement) -> AXUIElement {
        guard !attached(e) else { return e }
        guard let id = mem.idOf[ElementKey(e)], let was = mem.targets[id] else { return e }
        let alike = { (s: Snapshot?) in (s?.entries ?? []).filter { $0.id != nil && $0.role == was.role && $0.label == was.label } }
        let before = alike(mem.latest), at = before.firstIndex { $0.id == id }, now = alike(read(ReadOptions(words: wordsFor(was.label))))
        let next = now.count == 1 && before.count < 2 && !was.label.isEmpty ? now[0] : now.count == before.count && at != nil ? now[at!] : nil
        if case .element(let x)? = next?.target { return x }
        return e
    }

    private func sameWindow(_ a: AXUIElement?, _ b: AXUIElement?) -> Bool { a == nil && b == nil || same(a, b) }

    static let valueRoles = textRoles.union(["PopUpButton", "Slider", "Incrementor", "Stepper", "CheckBox", "Switch", "Toggle", "DateField", "TimeField", "DisclosureTriangle", "Image"])

    enum Match { case none, one(Entry), many([Entry]) }

    /// Exact label first (controls before plain text), then a unique partial match. Two different partial
    /// matches are an error with the choices listed: pressing the wrong button is worse than asking.
    /// To set something, what can hold a value comes first: the file called "Old", not the tab called "Old".
    /// `whole`: only by its whole name.
    static func match(_ name: String, in entries: [Entry], setting: Bool = false, whole: Bool = false, folds: Bool = false) -> Match {
        let found = find(name, in: entries, setting: setting, whole: whole, folds: folds)
        // "Format:" and "Format" are the same to anybody who reads them.
        guard case .none = found, name.count > 1, name.hasSuffix(":") else { return found }
        return find(String(name.dropLast()), in: entries, setting: setting, whole: whole, folds: folds)
    }
    enum Part { case none, piece, words }
    /// "Red" is a part of "Dark red", and "Java" a piece of "JavaScript". "10" is nothing at all of "100".
    static func part(_ q: String, of label: String) -> Part {
        var best = Part.none, from = label.startIndex
        while let r = label.range(of: q, range: from..<label.endIndex) {
            let before = r.lowerBound > label.startIndex ? label[label.index(before: r.lowerBound)] : " ", after = r.upperBound < label.endIndex ? label[r.upperBound] : " "
            if !(q.first!.isNumber && before.isNumber), !(q.last!.isNumber && after.isNumber) {
                if !(q.first!.isLetter && before.isLetter), !(q.last!.isLetter && after.isLetter) { return .words }
                best = .piece
            }
            from = label.index(after: r.lowerBound)
        }
        return best
    }
    /// To set "Tulip" is never meant for the button "Add Tulip", unless it is one that opens and closes.
    private static func takesValue(_ e: Entry, folds: Bool) -> Bool {
        if valueRoles.contains(e.role) || ["Row", "Cell", "RadioButton", "MenuButton", "Text", "StaticText", "WebArea"].contains(e.role) { return true }
        if folds, case .element(let x)? = e.target { return attr(x, kAXExpandedAttribute) != nil || attr(x, kAXDisclosingAttribute) != nil }
        return false
    }
    private static func find(_ name: String, in entries: [Entry], setting: Bool, whole: Bool, folds: Bool) -> Match {
        let q = name.lowercased()
        let named = entries.filter { $0.id != nil }
        func holds(_ e: Entry) -> Bool {
            e.role == "Image" ? e.label.lowercased() == q : e.role == "Row" ? e.label.lowercased().components(separatedBy: " | ").first == q
                : e.label.isEmpty && textRoles.contains(e.role) && e.text.lowercased().hasPrefix("\(e.role.lowercased()) = \"\(q)\"")
        }
        // Finder's columns can show the same name twice: in the open folder, which comes last, and in one it lies in.
        func deepest(_ list: [Entry]) -> Entry? {
            list.count == 1 ? list[0] : list.allSatisfy({ e in if case .element(let f)? = e.target, e.role == "TextField" { return attrString(f, kAXFilenameAttribute) != nil }; return false }) ? list.last : nil
        }
        if setting {
            let settable = named.filter { $0.enabled && (($0.label.lowercased() == q || $0.also.lowercased() == q) && valueRoles.contains($0.role) || holds($0)) }
            if let hit = settable.first(where: { $0.focused }) ?? deepest(settable) { return .one(hit) }
        }
        func best(_ list: [Entry]) -> [Entry] {
            let controls = list.filter { $0.isControl && $0.role != "Row" && $0.role != "Heading" }
            let usable = controls.filter(\.enabled)
            if !controls.isEmpty { return usable.isEmpty ? controls : usable }
            // A file's icon, not its name repeated in the path along the bottom.
            let pictures = list.filter { $0.role == "Image" }
            return pictures.count == 1 ? pictures : list
        }
        let exact = best(named.filter { $0.label.lowercased() == q || $0.text.lowercased() == q || $0.also.lowercased() == q })
        // The same words can also stand somewhere as plain text, as a file's name does in the path along the bottom. What
        // holds them comes first: the row, or the field without a name of its own.
        // Nor is it a document's tab, which often has the name of what was chosen in it.
        func isTab(_ e: Entry) -> Bool {
            guard e.role == "RadioButton", let at = named.firstIndex(where: { $0.id == e.id }) else { return false }
            return named[..<at].last { !["RadioButton", "Button"].contains($0.role) }?.role == "TabGroup"
        }
        if exact.allSatisfy({ $0.role == "Text" || $0.role == "StaticText" || isTab($0) }) {
            if let hit = deepest(named.filter(holds)) { return .one(hit) }
        }
        // A row is called what its first column says: "Bin" beside a list and "bin | Today | Folder" in it are two of one name.
        let first = { (e: Entry) in e.role == "Row" ? e.label.components(separatedBy: " | ")[0] : e.label }
        let all = exact + (exact.contains { $0.role == "Row" } ? named.filter { r in r.role == "Row" && first(r).lowercased() == q && !exact.contains { $0.id == r.id } } : [])
        if all.count == 1 { return .one(all[0]) }
        // Written exactly like one of them is reason enough to take that one.
        if all.count > 1 { let written = all.filter { first($0) == name }; return written.count == 1 ? .one(written[0]) : .many(all) }
        // A key drawn as "×" is often called "Multiply", and the other way round.
        for names in sameName where names.contains(q) {
            let renamed = best(named.filter { $0.isControl && names.contains($0.label.lowercased()) })
            if renamed.count == 1 { return .one(renamed[0]) }
        }
        // A row is known by any of its columns.
        let rows = named.filter { $0.role == "Row" && $0.label.lowercased().components(separatedBy: " | ").contains(q) }
        if rows.count == 1 { return .one(rows[0]) }
        if whole { return .none }
        let partial = best(named.filter { part(q, of: $0.label.lowercased()) != .none && (!setting || takesValue($0, folds: folds)) })
        return partial.isEmpty ? (rows.first.map { .one($0) } ?? .none) : (partial.count == 1 ? .one(partial[0]) : .many(partial))
    }

    func resolve(_ ref: Ref) throws -> Target {
        let target = try find(ref)
        if case .element(let e) = target, !used.contains(where: { same($0, e) }) { used.append(e) }
        return target
    }
    private func find(_ ref: Ref) throws -> Target {
        switch ref {
        case .point(let p):
            // The last picture was of the whole screen: its pixels are places on the screen.
            if let screen = session.screenPixel {
                let at = CGPoint(x: p.x * screen, y: p.y * screen)
                guard appWindows(pid).contains(where: { $0.bounds.contains(at) }) else { throw CUError("\(ref) in the picture of the whole screen is not on this app: take a screenshot with app set, and use its pixels") }
                return .point(at)
            }
            if mem.shotScale == nil { _ = pixels(pid) }  // the pixels of the picture that would be taken now
            guard let s = mem.shotScale else { return .point(p) }
            // The window may have moved since the picture, or be gone.
            let windows = appWindows(pid)
            guard let origin = windows.first(where: { $0.id == s.window })?.bounds.origin else { throw CUError("the window in the last picture is no longer on screen: take a new screenshot") }
            let at = CGPoint(x: origin.x + p.x * s.perPixel, y: origin.y + p.y * s.perPixel)
            guard windows.contains(where: { $0.bounds.contains(at) }) else { throw CUError("\(ref) is outside the window") }
            return .point(at)
        case .name(let name):
            if name.range(of: #"^[et]\d+(c\d+)?$"#, options: .regularExpression) != nil { return try resolveId(name) }
            return try resolveLabel(name)
        }
    }

    private func resolveId(_ id: String) throws -> Target {
        let parts = id.split(separator: "c")
        guard let entry = mem.targets[String(parts[0])], let target = entry.target else { throw CUError("unknown id \(id): call state again") }
        if parts.count == 2, let c = Int(parts[1]) {
            guard c >= 1, c <= entry.cells.count else { throw CUError("\(parts[0]) has \(entry.cells.count) columns") }
            return .element(entry.cells[c - 1])
        }
        if case .element(let e) = target {
            if !attached(e) {
                // The app rebuilt this part of its UI: find the element that took its place. One of several with that name
                // may be the wrong one, also when it is the only one left.
                func alike(_ s: Snapshot?) -> [Entry] { (s?.entries ?? []).filter { $0.id != nil && $0.role == entry.role && $0.label == entry.label } }
                let were = alike(mem.latest).count, now = read(ReadOptions(words: wordsFor(entry.label))).entries, are = alike(mem.latest)
                if let again = now.first(where: { $0.id == String(parts[0]) }), let t = again.target { return t }
                if !entry.label.isEmpty, were <= 1, are.count == 1, let t = are[0].target { return t }
                throw CUError("\(id) (\(entry.text)) is gone from the screen", .unfound)
            }
        }
        return target
    }

    private var setting = false  // a label is being looked up to be given a value
    private var fromPopup = false   // and that was a drop-down or a menu
    private var afterPress = false  // the step before pressed something, which can bring up more
    private var folding = false  // and that value is on or off, so it may be something that opens and closes

    /// "Water, February": the cell of a table by its row and column.
    private func cell(_ name: String, in entries: [Entry]) -> Target? {
        let q = name.lowercased()
        guard q.contains(", ") else { return nil }
        let hits = entries.flatMap { r in r.columns.enumerated().compactMap { i, c -> AXUIElement? in
            i < r.cells.count && !c.isEmpty && q == (r.label.components(separatedBy: " | ")[0] + ", " + c).lowercased() ? r.cells[i] : nil } }
        return hits.count == 1 ? .element(hits[0]) : nil
    }

    private func resolveLabel(_ name: String) throws -> Target {
        if stale { followNewWindow() }
        if let snap = mem.latest, !snap.long, snap.windows.isEmpty || mem.window.map({ snap.windows.contains(ElementKey($0)) }) ?? true,
           // Plain text is seldom what is meant: look again first, something better may have come since.
           case .one(let hit) = Act.match(name, in: snap.entries, setting: setting, whole: true), !["Text", "StaticText"].contains(hit.role), let t = hit.target {
            if case .element(let e) = t { if stillValid(e, snap) { return t } } else { return t }
        }
        // Not there yet: the previous step may still be opening it.
        var settled = !stale || nothingOpens, looked = false, had = changes(pid)
        let began = CACurrentMediaTime()
        let stop = min(deadline, CACurrentMediaTime() + (stale ? 2.5 : 0.6))
        repeat {
            waitQuiet(pid, atMost: 0.3)
            had = changes(pid)
            let snap = read(ReadOptions(words: wordsFor(name))), entries = snap.entries
            if let one = cell(name, in: entries) { return one }
            // While the step before is still at work, what is called so in part may be there before what is called so in full.
            let quiet = !stale || nothingOpens || CACurrentMediaTime() - max(began, lastChange(pid)) > 0.25 || CACurrentMediaTime() - began > 1.2
            // {click:"Size"}, {click:"No"}: the menu that has it may be on its way, and "Notes" was there all along.
            let early = afterPress && (setting || fromPopup) && CACurrentMediaTime() - began < 1.2
            switch Act.match(name, in: entries, setting: setting, whole: !quiet || snap.searchCut, folds: folding) {
            case .one(let hit):
                let inPart = hit.label.lowercased() != name.lowercased() && Act.part(name.lowercased(), of: hit.label.lowercased()) != .none
                // {click:"Add Pearl"}, {set:"Pearl"}: the box "Pearl of mine" was there all along, and the one that is meant may take its time.
                if inPart, early, let id = hit.id, start[id] != nil { break }
                if inPart, setting || Act.part(name.lowercased(), of: hit.label.lowercased()) == .piece { notes.append("nothing here is called \"\(name)\"; took \"\(clip(hit.label, 60))\"") }
                return hit.target!
            case .many(let all):
                if let one = oneSpot(all) { return one }
                if early, all.allSatisfy({ $0.label.lowercased() != name.lowercased() }) { break }
                throw CUError("\"\(name)\" fits \(all.count) things, use the id of the one you mean: " + choices(all), .several)
            case .none: break
            }
            // Nothing is on its way, and a table goes on out of view: no need to wait for what is most likely in there.
            // After another step only once the app has been quiet for a while, or it would be looked for in what is just going away.
            if settled || !looked && CACurrentMediaTime() - began > 0.7 && lastChange(pid) < CACurrentMediaTime() - 0.4 { settled = false; looked = true; if let row = farRow(name) ?? farCell(name) { return row } }
            awaitChange(pid, after: had, atMost: 0.05)
        } while CACurrentMediaTime() < stop
        if let far = farCell(name) { return far }  // the table itself may only have come up since
        // Drawn without an accessibility element, or scrolled out of view in a long table. Reading the picture takes a
        // quarter of a second, looking through a long table several, so the picture goes first.
        var hint = ""
        do {
            // A closed drop-down shows what is chosen in it, and to press that only opens it.
            if case .one(let spot) = Act.match(name, in: try ocr(pid)), let t = spot.target, case .point(let p) = t, top(at: p).map({ roleOf($0) != "PopUpButton" }) ?? true {
                notes.append("\"\(name)\" found by reading the picture")
                return t
            }
        } catch { hint = " (\(error))" }
        let most = max(1, min(10, deadline - CACurrentMediaTime() - 3))
        let last = read(ReadOptions(search: name, first: true, searchLimit: most, budget: most + 2))
        switch Act.match(name, in: last.entries, setting: setting, whole: last.searchCut, folds: folding) {
        case .one(let hit): if let t = hit.target { return t }
        case .many(let all): throw CUError("\"\(name)\" fits \(all.count) things or more, use the id of the one you mean: " + choices(all), .several)
        case .none: if last.searchCut { throw CUError("nothing here is called exactly \"\(name)\", and it is a part of more than are read: use the whole name of the one you mean", .unfound) }
        }
        if hasMenu(pid, name) {
            throw CUError("\"\(name)\" is a menu of the app: use {menu:\"\(name) > ...\"} in one step; state with menu:\"\(name)\" lists what is in it")
        }
        // The search above may have run out of time.
        let short = mem.latest?.entries.first { $0.text.hasPrefix("# window note: looked through") }.map { " (" + $0.text.dropFirst("# window note: ".count) + ")" } ?? ""
        let near = read().entries.filter { $0.id != nil && $0.isControl && !$0.label.isEmpty }.prefix(40).map { "\($0.id!) \($0.label.prefix(30))" }
        throw CUError("nothing labelled \"\(name)\" on screen\(short). Controls here: " + near.joined(separator: ", ") + hint, .unfound)
    }

    /// A table or list has more in it than is in view.
    private var goesOn: Bool { mem.latest?.entries.contains { $0.text.hasPrefix("# rows ") || $0.text.hasPrefix("# showing ") } ?? false }

    /// The row out of view that is called exactly this, if a quick look finds it.
    private func farRow(_ name: String) -> Target? {
        guard goesOn else { return nil }
        let q = name.lowercased()
        return read(ReadOptions(search: name, first: true, searchLimit: 0.25, budget: 1.25)).entries.first {
            let label = $0.label.lowercased(); return $0.role == "Row" && $0.id != nil && (label == q || label.components(separatedBy: " | ")[0] == q)
        }?.target
    }

    /// "Water, February" in a row out of view: the row is brought into view, and has its cells then.
    private func farCell(_ name: String) -> Target? {
        guard goesOn, let comma = name.range(of: ", ", options: .backwards) else { return nil }
        let row = String(name[..<comma.lowerBound]).lowercased(), column = String(name[comma.upperBound...]).lowercased()
        let columns = { (e: Entry) in !e.columns.isEmpty ? e.columns : !e.headings.isEmpty ? e.headings : e.label.components(separatedBy: " | ") }
        guard let at = current().entries.lazy.filter({ $0.role == "Row" }).compactMap({ columns($0).firstIndex { $0.lowercased() == column } }).first else { return nil }
        let isIt = { (e: Entry) in e.role == "Row" && e.label.lowercased().components(separatedBy: " | ")[0] == row }
        guard let far = read(ReadOptions(search: String(name[..<comma.lowerBound]), searchLimit: 0.25, budget: 1.25)).entries.first(where: isIt), case .element(let e)? = far.target else { return nil }
        for x in [e] + attrList(e, kAXChildrenAttribute).suffix(1) + attrList(e, kAXChildrenAttribute).suffix(1).flatMap({ attrList($0, kAXChildrenAttribute) }) where perform(x, "AXScrollToVisible") { break }
        syncEvents()
        waitQuiet(pid, atMost: 0.4)
        guard let there = read().entries.first(where: isIt) else { return nil }
        return at < there.cells.count ? .element(there.cells[at]) : nil
    }

    /// A link and the words in it, both of the same name: whichever is pressed, it is the same press.
    private func oneSpot(_ all: [Entry]) -> Target? {
        let places = all.map { e -> CGRect? in if case .element(let x)? = e.target { return frame(x) }; return nil }
        guard let big = places.compactMap({ $0 }).max(by: { $0.width * $0.height < $1.width * $1.height }), big.width > 0,
              places.allSatisfy({ $0.map { $0.width > 0 && big.insetBy(dx: -2, dy: -2).contains($0) } ?? false }),
              places.allSatisfy({ abs($0!.midX - big.midX) < 3 && abs($0!.midY - big.midY) < 3 || Set(all.map(\.role)).count > 1 }) else { return nil }
        return all[0].target
    }

    /// What several things of one name are next to, which is how a person tells them apart.
    private func choices(_ all: [Entry]) -> String {
        let entries = mem.latest?.entries ?? []
        return all.prefix(8).map { e in
            guard Set(all.map(\.label)).count == 1, let i = entries.firstIndex(where: { $0.id == e.id }) else { return e.line }
            let before = entries[..<i].last { $0.id != nil && !$0.label.isEmpty && $0.label != e.label }
            return e.line + (before.map { " (after \"\(clip($0.label, 40))\")" } ?? "")
        }.joined(separator: "; ") + (all.count > 8 ? " and \(all.count - 8) more" : "")
    }

    private func element(_ ref: Ref) throws -> AXUIElement {
        guard case .element(let e) = try resolve(ref) else { throw CUError("\(ref) is a spot on screen, not an element: click it instead") }
        return e
    }

    /// A clickable screen point for a target, scrolled into view first.
    /// `pointer`: for the real pointer, which presses whatever window is on top there.
    private func point(_ target: Target, pointer: Bool = false, click: Bool = false) throws -> CGPoint {
        switch target {
        case .point(let p): return p
        case .element(let e):
            let window = topWindow(attrElement(e, kAXWindowAttribute)).flatMap(frame), was = frame(e)
            let inView = { (f: CGRect?) in f.map { f in window.map { $0.contains(CGPoint(x: f.midX, y: f.midY)) } ?? true } ?? false }
            if actions(e).contains("AXScrollToVisible"), perform(e, "AXScrollToVisible"), !inView(was) { _ = settledFor(0.6) { inView(frame(e)) } }
            // A click goes to a place, not to a thing. So it has to be there, and stay, or whatever scrolls by gets it.
            var f = frame(e), other: AXUIElement?
            let sure = settledFor(1.2) {
                if !inView(was) || other != nil { nap(0.05) }
                let now = frame(e)
                defer { f = now }
                guard now == f, let now else { return false }
                other = top(at: CGPoint(x: now.midX, y: now.midY)).flatMap { hit in
                    guard presses.contains(roleOf(hit)) || textRoles.contains(roleOf(hit)), pointer || !apart(hit, e) else { return nil }
                    return isIn(hit, e) || isIn(e, hit) || nameOf(hit) == nameOf(e) ? nil : hit
                }
                return other == nil
            }
            guard let f, f.width > 0, f.height > 0 else { throw CUError(gone, .unfound) }
            if !sure { throw CUError(other.map { "\"\(clip(nameOf($0), 40))\" lies over the place to click; nothing was pressed" } ?? "it keeps moving; nothing was pressed") }
            let p = click && roleOf(e) == "Row" && isWeb(e) ? try rowPoint(e, f) : CGPoint(x: f.midX, y: f.midY)
            if guarded { for b in try at(p) where !isIn(b, e) && !isIn(e, b) && (pointer || !apart(b, e)) { try askAbout(b) } }
            return p
        }
    }

    /// A click on the row must not press a button in it, even when what the app gives for the spot is the text of the button.
    private func rowPoint(_ row: AXUIElement, _ f: CGRect) throws -> CGPoint {
        func belongs(_ hit: AXUIElement) -> Bool {
            var e = hit
            for _ in 0..<16 {
                if same(e, row) { return true }
                guard ["StaticText", "Image", "Group", "Cell", "Heading"].contains(roleOf(e)),
                      let up = attrElement(e, kAXParentAttribute) else { return false }
                e = up
            }
            return false
        }
        // A parked window may not answer a hit test. Then go by the places of the controls in the row.
        var places: [CGRect] = [], left = 100
        func read(_ e: AXUIElement) -> Bool {
            guard let kids = attr(e, kAXChildrenAttribute) as? [AXUIElement] else { return false }
            for child in kids {
                left -= 1
                guard left >= 0 else { return false }
                switch roleOf(child) {
                case "StaticText", "Image": break
                case "Group", "Cell", "Heading": if !read(child) { return false }
                default:
                    guard let place = frame(child) else { return false }
                    places.append(place.insetBy(dx: -1, dy: -1))
                }
            }
            return true
        }
        var checked = false
        for x in [0.5, 0.15, 0.85, 0.03, 0.97] {
            let p = CGPoint(x: f.minX + x * f.width, y: f.midY)
            if let hit = top(at: p) {
                if belongs(hit) { return p }
            } else {
                if !checked { guard read(row) else { break }; checked = true }
                if !places.contains(where: { $0.contains(p) }), frame(row) == f { return p }
            }
        }
        throw CUError("cannot find a place to click the row clear of its controls; nothing was pressed")
    }

    /// Before a step that could close the document: has the app noted that it changed? The title bar shows it ("Edited" appears in
    /// it, or the dot in the close button). One that said so already, or never does, is given a moment.
    private func letItNote(before step: Step) {
        // Every app takes note of what was written only once it is done with it.
        guard let (w, looks, at) = mem.wrote else { return nap(mem.wroteAt + 0.03 - CACurrentMediaTime()) }
        mem.wrote = nil
        var limit = 0.12, closes = false
        switch step {
        case .quit: limit = 1; closes = true
        case .menu(let path): limit = 0.3; closes = ["close", "quit"].contains { path.lowercased().contains($0) }
        case .click(let ref, _, _, _, _): limit = 0.3; if case .name(let id) = ref, case .element(let e)? = mem.targets[id]?.target { closes = attrString(e, kAXSubroleAttribute) == kAXCloseButtonSubrole }
        case .key(let k, _): if k.split(separator: " ").contains(where: { let (flags, key) = parseCombo(String($0)); return flags.contains(.maskCommand) && ["w", "q"].contains(key) }) { limit = 1; closes = true } else if attrElement(w, kAXCloseButtonAttribute).map({ attrBool($0, kAXEditedAttribute) }) == true { return }
        default: break
        }
        // A window without a document never says so, and has nothing to lose: once is enough to find out.
        if !closes, same(mem.saysNothing, w), attr(w, kAXDocumentAttribute) == nil { return }
        var watched = false
        while CACurrentMediaTime() < at + limit { if titleBar(w) != looks { return }; watched = true; nap(0.005) }
        // One that said "edited" all along has nothing new to say, which is something else.
        if limit >= 0.3, watched, !looks.hasSuffix("true"), !looks.contains("Edited"), titleBar(w) == looks { mem.saysNothing = w }
    }
    private func titleBar(_ w: AXUIElement) -> String {
        let edited = attrElement(w, kAXCloseButtonAttribute).map { attrBool($0, kAXEditedAttribute) } ?? false
        return attrList(w, kAXChildrenAttribute).filter { ["MenuButton", "StaticText", "Button"].contains(roleOf($0)) }.map { attrString($0, kAXTitleAttribute) ?? "" }.joined(separator: "|") + "\(edited)"
    }

    /// Has the panel that `e` is in, a sheet or a window of its own, taken its press? It is gone then, or asks something back
    /// ("already exists"). Not by asking the button: that goes on answering after its panel has closed.
    private func answered(_ e: AXUIElement) -> () -> Bool {
        var panel: AXUIElement? = e
        for _ in 0..<60 { guard let p = panel, !["Sheet", "Window"].contains(roleOf(p)) else { break }; panel = attrElement(p, kAXParentAttribute) }
        let before = Set(places().map(ElementKey.init))
        return { let now = self.places(); return !now.contains { same($0, panel) } || now.contains { !before.contains(ElementKey($0)) } }
    }

    /// The button that ends a system Save or Open panel is often off while its app is behind. It goes by the panel's own window,
    /// which belongs to another process: with the keys there, and kept there, it comes on. One that is on already is pressed as it is.
    private func pressInPanel(_ e: AXUIElement, within seconds: Double) throws -> Bool {
        let start = CACurrentMediaTime(), done = answered(e)
        var given = false
        while CACurrentMediaTime() - start < seconds {
            if (attr(e, kAXEnabledAttribute) as? Bool) == true {
                try askAbout(e)
                _ = perform(e, kAXPressAction)
                if settledFor(0.5, done) { return true }
            }
            if !given, let to = foreignOwner(e, pid) { focus.release(); focus.move(to.pid, to.window); given = true }
            usleep(2000)
        }
        return done()
    }

    private func setPlace(_ w: AXUIElement, _ p: CGPoint) { var p = p; _ = setAttr(w, kAXPositionAttribute, AXValueCreate(.cgPoint, &p)!) }

    /// The real pointer touches whatever lies on top, and a question of macOS itself stays there until the user answers it. What the
    /// system carries is dropped on what lies on top as well, from behind too: into the user's own window, if that is there. So the
    /// window goes out from under it for the time of the drag. Answers with the window that was moved and its place.
    private func uncover(_ from: inout CGPoint, _ to: inout CGPoint, _ start: Target, _ end: Target) throws -> (AXUIElement, CGPoint)? {
        let owners = covering(from, to, start)
        guard !owners.isEmpty else { return nil }
        let window = { (t: Target) -> AXUIElement? in if case .element(let e) = t { return topWindow(attrElement(e, kAXWindowAttribute)) }; return self.mem.window }
        guard let w = window(start), same(w, window(end)), let place = frame(w), let way = wayOut([from, to], place, from: owners, except: windowID(w)) else { return nil }
        setPlace(w, CGPoint(x: place.minX + way.dx, y: place.minY + way.dy))
        guard settledFor(0.6, { appWindows(pid).first { $0.id == windowID(w) }.map { abs($0.bounds.minX - place.minX - way.dx) < 2 && abs($0.bounds.minY - place.minY - way.dy) < 2 } ?? false }) else { setPlace(w, place.origin); return nil }
        from = CGPoint(x: from.x + way.dx, y: from.y + way.dy); to = CGPoint(x: to.x + way.dx, y: to.y + way.dy)
        return (w, place.origin)
    }

    private func covering(_ from: CGPoint, _ to: CGPoint, _ start: Target) -> Set<pid_t> {
        let own = session.asked ? nil : ground(of: start, at: from)?.id
        return Set([from, to].compactMap { cover(at: $0, pid, own) })
    }

    /// What to take hold of, and to drop on: the middle of a row is mostly empty. Dragging from there chooses rows, and what is
    /// dropped there lands beside the row and not in it.
    private func grip(_ t: Target) -> Target {
        guard case .element(let row) = t, roleOf(row) == "Row", let place = frame(row) else { return t }
        func first(_ e: AXUIElement, _ depth: Int) -> AXUIElement? {
            attrList(e, kAXChildrenAttribute).prefix(6).lazy.compactMap { kid in
                if ["StaticText", "TextField", "Image"].contains(roleOf(kid)), let f = frame(kid), f.width > 0, place.contains(CGPoint(x: f.midX, y: f.midY)) { return kid }
                return depth > 0 ? first(kid, depth - 1) : nil
            }.first
        }
        return first(row, 3).map { .element($0) } ?? t
    }

    // MARK: Asking first

    // Every press goes past here right before it is made: a click each time it is repeated, and keys by what they would press
    // now. Where it cannot be known what a key presses, everything it could be counts.

    private var unsure = false  // the field that was clicked last did not say that it has the caret
    private var guarded: Bool { session.host?.stopBefore != nil }

    /// Stops before a press that the program behind this agent wants a yes for, by all that one control is called now.
    private func ask(_ labels: [String]) throws {
        guard guarded, let l = session.host?.minds(labels) else { return }
        throw NeedsYes(label: l)
    }

    /// What is on screen, or nothing is pressed: a button that was not read cannot be asked about.
    private func seen() throws -> [Entry] {
        let snap = read(ReadOptions(controls: true))
        guard !snap.unanswered, !snap.partial, !snap.cut, !snap.unreadablePage else { throw CUError(snap.unanswered ? "the app answers too slowly to tell what this would press; nothing was pressed. Wait and try again" : "this window has more in it than is read, so what this would press cannot be told; nothing was pressed. Click the button itself") }
        return snap.entries
    }

    /// The press before this one may just be renaming the button.
    private func calm() {
        session.host?.nextPress()
        syncEvents()
        waitQuiet(pid, atMost: 0.3)
    }

    /// All the names a control goes by, with the words inside it if it has none itself.
    private func names(_ e: AXUIElement) -> [String] {
        var all = [kAXTitleAttribute, kAXDescriptionAttribute, kAXHelpAttribute].compactMap { attrString(e, $0) }
        if let t = attrElement(e, kAXTitleUIElementAttribute) { all.append(nameOf(t)) }
        if roleOf(e) == "StaticText" { all.append(attrString(e, kAXValueAttribute) ?? "") }
        if all.allSatisfy(\.isEmpty) {
            func words(_ n: AXUIElement, _ depth: Int) -> [String] { attrList(n, kAXChildrenAttribute).prefix(8).flatMap { [nameOf($0)] + (depth > 0 ? words($0, depth - 1) : []) } }
            all += words(e, 2)
            if let seen = mem.latest?.entries.first(where: { if case .element(let x)? = $0.target { return same(x, e) }; return false }) { all.append(seen.label) }
        }
        // Delete > All Messages: a command goes by the name of the menu inside a menu too.
        var node = roleOf(e) == "MenuItem" ? attrElement(e, kAXParentAttribute) : nil
        for _ in 0..<8 { guard let n = node, ["Menu", "MenuItem"].contains(roleOf(n)) else { break }; if roleOf(n) == "MenuItem" { all.append(nameOf(n)) }; node = attrElement(n, kAXParentAttribute) }
        return all.filter { !$0.isEmpty }
    }

    /// The button that takes a press on `e`: itself, or what it lies in.
    private func pressed(_ e: AXUIElement) -> AXUIElement? {
        var node: AXUIElement? = e
        for _ in 0..<5 {
            guard let n = node, !["Window", "Sheet", "WebArea", "Application", "Row", "Table", "Outline"].contains(roleOf(n)) else { return nil }
            if presses.contains(roleOf(n)) { return n }
            node = attrElement(n, kAXParentAttribute)
        }
        return nil
    }

    /// The window a click at `p` is for. Two windows of one app can lie over each other, and the one on top there may be another
    /// agent's, or the user's: something is clicked in the window it is in, and a bare spot is one in this agent's window.
    private func ground(of t: Target, at p: CGPoint) -> AppWindow? {
        let all = appWindows(pid).filter { $0.bounds.contains(p) }
        if case .element(let e) = t { let id = windowID(e); return all.first { $0.id == id } ?? all.first }
        guard let own = mem.window.map({ windowID($0) }), own != 0 else { return all.first }
        let others = windowList(appElement(pid)).filter { attrString($0, kAXSubroleAttribute) == "AXStandardWindow" && !attrBool($0, kAXModalAttribute) }.map { windowID($0) }
        return all.first { $0.id == own || !others.contains($0.id) }
    }

    /// In two windows, as far as can be told. A sheet is a window of its own.
    private func apart(_ a: AXUIElement, _ b: AXUIElement) -> Bool { let x = windowID(a), y = windowID(b); return x != 0 && y != 0 && x != y }

    private func menuNext() throws { try beforeMenu(pid); keysReady(); mem.fading = nil; menuAsked = true }

    private func press(_ t: Target, right: Bool = false, count: Int = 1, flags: CGEventFlags = []) throws {
        let p = try point(t, click: true)
        clickAt(p, pid, ground(of: t, at: p), right: right, count: count, flags: flags)
    }

    private func top(at p: CGPoint) -> AXUIElement? {
        var hit: AXUIElement?
        AXUIElementCopyElementAtPosition(appElement(pid), Float(p.x), Float(p.y), &hit)
        return hit
    }

    private func at(_ p: CGPoint) throws -> [AXUIElement] {
        let hit = top(at: p)
        // An app does not say what is at a spot while Stage Manager has it parked: go by where its buttons are.
        return try [hit].compactMap { $0 } + seen().compactMap { b in
            guard presses.contains(b.role), case .element(let e)? = b.target, frame(e)?.contains(p) == true else { return nil }
            return e
        }
    }

    private func askBeforePressing(_ t: Target, _ ref: Ref, dropping: Bool = false) throws {
        guard guarded else { return }
        calm()
        switch t {
        case .point(let p):
            if case .name(let said) = ref { try ask([mem.targets[said]?.label ?? said]) }  // words read from the picture
            for e in try at(p) { try askAbout(e) }
        case .element(let e):
            if dropping { try ask(names(e)) }
            try askAbout(e)
            // What cannot be pressed by itself gets a click, which goes to whatever lies over it.
            if !textRoles.contains(roleOf(e)), !actions(e).contains(kAXPressAction), let p = try? point(t, click: true), let over = top(at: p), !same(over, e), same(attrElement(over, kAXWindowAttribute), attrElement(e, kAXWindowAttribute)) { try askAbout(over) }
        }
    }

    /// A row, a file or a field is only chosen by a press; anything else may do something.
    private func askAbout(_ e: AXUIElement) throws {
        let role = roleOf(e)
        if let b = pressed(e) { return try ask(names(b) + (same(b, e) ? [] : names(e))) }
        // A choice in a list of commands on a page: pressing it does it. In an app's own list it only becomes the chosen one.
        if ["Row", "Cell", "ListItem"].contains(role), isWeb(e), actions(e).contains(kAXPressAction) { try ask(names(e)) }
        if textRoles.contains(role) || attrString(e, kAXFilenameAttribute) != nil { return }
        if !["Row", "Cell", "Window", "Sheet", "WebArea", "Application", "ScrollArea", "Table", "Outline", "List", "Browser", "SplitGroup", "TabGroup"].contains(role) { try ask(names(e)) }
    }

    private func askAboutAll(_ roles: Set<String>, in entries: [Entry]) throws {
        for b in entries where roles.contains(b.role) { if case .element(let e)? = b.target { try ask([b.label] + names(e)) } else { try ask([b.label]) } }
    }

    /// `naming`: Return only ends the editing of a name in a list.
    private func askBeforeKey(_ combo: String, naming: Bool = false) throws {
        guard guarded else { return }
        calm()
        let (flags, key) = parseCombo(combo)
        let isReturn = ["return", "enter"].contains(key), commands = !flags.isDisjoint(with: [.maskCommand, .maskControl])
        for item in menuItems(for: combo, pid) { try ask(names(item)) }
        let focused = focusedElement(pid), role = focused.map(roleOf) ?? ""
        let windows = [mem.window, attrElement(appElement(pid), kAXFocusedWindowAttribute)].compactMap { $0 }
        let all = windows + windows.flatMap { attrList($0, kAXChildrenAttribute).filter { roleOf($0) == "Sheet" } }
        let dialog = all.contains { roleOf($0) == "Sheet" || attrBool($0, kAXModalAttribute) || attrString($0, kAXSubroleAttribute) == "AXDialog" }
        if ["escape", "esc"].contains(key) { for w in all { if let b = attrElement(w, kAXCancelButtonAttribute) { try ask(names(b)) } } }
        guard isReturn || key == "space" || commands && dialog else { return }

        let entries = try seen()
        // Where the keys go is not known, so neither is what they would press.
        if unsure { for x in entries where x.id != nil && x.role != "Text" { try ask([x.label]) } }
        // An open menu or drop-down takes the key first, for the item that is lit up in it.
        let items = entries.filter { $0.role == "MenuItem" }
        if !items.isEmpty, isReturn || key == "space" {
            let lit = items.filter(\.selected), web = items.contains { if case .element(let e)? = $0.target { return isWeb(e) }; return false }
            try askAboutAll(["MenuItem"], in: lit.isEmpty || web ? items : lit)
        }
        // Space, and Return on a web page, press what has the keys.
        if let focused, !textRoles.contains(role) { try askAbout(focused) } else if focused == nil, key == "space" { try askAboutAll(presses, in: entries) }
        // While a page's list of commands is searched, the keys stay in the text and Return does what is lit up in the list.
        if let focused, isReturn || !textRoles.contains(role), isWeb(focused) {
            for x in entries where x.selected && !["Tab", "RadioButton"].contains(x.role) && !textRoles.contains(x.role) { if case .element(let e)? = x.target, isWeb(e) { try ask([x.label] + names(e)) } }
        }
        if key == "space" { return }
        // A button can have a shortcut of its own, and does not say so.
        if commands { return try askAboutAll(presses, in: entries) }
        let lit = all.compactMap { attrElement($0, kAXDefaultButtonAttribute) }
        for b in lit { try ask(names(b)) }
        guard lit.isEmpty, role != "TextArea" else { return }
        // Many dialogs do not say which button Return presses, and a form on a page sends itself off.
        let search = role == "SearchField" || focused.flatMap { attrString($0, kAXSubroleAttribute) } == "AXSearchField"
        if dialog || !naming && !search && !["Outline", "Table", "List", "Row", "Cell", "Browser", "Image"].contains(role) { try askAboutAll(["Button"], in: entries) }
    }

    /// Type text in which a line end, a tab or a space could press something: those one at a time, each looked at first.
    private func typeGuarded(_ s: String) throws {
        let keys = focus.reaches(pid)
        guard guarded else { return typeText(s, pid, keys: keys) }
        func inText() -> String? { focusedElement(pid).map(roleOf).flatMap { textRoles.contains($0) ? $0 : nil } }
        var place = inText(), run = "", asked = false
        for ch in s {
            guard let key = keyOf(ch), !(key == "space" && place != nil), !(place == "TextArea" && (key == "return" && asked || key == "tab" && !isChromium(pid))) else { run.append(ch); continue }
            if place == "TextArea", key == "return" { try askBeforeKey(key); asked = true; run.append(ch); continue }
            if !run.isEmpty { typeText(run, pid, keys: keys); run = "" }
            try askBeforeKey(key)
            typeKeys(String(ch), pid)
            calm()
            place = inText(); asked = false
        }
        if !run.isEmpty { typeText(run, pid, keys: keys) }
    }
    /// The same for a field that is typed over because it cannot be written to.
    /// `softly`: a new line with shift held, since Return alone sends the message in many a chat.
    private func typeOver(_ s: String, softly: Bool = false) throws {
        listClosed()
        if softly { for (i, line) in s.split(separator: "\n", omittingEmptySubsequences: false).enumerated() { if i > 0 { try pressKey("shift+return", pid, keys: true) }; if !line.isEmpty { typeKeys(String(line), pid) } }; return }
        if guarded, s.contains(where: { $0.isNewline || $0 == "\t" }) { try typeGuarded(s) } else { typeKeys(s, pid) }
    }

    // MARK: Doing things

    /// Many pages draw a part of themselves anew after every press. The browser still shows the old button for a moment, takes
    /// another press on it, and nobody ever hears of that one.
    /// `again`: the same thing is pressed once more, which nearly always showed something the first time. A page that is busy just
    /// then takes longer.
    private func letPageAnswer(again: Bool = false) {
        let box = pressedBox; pressedBox = nil
        guard let pressed = pressedOnPage else { return }
        pressedOnPage = nil
        guard CACurrentMediaTime() - pressed < 0.5 else { return }
        // A click into a box is answered once the caret is there: many a page has nothing more to say to it.
        _ = settledFor(again ? 1 : 0.1) { lastChange(pid) > pressed || !again && box.map(hasCaret) ?? false }
        waitQuiet(pid, atMost: 0.15)
        stale = true
    }

    /// One rule for every step. One that names a state ("Country is Japan") and not a deed can be done again without harm: before it is
    /// called a failure, it is done again from the start, with everything looked up anew, once the app has come to rest. A press is a
    /// deed, and only repeated if nothing was there to press yet.
    func carryOut(_ step: Step) throws {
        if !step.isWait, !step.worksWithoutApp, !hasQuit(app), !answers(pid, within: 5), !hasQuit(app) {
            throw CUError("\(app.localizedName ?? "the app") is not answering: it is busy or has frozen. This step was not begun; look again in a while")
        }
        let popup = mem.popup, began = CACurrentMediaTime()
        fromPopup = popup != nil
        if !step.isWait { mem.popup = nil }
        for turn in 0... {
            let said = notes.count
            do { return try run(step) } catch let miss as CUError where miss.miss != .final && turn < 2 && CACurrentMediaTime() - began < 5 {
                // An option of a list that the step before opened: the list has closed again, or was slow to say what is in it.
                if case .click(.name(let name), false, 1, _, let mods) = step, mods.isEmpty, let popup {
                    for _ in 0..<2 {
                        let now = successor(popup)
                        guard attached(now) else { break }
                        do { try choose(now, name); return notes.removeSubrange(said...) } catch let other as CUError where other.miss == .unopened { waitQuiet(pid, atMost: 0.6) } catch let other as CUError where other.miss == .several { break }
                    }
                }
                var state = false
                if case .set = step { state = true }
                guard (miss.miss == .effect || miss.miss == .unopened) && state || miss.miss == .unfound && turn == 0 && CACurrentMediaTime() - began < 3.5 && comingUp(since: began) else { throw miss }
                notes.removeSubrange(said...)
                syncEvents()
                waitQuiet(pid, atMost: 0.6)
                stale = true
            }
        }
    }
    /// The app is still busy with what it shows, or a page has nothing in it yet.
    private func comingUp(since: CFTimeInterval) -> Bool {
        if lastChange(pid) > since - 1 { return true }
        let there = current().entries
        guard let page = there.firstIndex(where: { $0.role == "WebArea" }) else { return !there.contains { $0.isControl && $0.role != "Button" } }
        return !there[page...].dropFirst().contains { $0.isControl }
    }

    func run(_ step: Step) throws {
        guard CACurrentMediaTime() < deadline else { throw CUError("out of time (\(Int(actBudget)) s per act)") }
        guard !session.isCancelled else { throw CUError("stopped") }
        if hasQuit(app), !step.worksWithoutApp { throw CUError("\(app.localizedName ?? "the app") has quit") }
        // {click:"File > Export…"} is a menu command, unless something on screen is called that.
        if case .click(.name(let name), false, 1, _, let mods) = step, mods.isEmpty, name.contains(">"), mem.targets[name] == nil,
           hasMenu(pid, String(name.split(separator: ">").first ?? "")), case .none = Act.match(name, in: current().entries) { return try run(.menu(name)) }
        var again = false
        if case .click(let ref, _, _, _, _) = step { again = "\(ref)" == pressedLast; pressedLast = "\(ref)" } else { pressedLast = nil }
        if !step.isWait { letPageAnswer(again: again) }
        switch step { case .key, .type(_, into: nil): try awaitQuestion(); case .waitFor, .wait: break; default: question = nil }
        if !step.isWait { menuAsked = false; try enter(key: step.needsKeyWindow); placesBefore = Set(places().map(ElementKey.init)) } else if question == nil, !holdsMenu() { leave() }
        var onText = false  // aimed at a text, which opens nothing
        nothingOpens = waited
        if case .click(_, _, _, _, let mods) = step, !mods.isDisjoint(with: [.maskCommand, .maskShift]) { nothingOpens = true }  // one more of the list that is there
        waited = step.isWait
        defer {
            switch step { case .click, .key, .menu: afterPress = true; case .wait, .waitFor: break; default: afterPress = false }
        }
        defer { syncEvents(); if step.changesUI { stale = true }; if !step.isWait { acted = true }; if !onText && !step.staysInWindow { mayOpen = true } }
        let opened = opener
        opener = nil
        switch step {
        case .key(let k, _): commanded = parseCombo(k).flags.contains(.maskCommand) && !["cmd+c", "cmd+s", "cmd+a"].contains(k.lowercased())
        case .menu: commanded = true
        case .wait: break
        default: commanded = false
        }
        // It looks for itself whether the value is there.
        switch step { case .set, .replace: confirmed = !pressedAny; case .waitFor, .expect, .wait: break; default: confirmed = false; pressedAny = true }
        if case .click = step {} else if !step.isWait { mem.list = nil; mem.menu = nil }
        switch step { case .key, .type(_, into: nil), .wait, .waitFor, .expect: break; default: clickedInto = nil }
        if let opened, case .set(let ref, _) = step, case .name(let name) = ref {
            // A new folder's name box is about to take the keys meant for this item, which may not even be listed yet.
            var known = mem.targets[name]
            if known == nil, case .one(let e) = Act.match(name, in: current().entries, setting: true) { known = e }
            if known.map({ ["Row", "Image", "TextField", "RadioButton", "Text"].contains($0.role) }) ?? true { try awaitField(opened, quietly: true) }
        }
        if step.mayOnlyShowInPixels && lookBefore == nil { lookBefore = thumbnail(pid) }
        switch step { case .click, .key, .menu, .quit, .window, .app: letItNote(before: step); default: break }
        let opens = { () -> Bool in switch step { case .click, .key, .menu: return true; case .type(let t, _): return t.contains(where: \.isNewline); default: return false } }()
        let link = { if opens, let url = self.app.bundleURL { frontGuard.mayOpenOthers(url) } }
        link(); defer { link() }
        var written: (window: AXUIElement, looks: String)?
        switch step { case .type, .set, .replace: if let w = mem.window ?? attrElement(appElement(pid), kAXFocusedWindowAttribute) { written = (w, titleBar(w)) }; default: break }
        defer { if let (w, looks) = written, let f = focusedElement(pid), roleOf(f) == "TextArea", !isWeb(f) { mem.wrote = (w, looks, CACurrentMediaTime()) } }
        switch step {
        case .click(let ref, let right, let count, let times, let mods):
            if !right, count == 1, mods.isEmpty, let list = mem.list, let option = option(ref, of: list.options) { calm(); try ask([option]); mem.list = nil
                var item: AXUIElement?
                if case .name(let id) = ref, case .element(let e)? = mem.targets[id]?.target { item = e }
                defer { pressedOnPage = CACurrentMediaTime(); pressedBox = nil }
                return try pick(option, from: list.of, item: item)
            }
            if let menu = mem.menu {
                mem.menu = nil
                // Another program's menu, or a window that came up, closes the one that a step before opened.
                if !right, count == 1, mods.isEmpty, let option = option(ref, of: menu.options), attached(menu.of), openMenu(of: menu.of) == nil { calm(); return try choose(menu.of, option) }
            }
            var t = try resolve(ref), onPage = false
            if case .element(let e) = t {
                onPage = isWeb(e)
                // A list that was slow to open: its options are there all the same, and one pressed just like that shows without the page being told.
                if !right, count == 1, times == 1, mods.isEmpty, onPage, isChromium(pid), roleOf(e) == "MenuItem", let list = dropDown(around: e) { calm(); try ask([nameOf(e)]); defer { pressedOnPage = CACurrentMediaTime(); pressedBox = nil }; return try pick(nameOf(e), from: list, item: e) }
            }
            defer { if onPage { pressedOnPage = CACurrentMediaTime(); if onText, case .element(let e) = t { pressedBox = e } else { pressedBox = nil } } }
            if case .element(let e) = t { workIn(e); onText = !right && count == 1 && textRoles.contains(roleOf(e)) && attrString(e, kAXFilenameAttribute) == nil }
            for i in 0..<times {
                if i > 0 {
                    syncEvents()
                    if case .element(let e) = t { if onPage { pressedOnPage = CACurrentMediaTime(); letPageAnswer(again: true) }; if !attached(e) { stale = true; t = try resolve(ref) } }
                }
                guard guarded, !right else { try click(t, right: right, count: count, mods: mods); continue }  // a right click only opens a menu
                try askBeforePressing(t, ref)
                var button: AXUIElement?
                switch t { case .element(let e): button = pressed(e); case .point(let p): if count > 1 { button = try at(p).lazy.compactMap(pressed).first } }
                // A double click on a button is two presses, and the first can change what the second one does.
                guard count > 1, let button else { try click(t, right: false, count: count, mods: mods); continue }
                for n in 0..<count { if n > 0 { try askBeforePressing(t, ref); if frame(button) == nil { break } }; try click(t, right: false, count: 1, mods: mods) }
            }
            if onText, mods.isEmpty, case .element(let e) = t, isEditable(e), hasCaret(e) { clickedInto = (e, false) }
            if !right, case .element(let e) = t, roleOf(e) == "PopUpButton", isWeb(e), !["", nameOf(e)].contains(text(attr(e, kAXValueAttribute))) {  // one that shows no choice is a button with a menu
                var names: [String] = [], e = e
                // One that was still open is closed by a click: open it again. And one that the page draws anew leaves its list open with nobody to hear the choice.
                func open() -> Bool { e = successor(e); names = webOptions(e).map(nameOf); return names.contains { !$0.isEmpty } && listIsOpen(e) }
                if !settledFor(0.5, open) || settledFor(0.12, { !open() }) { try click(.element(e), right: false, count: 1, mods: []); _ = settledFor(0.5, open) }
                if open() { mem.list = (e, names) }
            }
        case .hover(let ref): let t = try resolve(ref), p = try point(t); hoverAt(p, pid, ground(of: t, at: p))
        case .drag(let a, let b, let mods, let place):
            let start = try resolve(a), end = try resolve(b)
            var from = try point(grip(start), pointer: session.asked), to = try point(grip(end), pointer: session.asked)
            // Between two rows is close to the edge of one. A row takes what is dropped on its middle, or puts it before itself.
            if let place, case .element(var e) = end {
                while !["Row", "ListItem"].contains(roleOf(e)), let up = attrElement(e, kAXParentAttribute), ["Cell", "StaticText", "TextField", "Image", "Group", "Row", "ListItem"].contains(roleOf(up)) { e = up }
                if let f = frame(e) { let edge = min(4, f.height / 6); to.y = place == "before" ? f.minY + edge : f.maxY - edge }
            }
            // What is in a list or lies on a page as a thing of its own is carried, not drawn or marked.
            let carried = if case .element(let e) = start { !textRoles.contains(roleOf(e)) && ["Row", "Cell", "Image", "Link", "ListItem", "StaticText", "Heading", "Group", "Button"].contains(roleOf(e)) } else { false }
            let home = session.asked || carried ? try uncover(&from, &to, start, end) : nil
            defer { if let (window, place) = home { setPlace(window, place) } }
            // Pressed and let go on the same button is a click, and what is dropped on something is given to it.
            try askBeforePressing(start, a); try askBeforePressing(end, b, dropping: true)
            var inText = false, thing: (e: AXUIElement, was: CGRect?, value: String)?
            if case .element(let e) = start {
                inText = textRoles.contains(roleOf(e))
                // Something with a name of its own has to move or change; in a drawing the picture tells.
                if !inText, ["StaticText", "Link", "Heading", "ListItem", "Row", "Cell", "Button"].contains(roleOf(e)) { thing = (e, frame(e), text(attr(e, kAXValueAttribute))) }
            }
            // Counted among its own kind: "3 of 10 selected" is no sign that a row went anywhere.
            let kind = thing.map { roleOf($0.e) == "Row" ? "Row" : "" } ?? ""
            let order = { self.read().entries.filter { kind.isEmpty || $0.role == kind }.map { $0.role + $0.label } }, before = order()
            let picture = thumbnail(pid), place = windowInfo(pid)?.bounds, began = CACurrentMediaTime()
            let words = { attrString(focusedElement(self.pid) ?? appElement(self.pid), kAXSelectedTextAttribute) ?? "" }, chosen = words()
            let moved = { (t: (e: AXUIElement, was: CGRect?, value: String)) in frame(t.e).map { $0 != t.was } ?? false || text(attr(t.e, kAXValueAttribute)) != t.value || order() != before || windowInfo(self.pid)?.bounds != place }
            if session.asked {
                try dragPointer(from, to, pid, flags: mods)
                if let thing, !settledFor(0.7, { moved(thing) }) { try dragPointer(from, to, pid, flags: mods) }  // nothing moved, so again is safe
            } else {
                if carried, let who = covering(from, to, start).first { throw CUError("\(NSRunningApplication(processIdentifier: who)?.localizedName ?? "another window") covers the place it is dragged to, and would get it: nothing was done. Send the drag again with foreground:true") }
                dragMouse(from, to, pid, ground(of: start, at: from), flags: mods, carried: carried)
            }
            syncEvents()
            // Models report a drag as done whatever they are shown, so one that moved nothing is a failure.
            let selected = !inText && words() != chosen && !words().isEmpty && !settledFor(0.4) { order() != before }
            let stayed = thing.map { t in !settledFor(0.6) { moved(t) } } ?? false
            // Without a picture (Stage Manager has it parked) only what has a name can be judged.
            if selected || stayed || picture != nil && !settledFor(0.6, { lastChange(pid) > began || windowInfo(pid)?.bounds != place || thumbnail(pid).map { looksDifferent(picture!, $0) } ?? true }) {
                throw CUError((selected ? "it selected text and moved nothing." : stayed ? "nothing moved." : "it was sent, and no change can be seen in the window.") + (session.asked ? "" : " A card on a web page or a file is carried by the system, which follows the real pointer only: send the drag again with foreground:true (it borrows the pointer for a second)"))
            }
        case .set(let ref, let value):
            // The name box that the step before opened, still holding the name it was given.
            if opened != nil, case .name(let name) = ref, let box = focusedElement(pid), textRoles.contains(roleOf(box)), attrString(box, kAXValueAttribute) == name {
                return try finishName(box, "\(value)")
            }
            setting = true; folding = onOff(value) != nil
            defer { setting = false; folding = false }
            let e = try element(ref)
            workIn(e)
            onText = textRoles.contains(roleOf(e)) && attrString(e, kAXFilenameAttribute) == nil
            // A tick or a choice shows a moment before the page draws itself anew for it, the same as after a click.
            let onPage = !onText && isWeb(e), began = CACurrentMediaTime()
            try set(e, value)
            if onPage { pressedOnPage = max(began, CACurrentMediaTime() - 0.3); pressedBox = nil }
        case .type(let s, let into):
            listClosed()
            if let into {
                setting = true  // the box "Cedar", which may only be on its way, not the button "Add Cedar"
                defer { setting = false }
                let t = try resolve(into), was = focusedElement(pid)
                try askBeforePressing(t, into)
                if case .element(let e) = t { workIn(e) }
                try click(t, right: false, count: 1, mods: [])
                syncEvents()
                try confirmMoved(to: t, from: was)
            }
            try confirmCaret()
            if into == nil { try keepCaret(); clickedInto = clickedInto.map { ($0.box, false) }; if let opened { try awaitField(opened) } }
            takeWholeName(s)
            let box = s.last?.isNewline == true ? goToBox() : nil
            let typedIn = caretBox(pid).flatMap { textRoles.contains(roleOf($0)) ? $0 : nil } ?? (into == nil ? clickedInto?.box : nil)
            let before = typedIn.flatMap(textNow), chosen = typedIn.flatMap { attrString($0, kAXSelectedTextAttribute) } ?? ""
            let place = typedIn.flatMap(chosenRange)
            try typeGuarded(s)
            if let box { leaveGoTo(box) }
            if box == nil, let typedIn, let before { plainly(s, in: typedIn, after: before, over: chosen); if let place { try makeGood(s, in: typedIn, after: before, at: place) } }
            // Sent is not arrived. A page that was frozen just as it got the caret can lose every key.
            if box == nil, let typedIn, let before, !s.isEmpty, !s.contains(where: { $0.isNewline || $0 == "\t" }), before != s, chosen != s, attached(typedIn),
               textNow(typedIn) == before, !settledFor(1, { textNow(typedIn) != before }) {
                if into != nil, chosen.isEmpty, before.isEmpty { try put(typedIn, s) } else { notes.append("nothing of what was typed shows in the box: check it") }
            }
            if !s.isEmpty, !s.contains(where: { $0.isNewline || $0 == "\t" }), let old = typedIn, !attached(old), case let now = successor(old), !same(now, old), let reads = attrString(now, kAXValueAttribute), !reads.contains(s), into != nil || reads == before {
                throw CUError("the app drew this box anew while it was typed into, and it reads \"\(clip(reads, 60))\": look, and type again")
            }
            if let into, s.last?.isNewline != true, let e = focusedElement(pid) ?? (try? element(into)) { fills(e) }
        case .key(let combo, let times):
            listClosed()
            try confirmCaret()
            try keepCaret()
            let all = combo.lowercased() == "cmd+a"
            defer { clickedInto = all ? clickedInto.map { ($0.box, true) } : nil }  // others may well move the caret away
            noteOpener(combo); inMenu = false
            var greyed: [String: String] = [:]
            let box = ["return", "enter"].contains(parseCombo(combo).key) ? goToBox() : nil
            defer { if let box { leaveGoTo(box) } }
            for _ in 0..<times { for part in combo.count > 1 ? combo.split(separator: " ").map(String.init) : [combo] { try askBeforeKey(part); if let item = try pressKey(part, pid, keys: focus.reaches(pid), command: willAsk) { let sent = CACurrentMediaTime(), did = settledFor(0.5, { lastChange(pid) > sent }); if !did { try stopIfLost(part, item) }; greyed[part] = "\(item)\" in the menu, which is greyed out" + (did ? ": what changed may have another cause" : ", and nothing changed: it most likely did nothing"); opener = nil } } }
            for (key, item) in greyed { notes.append("\(key) is \"\(item)") }
        case .replace(let ref, let find, let with, let all):
            let e = try holder(of: find, ref)
            workIn(e)
            try replaceText(e, find: find, with: with, all: all)
            fills(e)
        case .select(let ref, let find): try select(ref, find)
        case .menu(let path):
            try confirmCaret()
            // While a dialog of the whole app waits, a menu command is pressed and nothing comes of it.
            if let m = windowList(appElement(pid)).first(where: { attrBool($0, kAXModalAttribute) }), !same(m, mem.window) { notes.append("a dialog of the app is open\(attrString(m, kAXTitleAttribute).map { $0.isEmpty ? "" : " (\"\($0)\")" } ?? ""): menu commands may do nothing until it is answered") }
            opener = (path, focusedElement(pid), true); inMenu = false
            guard try pressMenuItem({ let item = try resolveMenu(pid, path); try ask(names(item)); willAsk(item); return item }) else { throw CUError("that menu item is disabled now") }
        case .scroll(let ref, let move): try scroll(ref, move)
        case .scrollTo(let ref):
            let e = try element(ref)
            if !perform(e, "AXScrollToVisible") { throw CUError("this element cannot scroll into view by itself: use scroll") }
        case .waitFor(let text, let gone, let timeout): try waitFor(text, gone: gone, timeout: timeout, new: acted)
        case .expect(let ref, let value, let gone, let timeout): try expect(ref, value, gone: gone, timeout: timeout)
        case .wait(let s): pause(min(s, max(0, deadline - CACurrentMediaTime())))
        case .window(let title):
            let w = try window(titled: title, pid)
            focus.release()
            mem.window = w  // this agent's window from now on; nothing on screen has to move
            // The app has to have taken note of it before the next key, or that would follow the window that had the keys until now.
            if session.asked, isFront(pid) { _ = setAttr(w, kAXMainAttribute, kCFBooleanTrue); _ = perform(w, kAXRaiseAction) }
            focus.take(pid, w)
            _ = settledFor(0.5) { same(topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute)), w) }
            focusedBefore = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute))
        case .app(let name):
            leave()
            app = try launch(name, nil)
            known = nil
        case .move(let p): _ = setAttr(try frontWindow(), kAXPositionAttribute, withUnsafePointer(to: p) { AXValueCreate(.cgPoint, $0)! })
        case .size(let z): _ = setAttr(try frontWindow(), kAXSizeAttribute, withUnsafePointer(to: z) { AXValueCreate(.cgSize, $0)! })
        case .focus:
            focus.release()
            guard bringToFront(app) else { throw CUError("macOS did not bring it to the front") }
        case .quit:
            let item = try quitItem(pid)
            try ask(names(item))
            guard perform(item, kAXPressAction) else { throw CUError("Quit did not press") }
            // It is gone in a moment, or asks something first.
            _ = settledFor(4) { hasQuit(app) || lastChange(pid) < CACurrentMediaTime() - 0.6 && windowList(appElement(pid)).contains { w in attrBool(w, kAXModalAttribute) || attrList(w, kAXChildrenAttribute).contains { roleOf($0) == "Sheet" } } }
        }
    }


    /// An element of another document window was named: that window is where this agent works now, and where keys go.
    private func workIn(_ e: AXUIElement) {
        guard let w = topWindow(attrElement(e, kAXWindowAttribute)), !same(w, mem.window), attrString(w, kAXSubroleAttribute) == "AXStandardWindow" else { return }
        mem.window = w
        if focus.reaches(pid) { focus.release(); focus.take(pid, w); focusedBefore = topWindow(attrElement(appElement(pid), kAXFocusedWindowAttribute)) }
    }

    private func frontWindow() throws -> AXUIElement {
        guard let w = mem.window ?? attrElement(appElement(pid), kAXFocusedWindowAttribute) ?? windowList(appElement(pid)).first else { throw CUError("no window") }
        return w
    }

    /// Put the caret in a text field. Pressing one does not do that, so without this the next text lands in
    /// whichever field had the caret before.
    private func focusField(_ e: AXUIElement) throws {
        unsure = false
        defer { caretWent(to: e, pid) }
        if same(focusedElement(pid), e) { return }
        _ = setAttr(e, kAXFocusedAttribute, kCFBooleanTrue)
        if holdsFocus(e) { return }
        let was = focusedElement(pid)
        try press(.element(e))
        syncEvents()
        if holdsFocus(e) { return }
        try confirmMoved(to: .element(e), from: was)
        unsure = true
        notes.append("could not confirm the caret moved to this field: check the text below")
    }

    /// Many pages and apps take note of a box only when it is left, which a person does by pressing somewhere else. Until then it
    /// shows the new text and nothing has been saved. The caret goes back afterwards: a Return may be next.
    private func leaveBox() {
        guard var box = filled else { return }
        filled = nil
        // The app drew it anew a moment after it was written into, as it was before.
        if !attached(box), case let now = successor(box), !same(now, box) {
            if let filledWith, attrString(now, kAXValueAttribute) != filledWith { try? put(now, filledWith); filled = nil }
            box = now
        }
        guard hasCaret(box) else { return }
        if isWeb(box) {
            // Chromium says yes to this for a box with a number and does nothing: the page itself takes the caret from any.
            // To wait for the first in vain took longer than all the rest, so the page is asked first.
            let took = webArea(of: box).map { setAttr($0, kAXFocusedAttribute, kCFBooleanTrue) } ?? false
            if !took || !settledFor(0.1, { !hasCaret(box) }) {
                guard setAttr(box, kAXFocusedAttribute, kCFBooleanFalse) || took else { return }
            }
        }
        else { guard elsewhere(box).contains(where: { setAttr($0, kAXFocusedAttribute, kCFBooleanTrue) && settledFor(0.7) { !same(focusedElement(pid), box) } }) else { return } }
        syncEvents()
        _ = settledFor(0.3) { !hasCaret(box) }
        // SwiftUI looks once a frame where the caret is. If it is back by then, it was never gone.
        if !isWeb(box) { nap(0.034); waitQuiet(pid, atMost: 0.2) }
        stale = true
        let now = successor(box)
        guard attached(now), setAttr(now, kAXFocusedAttribute, kCFBooleanTrue), !isWeb(now) else { return }
        // A field that gets the caret has all of its text chosen, and what is typed next would replace it.
        var end = CFRange(location: ((attrString(now, kAXValueAttribute) ?? "") as NSString).length, length: 0)
        _ = setAttr(now, kAXSelectedTextRangeAttribute, AXValueCreate(.cfRange, &end)!)
    }
    /// Asked of the box itself too: a page in an app that is not in front often has nothing to say about where the caret is.
    private func hasCaret(_ box: AXUIElement) -> Bool { same(focusedElement(pid), box) || isWeb(box) && focusedElement(pid) == nil && attrBool(box, kAXFocusedAttribute) }
    /// What else in this window can have the caret: another box, or a list.
    private func elsewhere(_ box: AXUIElement) -> [AXUIElement] {
        let window = attrElement(box, kAXWindowAttribute), all = current().entries
        let near = { (roles: Set<String>) in all.filter { roles.contains($0.role) && $0.enabled }.compactMap { e -> AXUIElement? in if case .element(let x)? = e.target, !same(x, box), !self.isWeb(x), same(attrElement(x, kAXWindowAttribute), window) { return x }; return nil } }
        return Array((near(["TextField"]) + near(["TextArea", "Table", "Outline", "List"])).prefix(4))
    }
    private func fills(_ e: AXUIElement) {
        let web = isWeb(e)
        guard ["TextField", "TextArea", "ComboBox"].contains(roleOf(e)) || web && roleOf(e) == "Incrementor" else { return }
        if web { return note(e) }
        // Not a document, nor what stands in a toolbar or a panel for files: those are done when Return is pressed.
        guard attrString(e, kAXSubroleAttribute) != "AXSearchField", attrString(e, kAXFilenameAttribute) == nil, foreignOwner(e, pid) == nil, !inToolbarOrPanel(e) else { return }
        if roleOf(e) == "TextArea", let f = frame(e), let w = topWindow(attrElement(e, kAXWindowAttribute)).flatMap(frame), f.width * f.height > w.width * w.height / 2 { return }
        note(e)
    }
    private func note(_ e: AXUIElement) {
        filled = e; filledWith = attrString(e, kAXValueAttribute)
        offered = Set((stale ? read() : current()).entries.flatMap { [$0.role + $0.label, $0.id ?? ""] })
    }
    private func inToolbarOrPanel(_ e: AXUIElement) -> Bool {
        var node = attrElement(e, kAXParentAttribute)
        for _ in 0..<60 { guard let n = node else { return false }; if roleOf(n) == "Toolbar" || ["open-panel", "save-panel"].contains(attrString(n, kAXIdentifierAttribute) ?? "") { return true }; node = attrElement(n, kAXParentAttribute) }
        return false
    }

    /// The caret is still in another field than the one that was clicked: what is typed next would go there.
    private func confirmMoved(to t: Target, from was: AXUIElement?) throws {
        func stuck() -> Bool {
            guard let f = focusedElement(pid), textRoles.contains(roleOf(f)), same(f, was), let there = frame(f) else { return false }
            switch t {
            case .point(let p): return !there.contains(p)
            case .element(let e):
                if same(e, f) { return false }
                if apart(e, f) { return true }  // a sheet lies over its document, and is not part of it
                guard let place = frame(e) else { return true }
                return !place.contains(CGPoint(x: there.midX, y: there.midY)) && !there.contains(CGPoint(x: place.midX, y: place.midY))
            }
        }
        if stuck(), !settledFor(0.4, { !stuck() }) { throw CUError("this did not take the caret, which is still in \"\(clip(focusedElement(pid).map(nameOf) ?? "", 40))\"; nothing was typed", .effect) }
    }

    /// File names in lists are "text fields" too, but clicking one means selecting the item.
    private func isEditable(_ e: AXUIElement) -> Bool {
        var settable = DarwinBoolean(false)
        return AXUIElementIsAttributeSettable(e, kAXValueAttribute as CFString, &settable) == .success && settable.boolValue
    }

    private func holdsFocus(_ e: AXUIElement) -> Bool {
        for _ in 0..<20 {
            if attrBool(e, kAXFocusedAttribute) || same(focusedElement(pid), e) { return true }
            nap(0.004)
        }
        return false
    }

    private func click(_ target: Target, right: Bool, count: Int, mods: CGEventFlags) throws {
        do { try clickOnce(target, right: right, count: count, mods: mods) } catch {
            // Drawn anew between looking and pressing: once more with what stands there now.
            guard "\(error)" == gone, case .element(let e) = target, !attached(e), case let now = successor(e), !same(now, e) else { throw error }
            try clickOnce(.element(now), right: right, count: count, mods: mods)
        }
    }
    private func clickOnce(_ target: Target, right: Bool, count: Int, mods: CGEventFlags) throws {
        guard case .element(var e) = target else { if right { try menuNext() }; return try press(target, right: right, count: count, flags: mods) }
        // Not for what turned up since, such as a town offered for what was written: it would go away.
        if filled != nil, let id = mem.idOf[ElementKey(e)], start[id] != nil {
            let was = CACurrentMediaTime(), page = isWeb(e)
            leaveBox()
            // What was written is taken note of now, and the page may draw itself anew for it: a press on what stood there is lost.
            if page { pressedOnPage = was; letPageAnswer(); justLeft = true }
            e = successor(e)
        }
        defer { justLeft = false }
        let target = Target.element(e)
        if right {
            try menuNext()
            // The app answers only once the menu has closed again: do not wait for that.
            AXUIElementSetMessagingTimeout(e, 0.06)
            defer { AXUIElementSetMessagingTimeout(e, 0) }
            if mods.isEmpty, actions(e).contains(kAXShowMenuAction), perform(e, kAXShowMenuAction) { return }
            return try press(target, right: true, flags: mods)
        }
        if count > 1 {
            // Opening is what a double click on a file or row means; do it directly where the app offers it.
            // A folder that opens in its own window is gone before it can say that it opened.
            if mods.isEmpty, actions(e).contains("AXOpen"), perform(e, "AXOpen") || frame(e) == nil { return }
            return try press(target, count: count, flags: mods)
        }
        if !mods.isEmpty { if mods == .maskShift || mods == .maskCommand, chooseToo(e, upTo: mods == .maskShift) { return }; return try press(target, flags: mods) }
        // Save, Next, OK... often enable a moment after the field before them is filled in.
        let enabled = { (attr(e, kAXEnabledAttribute) as? Bool) != false }
        let waited = !enabled()
        // The one that ends a system panel can be on now and off again before the press gets there.
        let panel = (waited || attrString(e, kAXIdentifierAttribute) == "OKButton") && roleOf(e) == "Button" && foreignOwner(e, pid) != nil && inSheet(e)
        // Where a file is chosen the keys seldom help, and choosing it again does.
        let file = panel && !enabled() ? chosenFile() : nil
        if panel, try pressInPanel(e, within: file == nil ? 3 : 0.4) { return }
        if panel || waited && !settledFor(0.4, enabled) {
            // Or it stays that way for as long as its app is behind another one.
            guard panel else { throw CUError("it is disabled (greyed out)") }
            if let file { for _ in 0..<2 where chooseAgain(file) { if try pressInPanel(e, within: 1) { return } } }
            focus.release()
            // Not with the app in hand: the agent that has the front may be waiting for this very app.
            if !frontTurn.take(session, within: 0) {
                leave()
                guard frontTurn.take(session, within: 20) else { throw CUError("another agent is using the foreground; try again") }
                do { try enter(key: false) } catch { frontTurn.give(session); throw error }
            }
            defer { frontTurn.give(session) }
            let took = CACurrentMediaTime(), name = nameOf(e), tookIt = answered(e)
            try inFront(app) {
                guard settledFor(1, enabled) else { throw CUError("it is disabled (greyed out)") }
                try askAbout(e)
                _ = perform(e, kAXPressAction)
                _ = settledFor(0.5, tookIt)
            }
            guard settledFor(4, tookIt) else { throw CUError("\"\(name)\" was pressed, but the panel is still open") }
            notes.append("this system panel only accepts \"\(name)\" in front, so the app was in front for \(String(format: "%.1f", CACurrentMediaTime() - took)) s")
            return
        }
        if waited { try askAbout(e) }  // Working… can have become Send
        if selectFile(e) { return }
        if roleOf(e) == "Incrementor", isWeb(e) { return try focusField(e) }  // a part of a date: it takes keys, and has nothing to press
        if textRoles.contains(roleOf(e)), isEditable(e) { return try focusField(e) }
        // Not on a page: it takes the choice and is not told of any click, so a branch of a tree there would stay shut.
        if roleOf(e) == "Row", !isWeb(e) {
            // To choose a row says nothing to an app that does something when one is clicked. In front it gets the click.
            if session.asked, let p = try? point(grip(target)), let top = top(at: p), isIn(top, e) { clickAt(p, pid, ground(of: target, at: p)); syncEvents(); if settledFor(0.3, { attrBool(e, kAXSelectedAttribute) }) { return } }
            if setAttr(e, kAXSelectedAttribute, kCFBooleanTrue) { return }
        }
        menuPressed = roleOf(e) == "MenuItem"; itemPressed = menuPressed && !isWeb(e) ? e : nil; choicePressed = menuPressed && attrList(e, kAXChildrenAttribute).isEmpty
        // Chromium takes no press on a question for the first half second it is there, so that nobody answers it by accident.
        if roleOf(e) == "Button", isChromium(pid), !isWeb(e), let w = attrElement(e, kAXWindowAttribute), attrBool(w, kAXModalAttribute) || attrString(w, kAXSubroleAttribute) != "AXStandardWindow", perform(e, kAXPressAction) {
            let there = { attr(e, kAXRoleAttribute) != nil && windowList(appElement(self.pid)).contains { same($0, w) } }
            if settledFor(0.6, { !there() }) { return }
            _ = perform(e, kAXPressAction)
            if !settledFor(0.6, { !there() }) { notes.append("\"\(nameOf(e))\" was pressed, and its window is still open") }
            return
        }
        if ["PopUpButton", "MenuButton"].contains(roleOf(e)) {
            mem.popup = e
            try menuNext()
            if !isWeb(e) {
                // The menu before may still be fading out, and this one would not open.
                _ = settledFor(0.4) { openMenu(of: e) == nil }
                let start = CACurrentMediaTime()
                guard perform(e, kAXPressAction) else { return try press(target) }
                let shown = { self.openMenu(of: e) != nil || lastChange(self.pid) > start }
                if !settledFor(0.5, shown), attached(e), perform(e, kAXPressAction) { _ = settledFor(0.5, shown) }
                if let m = openMenu(of: e) { mem.menu = (e, attrList(m, kAXChildrenAttribute).prefix(60).map(nameOf)) }
                return
            }
        }
        if perform(e, kAXPressAction) || selectRow(e) {
            // The page was slower than that. To choose the same one of several again does no harm.
            if justLeft, roleOf(e) == "RadioButton", !settledFor(0.3, { text(attr(successor(e), kAXValueAttribute)) == "1" }), !attached(e) { _ = perform(successor(e), kAXPressAction) }
            return
        }
        // Drawn anew between looking and pressing.
        if !attached(e), case let now = successor(e), !same(now, e), perform(now, kAXPressAction) { return }
        try press(target)
    }

    private func isIn(_ e: AXUIElement, _ outer: AXUIElement) -> Bool {
        var node: AXUIElement? = e
        for _ in 0..<8 { guard let n = node else { return false }; if same(n, outer) { return true }; node = attrElement(n, kAXParentAttribute) }
        return false
    }

    /// A file in Finder's icon or column view is chosen through the list around it, with nothing pressed: Finder does
    /// not take every click in the background. Not a name that is open for editing.
    private func selectFile(_ e: AXUIElement) -> Bool {
        guard ["Image", "TextField"].contains(roleOf(e)), attrString(e, kAXFilenameAttribute) != nil, !same(focusedElement(pid), e), let item = attrElement(e, kAXParentAttribute) else { return false }
        var list: AXUIElement? = item
        for _ in 0..<4 {
            list = list.flatMap { attrElement($0, kAXParentAttribute) }
            guard let l = list else { return false }
            guard canSet(l, kAXSelectedChildrenAttribute) else { continue }
            _ = setAttr(l, kAXFocusedAttribute, kCFBooleanTrue)
            // It can answer with an error and do it all the same, so ask the list. Not the file: that can say it is not chosen when it is.
            _ = setAttr(l, kAXSelectedChildrenAttribute, [item] as CFArray)
            return settledFor(0.4) { let now = attrList(l, kAXSelectedChildrenAttribute); return now.count == 1 && same(now[0], item) }
        }
        return false
    }

    /// A click with cmd or shift held adds a row or file to what is chosen, or takes in everything up to it. Said to the
    /// list itself, because an app can still be busy with one such click when the next arrives.
    private func chooseToo(_ e: AXUIElement, upTo: Bool) -> Bool {
        guard ["Row", "Cell", "StaticText", "TextField", "Image", "Group"].contains(roleOf(e)), !isWeb(e), !same(focusedElement(pid), e) else { return false }
        var item = e
        for _ in 0..<6 {
            guard let list = attrElement(item, kAXParentAttribute) else { return false }
            for (chosen, all) in [(kAXSelectedRowsAttribute, kAXRowsAttribute), (kAXSelectedChildrenAttribute, kAXChildrenAttribute)] where canSet(list, chosen) {
                let items = attrList(list, all), now = attrList(list, chosen)
                let place = Dictionary(items.enumerated().map { (ElementKey($0.element), $0.offset) }, uniquingKeysWith: { a, _ in a })
                let places = now.compactMap { place[ElementKey($0)] }
                guard let at = place[ElementKey(item)], places.count == now.count else { continue }
                var want = Set(places)
                if !upTo { if want.remove(at) == nil { want.insert(at) } }
                else if let first = places.min(), let last = places.max() { want = Set(at >= first ? first...at : at...last) }
                else { want = [at] }
                _ = setAttr(list, chosen, want.sorted().map { items[$0] } as CFArray)
                if settledFor(0.4, { Set(attrList(list, chosen).compactMap { place[ElementKey($0)] }) == want }) { return true }
                // Back to how it was, or the click that follows could undo what did get chosen.
                _ = setAttr(list, chosen, now as CFArray)
                return false
            }
            item = list
        }
        return false
    }

    /// A list/table/outline row (or something inside one) is selected the accessibility way, which works
    /// in the background; a click is only the fallback.
    private func selectRow(_ element: AXUIElement) -> Bool {
        var node: AXUIElement? = element
        for _ in 0..<4 {
            guard let n = node else { return false }
            if roleOf(n) == "Row" { return !isWeb(n) && setAttr(n, kAXSelectedAttribute, kCFBooleanTrue) }
            node = attrElement(n, kAXParentAttribute)
        }
        return false
    }

    // MARK: Typing into something that is only just opening

    /// A shortcut can open a field (a new folder's name, a search bar), and Return on a list item opens its name.
    private func noteOpener(_ combo: String) {
        let (flags, key) = parseCombo(combo), at = focusedElement(pid)
        if flags == .maskCommand, ["a", "c", "x", "v", "z", "s"].contains(key) { return }  // these open no field
        if !flags.isDisjoint(with: [.maskCommand, .maskControl]) { opener = (combo, at, true) }
        else if ["return", "enter", "f2"].contains(key), at.map({ ["Outline", "Table", "List", "Row", "Cell", "Browser", "Group"].contains(roleOf($0)) }) ?? false { opener = (combo, at, false) }
    }

    /// Text typed before that field is there goes nowhere, or loses its first letters. So give it a moment; where
    /// the caret was in a text already, the shortcut most likely acted on that text and there is nothing to wait for.
    private func awaitField(_ o: (step: String, focus: AXUIElement?, sure: Bool), quietly: Bool = false) throws {
        syncEvents()
        let inText = { (e: AXUIElement?) in e.map { textRoles.contains(roleOf($0)) } ?? false }
        // Not when that text is in the document behind a panel: a busy Mac can say so for a while after the panel has opened.
        let ours = mem.window == nil || same(topWindow(attrElement(o.focus ?? appElement(pid), kAXWindowAttribute)), mem.window)
        if inText(o.focus), ours {
            waitQuiet(pid, atMost: 0.25)
            let f = focusedElement(pid)
            if f == nil || inText(f) { return }
        }
        // A list takes letters too: it looks for an item that starts with them. Nobody means that after a shortcut.
        func inList() -> Bool { focusedElement(pid).map { ["Outline", "Table", "List", "Browser", "Row"].contains(roleOf($0)) } ?? false }
        guard settledFor(o.sure ? 1.2 : 0.6, { inText(focusedElement(pid)) }) || o.sure && inMenu && inList() && settledFor(2, { inText(focusedElement(pid)) }), let field = focusedElement(pid) else {
            if o.sure, !quietly, inList() { throw CUError("after \(o.step) no text field opened\(inMenu ? "" : ", no menu here has that shortcut"), and a list has the keys; nothing was typed. Look with state before going on") }
            if o.sure && !quietly { notes.append("after \(o.step) no text field had the caret, so what was typed may not have landed: check below") }
            return
        }
        // A name opens with its text selected, a moment after the field itself.
        if !(attrString(field, kAXValueAttribute) ?? "").isEmpty { _ = settledFor(0.2) { !(attrString(field, kAXSelectedTextAttribute) ?? "").isEmpty } }
    }

    /// A file's name opens with only the part before ".txt" selected. Typing "new.txt" there would give "new.txt.txt".
    private func takeWholeName(_ typed: String) {
        guard let f = focusedElement(pid), textRoles.contains(roleOf(f)), let now = attrString(f, kAXValueAttribute) as NSString?, now.length < 256,
              let picked = attr(f, kAXSelectedTextRangeAttribute), CFGetTypeID(picked) == AXValueGetTypeID() else { return }
        var range = CFRange()
        guard AXValueGetValue(picked as! AXValue, .cfRange, &range), range.location == 0, range.length > 0, range.length < now.length else { return }
        let rest = now.substring(from: range.length), name = typed.trimmingCharacters(in: .newlines)
        guard rest.hasPrefix("."), rest.count > 1, !rest.dropFirst().contains(where: { !$0.isLetter && !$0.isNumber }), !name.contains("\n") else { return }
        if name.lowercased().hasSuffix(rest.lowercased()) {
            var all = CFRange(location: 0, length: now.length)
            _ = setAttr(f, kAXSelectedTextRangeAttribute, AXValueCreate(.cfRange, &all)!)
        } else if !(name as NSString).pathExtension.isEmpty {
            notes.append("only the part before \"\(rest)\" was selected, so the name now ends in \"\(rest)\"")
        }
    }

    // MARK: Setting values

    /// Only true and false themselves: 0 and 1 are numbers, though Swift takes them for both.
    private func onOff(_ v: Any) -> Bool? { CFGetTypeID(v as AnyObject) == CFBooleanGetTypeID() ? v as? Bool : nil }
    private func number(_ v: Any) -> Double? {
        let n = (v as? NSNumber)?.doubleValue ?? (v as? String).flatMap { Double($0.trimmingCharacters(in: CharacterSet(charactersIn: " %"))) }
        return n.flatMap { $0.isFinite && abs($0) < 1e15 ? $0 : nil }  // no control goes further, and an Int could not hold it
    }

    /// The field took the text, perhaps in its own way of writing it: 1000 as 1,000, a name completed. Not when what is over
    /// is a piece of the text itself or of what was there before: then it was typed next to it, or twice.
    private func took(_ now: String, _ want: String, over old: String) -> Bool {
        let letters = { (s: String) in s.lowercased().filter { $0.isLetter || $0.isNumber } }, a = letters(now), b = letters(want), before = letters(old)
        if b.isEmpty { return want.isEmpty ? now.isEmpty : now.contains(want.trimmingCharacters(in: .whitespacesAndNewlines)) }
        if a.count > b.count, let r = a.range(of: b) {
            let over = [String(a[..<r.lowerBound]), String(a[r.upperBound...])].filter { !$0.isEmpty }
            if over.contains(where: { $0 == b || $0 == before || !b.allSatisfy(\.isNumber) && $0.count > 1 && (b.contains($0) || before.contains($0)) }) { return false }
        }
        return a.contains(b) || b.allSatisfy(\.isNumber) && a.sorted() == b.sorted()
    }

    private func set(_ e: AXUIElement, _ value: Any) throws {
        do { try put(e, value) } catch {
            // Drawn anew under our hands: once more with what stands there now.
            guard !attached(e), case let now = successor(e), !same(now, e) else { throw error }
            try put(now, value)
        }
    }
    private func put(_ e: AXUIElement, _ value: Any) throws {
        let role = roleOf(e), subrole = (attrString(e, kAXSubroleAttribute) ?? "")
        if filled != nil, !textRoles.contains(role) { leaveBox(); let now = successor(e); if !same(now, e) { return try set(now, value) } }
        // Something that opens and closes, such as a branch of a list, whatever kind of thing it is. (Chromium has "disclosing" on everything.)
        if let open = onOff(value), !toggles.contains(role), role != "DisclosureTriangle", let key = [kAXExpandedAttribute, kAXDisclosingAttribute].first(where: { attr(e, $0) != nil }) {
            var e = e
            let done = { e = self.successor(e); return attrBool(e, key) == open }
            if done() { return }
            // On a page it can say yes to being opened this way and do nothing: there it takes a press.
            if canSet(e, key), !(isWeb(e) && role == "Button"), setAttr(e, key, open as CFBoolean), settledFor(1, done) { return }
            guard ["Button", "MenuButton", "PopUpButton"].contains(role) else { throw CUError("it did not \(open ? "open" : "close")", .effect) }
            try click(.element(e), right: false, count: 1, mods: [])
            guard settledFor(1.5, done) else { throw CUError("it was pressed, and did not \(open ? "open" : "close")", .effect) }
            return
        }
        switch toggles.contains(String(subrole.dropFirst(2))) ? "Toggle" : role {  // many a switch is a button to its app
        case "CheckBox", "RadioButton", "Switch", "Toggle", "DisclosureTriangle":
            let word = "\(value)".lowercased(), on = ["1", "true", "on", "yes", "checked", "open"].contains(word)
            guard on || ["0", "false", "off", "no", "unchecked", "closed", ""].contains(word) else { throw CUError("needs true or false") }
            var e = e
            let now = { e = self.successor(e); return text(attr(e, kAXValueAttribute)) == "1" }
            if now() == on { return }
            calm()
            try ask(names(e))
            guard perform(e, kAXPressAction) else { throw CUError("could not press it") }
            if !settledFor(1.5, { now() == on }) { throw CUError("pressed, but it is still \(on ? "off" : "on")") }
        case "PopUpButton", "MenuButton": try choose(e, "\(value)")
        case "Row": try rename(e, "\(value)")
        case "Cell" where inside(e) != nil: try set(inside(e)!, value)
        // A file in Finder's icon or column view.
        case _ where ["Image", "TextField"].contains(role) && attrString(e, kAXFilenameAttribute) != nil && beingEdited(e) != nil: try finishName(beingEdited(e)!, "\(value)")
        case _ where ["Image", "TextField"].contains(role) && attrString(e, kAXFilenameAttribute) != nil && !same(focusedElement(pid), e): try rename(e, "\(value)")
        case "StaticText" where beingEdited(e) != nil: try finishName(beingEdited(e)!, "\(value)")
        case "DateField", "TimeField", "DateTimeArea": try setDate(e, "\(value)")
        // Only a date's own parts: beside a plain stepper there may be another one, or a table with thousands of rows.
        case "Incrementor" where attrElement(e, kAXParentAttribute).map { (isWeb(e) || ["DateField", "TimeField", "DateTimeArea"].contains(roleOf($0))) && dateParts($0).count > 1 } ?? false:
            guard let n = number(value), (0...9999).contains(n) else { throw CUError("needs a number from 0 to 9999") }
            try typePart(e, String(format: nameOf(e).lowercased().hasPrefix("year") ? "%04d" : "%02d", Int(n)))
        case "Slider", "Incrementor", "Stepper", "ValueIndicator", "ScrollBar":
            guard let want = number(value) else { throw CUError("needs a number") }
            if role == "Incrementor", isWeb(e) { return try setNumberField(e, want, "\(value)".trimmingCharacters(in: .whitespaces)) }
            try setNumber(e, want)
        default:
            var s = value as? String ?? "\(value)"
            // A full path as the name in a Save panel: go to the folder, then set the name.
            let isName = { (x: AXUIElement) in attrString(x, kAXIdentifierAttribute) == "saveAsNameTextField" }  // "Save As:", "Export As:", in any language
            if isName(e), inSheet(e), !s.hasPrefix("/"), !s.hasPrefix("~") { notes.append("saves into the folder this panel shows; for another one give the full path as the name") }
            if s.hasPrefix("/") || s.hasPrefix("~"), inSheet(e), isName(e) {
                let path = (s as NSString).expandingTildeInPath as NSString
                try goToFolder(path.deletingLastPathComponent)
                s = path.lastPathComponent
                // The panel rebuilds itself when the folder changes.
                var field: AXUIElement?
                _ = settledFor(1) { field = read().entries.lazy.compactMap { x -> AXUIElement? in if x.role == "TextField", case .element(let f)? = x.target, isName(f) { return f }; return nil }.first; return field != nil }
                guard let field else { throw CUError("the Save panel closed") }
                return try set(field, s)
            }
            if textRoles.contains(role) { try focusField(e) }
            let old = attr(e, kAXValueAttribute).map { text($0) }
            // A page that is out of sight tells about its fields late, and to type meanwhile would write the text twice.
            // Rich text on a page of Chromium's (a chat, a mail, notes) would show it and its page never hear of it: there it takes keys.
            // It cannot be told from a plain text area, which takes them as well.
            let byKeys = role == "TextArea" && isWeb(e) && isChromium(pid)
            if byKeys, old == s { break }
            let done = !byKeys && write(e, kAXValueAttribute, s) && told(e, old, isWeb(e) ? 1.5 : 0.3, { attrString(e, kAXValueAttribute) == s })
            if !done, !attached(e), case let now = successor(e), !same(now, e) { return try set(now, value) }  // it was drawn anew
            if !done {
                // The app ignores set values: select everything and type over it.
                guard textRoles.contains(role) else { throw CUError(attr(e, kAXRoleAttribute) == nil ? "it is not on screen any more: look with state" : "value not settable; try click + type", .unfound) }
                var all = CFRange(location: 0, length: ((attrString(e, kAXValueAttribute) ?? "") as NSString).length)
                if !setAttr(e, kAXSelectedTextRangeAttribute, AXValueCreate(.cfRange, &all)!) { try pressKey("cmd+a", pid, keys: true) }
                syncEvents()
                if s.isEmpty { try pressKey("delete", pid, keys: true) } else { try typeOver(s, softly: byKeys) }
                syncEvents()
                if !s.isEmpty, textRoles.contains(role), subrole != "AXSecureTextField" { plainly(s, in: e, after: old ?? "", over: old ?? "") }
                if !told(e, old, isWeb(e) ? 1 : 0.3, { let now = attrString(e, kAXValueAttribute); return now == s || byKeys && now == s + "\n" }) {
                    guard let raw = attr(e, kAXValueAttribute) else { notes.append("this field does not say what it reads: check the picture"); break }
                    let now = text(raw)
                    if subrole == "AXSecureTextField" { if now.count == s.count { break } }
                    // An empty field can show its hint as if it were its text.
                    else if !took(now, s, over: old ?? ""), !(s.isEmpty && now != old) { throw CUError("the field did not take it: it reads \"\(clip(now, 60))\"", .effect) }
                    notes.append("the field now reads \"\(clip(now, 60))\"")
                }
            }
            if !attached(e), case let now = successor(e), !same(now, e), attrString(now, kAXValueAttribute) != s { return try put(now, value) }
            fills(e)
            // A search field searches when confirmed, as if Return was pressed.
            if subrole == "AXSearchField" || role == "SearchField" { _ = perform(e, "AXConfirm") }
        }
    }

    /// What can hold a value in a cell of a table.
    private func inside(_ e: AXUIElement, _ depth: Int = 3) -> AXUIElement? {
        for k in attrList(e, kAXChildrenAttribute).prefix(6) {
            if textRoles.contains(roleOf(k)) ? isEditable(k) : Act.valueRoles.contains(roleOf(k)) && roleOf(k) != "Image" { return k }
            if depth > 0, let k = inside(k, depth - 1) { return k }
        }
        return nil
    }

    /// Rename a row in place, as a person does: select it, Return, type, Return. Its value can also be set directly, but
    /// Finder then shows the new name and keeps the old one on disk.
    private func rename(_ row: AXUIElement, _ name: String) throws {
        // Another item's name still open for editing would swallow the Return: close it first.
        if let open = focusedElement(pid), textRoles.contains(roleOf(open)), inList(open) {
            try pressKey("escape", pid, keys: focus.reaches(pid))
            syncEvents()
            _ = settledFor(0.6) { !same(focusedElement(pid), open) }
        }
        // A second try: the app may still have been busy with what came before.
        for _ in 0..<2 {
            try click(.element(row), right: false, count: 1, mods: [])
            syncEvents()
            waitQuiet(pid, atMost: 0.25)
            let was = focusedElement(pid)
            try confirmCaret()
            try askBeforeKey("return", naming: true)
            try pressKey("return", pid, keys: focus.reaches(pid))
            var field: AXUIElement?
            if settledFor(0.8, { field = focusedElement(pid); return field.map { textRoles.contains(roleOf($0)) && !same($0, was) } ?? false }), let field { return try finishName(field, name) }
        }
        throw CUError("this row cannot be renamed in place; open it or use its menu")
    }

    private func inList(_ e: AXUIElement) -> Bool {
        var node = attrElement(e, kAXParentAttribute)
        for _ in 0..<6 { guard let n = node else { return false }; if ["Outline", "Table", "List", "Browser", "Collection"].contains(roleOf(n)) { return true }; node = attrElement(n, kAXParentAttribute) }
        return false
    }

    /// The text field that is open over a name on screen (a new folder is born with one).
    private func beingEdited(_ e: AXUIElement) -> AXUIElement? {
        guard let f = focusedElement(pid), textRoles.contains(roleOf(f)), let now = attrString(f, kAXValueAttribute), !now.isEmpty, now == attrString(e, kAXValueAttribute) else { return nil }
        return f
    }

    /// Replace all of it: such a field opens with only the part before the extension selected.
    private func finishName(_ field: AXUIElement, _ name: String) throws {
        let name = name.trimmingCharacters(in: .newlines), naming = inList(field)
        guard !name.contains(where: { $0.isNewline || $0 == "\t" }) else { throw CUError("a name is one line without tabs") }
        var all = CFRange(location: 0, length: ((attrString(field, kAXValueAttribute) ?? "") as NSString).length)
        _ = setAttr(field, kAXSelectedTextRangeAttribute, AXValueCreate(.cfRange, &all)!)
        typeKeys(name, pid)
        syncEvents()
        guard settled({ attrString(field, kAXValueAttribute) == name }) else { try pressKey("escape", pid, keys: true); throw CUError("the name did not take the new text") }
        try askBeforeKey("return", naming: naming)
        try pressKey("return", pid, keys: focus.reaches(pid))
        confirmed = false; pressedAny = true  // whether the name is free only shows now
    }

    private func inSheet(_ e: AXUIElement) -> Bool {
        var node = attrElement(e, kAXParentAttribute)
        for _ in 0..<60 { guard let n = node else { break }; let r = roleOf(n); if r == "Sheet" { return true }; if r == "Window" { return attrString(n, kAXSubroleAttribute) == "AXDialog" || ["open-panel", "save-panel"].contains(attrString(n, kAXIdentifierAttribute) ?? "") }; node = attrElement(n, kAXParentAttribute) }
        return false
    }

    /// Point an Open or Save panel at a folder through its own "Go to folder" sheet.
    private func goToFolder(_ path: String, orFile: Bool = false) throws {
        var isFolder: ObjCBool = false
        guard FileManager.default.fileExists(atPath: path, isDirectory: &isFolder), isFolder.boolValue || orFile else { throw CUError("no folder at \(path)") }
        for item in menuItems(for: "cmd+shift+g", pid) where guarded { try ask(names(item)) }
        try pressKey("cmd+shift+g", pid, keys: true)
        syncEvents()
        var field: AXUIElement?
        guard settledFor(2, { field = focusedElement(pid); return field.map { (attrString($0, kAXIdentifierAttribute) ?? "") == "PathTextField" } ?? false }), let field else {
            throw CUError("the panel did not open its Go to folder sheet")
        }
        _ = write(field, kAXValueAttribute, path)
        nap(0.15)  // it looks the path up as it is entered
        try pressKey("return", pid, keys: true)
        syncEvents()
        if orFile { focus.release() }  // see leaveGoTo
        guard settledFor(2, { attr(field, kAXRoleAttribute) == nil || (focusedElement(pid).map { !same($0, field) } ?? true) }) else { throw CUError("the panel did not accept the folder \(path)") }
        waitQuiet(pid, atMost: 0.4)
        stale = true
    }

    /// The box of a panel's "Go to folder" sheet, if that has the caret.
    private func goToBox() -> AXUIElement? { focusedElement(pid).flatMap { attrString($0, kAXIdentifierAttribute) == "PathTextField" ? $0 : nil } }
    /// Return closes that sheet a while later, and the panel then looks for the file. If its app still has the keys by then without
    /// being in front, the panel goes on taking the file for not chosen, and its button stays off.
    private func leaveGoTo(_ box: AXUIElement) {
        syncEvents()
        focus.release()
        let left = { self.focusedElementIs(not: box) }
        if !settledFor(1.2, left), let path = attrString(box, kAXValueAttribute), FileManager.default.fileExists(atPath: (path as NSString).expandingTildeInPath) {
            focus.take(pid, attrElement(appElement(pid), kAXFocusedWindowAttribute))
            _ = try? pressKey("return", pid, keys: true)  // it was still looking the path up
            syncEvents(); focus.release(); _ = settledFor(1.2, left)
        }
        _ = settledFor(0.6) { self.nested().allSatisfy { s in !attrList(s, kAXChildrenAttribute).contains { attrString($0, kAXIdentifierAttribute) == "PathTextField" } } }
        waitQuiet(pid, atMost: 0.4)
        stale = true
    }
    private func focusedElementIs(not e: AXUIElement) -> Bool { attr(e, kAXRoleAttribute) == nil || (focusedElement(pid).map { !same($0, e) } ?? true) }

    /// An Open panel that comes up in the folder it was in last shows the file it is sent to, but goes on taking it for
    /// not chosen. Going elsewhere and back makes it look again.
    private func chooseAgain(_ file: URL) -> Bool {
        focus.release(); focus.take(pid, attrElement(appElement(pid), kAXFocusedWindowAttribute))
        return (try? goToFolder(file.pathComponents.count > 2 ? "/" : NSHomeDirectory())) != nil && (try? goToFolder(file.path, orFile: true)) != nil
    }
    /// The one file or folder that is chosen in the panel that has the keyboard.
    private func chosenFile() -> URL? {
        func url(_ e: AXUIElement, _ depth: Int) -> URL? {
            if let u = attr(e, kAXURLAttribute) as? NSURL, u.isFileURL { return u.filePathURL }
            return depth == 0 ? nil : attrList(e, kAXChildrenAttribute).prefix(6).lazy.compactMap { url($0, depth - 1) }.first
        }
        var node = focusedElement(pid)
        for _ in 0..<5 {
            guard let n = node else { break }
            let chosen = attrList(n, kAXSelectedChildrenAttribute) + attrList(n, kAXSelectedRowsAttribute)
            if let one = chosen.first, chosen.allSatisfy({ same($0, one) }), let file = url(one, 3) { return file }
            node = attrElement(n, kAXParentAttribute)
        }
        return nil
    }

    private func settled(_ ok: () -> Bool) -> Bool {
        for _ in 0..<20 { if ok() { return true }; nap(0.015) }
        return false
    }

    /// A number field on a page: its arrows go one at a time, and its value cannot be written, but it takes keys.
    private func setNumberField(_ e: AXUIElement, _ want: Double, _ said: String) throws {
        var e = e
        let now = { e = self.successor(e); return Double(text(attr(e, kAXValueAttribute))) }
        if now() == want { return }
        listClosed()
        try focusField(e)
        try pressKey("cmd+a", pid, keys: true)
        syncEvents()
        typeKeys(said.hasSuffix("%") ? String(said.dropLast()) : said, pid)
        syncEvents()
        guard settledFor(2.5, { now() == want }) else { throw CUError("the field did not take it: it reads \"\(text(attr(e, kAXValueAttribute)))\"", .effect) }
        fills(e)
    }

    private func setNumber(_ e: AXUIElement, _ want: Double) throws {
        var e = e
        guard var known = (patiently(e, kAXValueAttribute) as? NSNumber)?.doubleValue ?? Double(text(attr(e, kAXValueAttribute))) else { throw CUError("it does not say where it stands: use its arrow keys, or a click, and look at the picture") }
        let read = { e = self.successor(e); known = (attr(e, kAXValueAttribute) as? NSNumber)?.doubleValue ?? known; return known }  // a busy app says nothing, which is not 0
        let lo = (attr(e, kAXMinValueAttribute) as? NSNumber)?.doubleValue ?? 0, hi = (attr(e, kAXMaxValueAttribute) as? NSNumber)?.doubleValue ?? 1
        /// How far off, and what still counts as there: only what is lost in the rounding.
        let off = { abs(read() - want) }, exact = max((hi - lo) * 1e-6, 1e-9), near = max((hi - lo) * 0.002, exact)
        let isSlider = roleOf(e) == "Slider"
        if isSlider && (want < lo || want > hi) { throw CUError("range is \(lo)..\(hi)") }
        if off() <= exact { return }
        /// Until it is there, or has moved and come to rest. An app can take a moment to agree, and shows the old value until then.
        func arrive() -> Bool {
            let was = read()
            var last = was, since = CACurrentMediaTime()
            return settledFor(1.2) {
                let now = read()
                if now != last { last = now; since = CACurrentMediaTime() }
                return off() <= exact || last != was && CACurrentMediaTime() - since > 0.12
            } && (off() <= exact || last != was)
        }
        // On a page only a value in writing counts: to a number it says yes and stays where it is.
        let said: CFTypeRef = isWeb(e) ? (want == want.rounded() ? String(Int(want)) : String(want)) as CFString : want as CFNumber
        if !(isWeb(e) && isChromium(pid)), setAttr(e, kAXValueAttribute, said) { _ = arrive() }  // Chromium says yes to that and does nothing
        if off() <= exact { return }
        // One step up or down shows how far a step goes. A slider in Chromium says yes to that too and stays where it is, but it takes
        // the arrow keys, and a click on its track.
        let byKeys = isSlider && isWeb(e) && isChromium(pid)
        var step = 0.0
        func oneStep() -> Bool {
            let was = read()
            guard perform(e, was < want ? kAXIncrementAction : kAXDecrementAction) else { return false }
            guard settledFor(1.2, { read() != was }) else { return false }
            step = abs(read() - was)
            return true
        }
        func spot(_ v: Double, in f: CGRect) -> CGPoint {
            let vertical = f.height > f.width, t = CGFloat((v - lo) / (hi - lo)), inset: CGFloat = min(f.width, f.height) / 2
            return vertical ? CGPoint(x: f.midX, y: f.maxY - inset - t * (f.height - 2 * inset)) : CGPoint(x: f.minX + inset + t * (f.width - 2 * inset), y: f.midY)
        }
        if byKeys, hi > lo {
            if off() > (hi - lo) * 0.02 {
                let was = read()
                _ = try point(.element(e))  // brings it into view
                _ = read()                  // it can have been drawn anew meanwhile
                if let f = frame(e) { let p = spot(want, in: f); clickAt(p, pid, ground(of: .element(e), at: p), unraised: true); syncEvents(); _ = settledFor(0.3) { nudge(pid, e); return read() != was } }
            }
            // A page out of sight tells late what it reads, so nothing is concluded from one look: only what is on both sides of the
            // value, a step apart, shows that it cannot be reached.
            var below: Double?, above: Double?, steps: [Double] = [], away = 0
            listClosed()
            while steps.count < 120, CACurrentMediaTime() < deadline, !session.isCancelled {
                let was = read()
                if off() <= exact { return }
                if was < want { below = was } else { above = was }
                if steps.count > 1, let b = below, let a = above, a - b <= steps.min()! * 1.01 {
                    if abs((was == a ? b : a) - want) < abs(was - want) { try pressKey(was < want ? "up" : "down", pid, keys: true); _ = settledFor(0.6) { nudge(pid, e); return read() != was } }
                    notes.append("closest reachable value is \(read())")
                    return
                }
                // Without the caret the key would go to whatever has it.
                if !hasCaret(e) { _ = setAttr(e, kAXFocusedAttribute, kCFBooleanTrue); guard settledFor(0.4, { nudge(pid, e); return hasCaret(successor(e)) }) else { break } }
                try pressKey(was < want ? "up" : "down", pid, keys: true)
                guard settledFor(0.6, { nudge(pid, e); return read() != was }) else { break }
                steps.append(abs(read() - was))
                away = abs(read() - want) > abs(was - want) && steps.count > 1 ? away + 1 : 0
                if away > 1 { break }  // its keys go the other way
            }
            if off() <= exact { return }
            if !steps.isEmpty { throw CUError("it did not go there: it is at \(text(attr(e, kAXValueAttribute)))", .effect) }
        }
        let start = off()
        if oneStep(), off() > start { _ = oneStep() }  // it was as near as a step can bring it: back
        // Far away, click the track where the value sits (the knob jumps there), then correct for the knob's own width.
        // The same for one that goes further in a step than it has to: a value between two steps is only reached with the pointer.
        let between = step > 0 && abs((off() / step).rounded() * step - off()) > near
        if off() > near, between || off() > step * 6, isSlider, hi > lo {
            _ = try point(.element(e))  // brings it into view: out of it, it has no place to click
            guard let f = frame(e) else { throw CUError(gone, .unfound) }
            var aim = want
            for _ in 0..<6 {
                let start = read(), p = spot(min(hi, max(lo, aim)), in: f)
                clickAt(p, pid, ground(of: .element(e), at: p), unraised: true)
                syncEvents()
                guard settledFor(0.8, { read() != start }), off() > (between ? near : max(near, step * 2)) else { break }
                aim += want - read()
            }
        }
        // The rest in steps, if whole ones land on it.
        if step > 0, off() / step <= 100, off() > near || step <= near { var left = off()
            while off() >= step * 0.98, CACurrentMediaTime() < deadline, !session.isCancelled, oneStep(), off() < left { left = off() } }
        if off() <= exact { return }
        /// It goes in steps, and this is the nearest one. Further off is not what was asked for.
        func nearest() throws {
            guard off() <= max(step, (hi - lo) * 0.02) else { throw CUError("it did not go there: it is at \(text(attr(e, kAXValueAttribute)))", .effect) }
            notes.append("closest reachable value is \(read())")
        }
        try nearest()
    }

    /// Open a popup and press the item with this title.
    private func choose(_ e: AXUIElement, _ title: String) throws {
        let was = text(attr(e, kAXValueAttribute))
        if was.lowercased() == title.lowercased() { return }
        if title.hasPrefix("/") || title.hasPrefix("~"), inSheet(e) { return try goToFolder((title as NSString).expandingTildeInPath) }
        if roleOf(e) == "MenuButton" { calm(); try ask(names(e)) }  // it can do something itself when pressed, like Send with a menu of ways to
        // An option pressed in a list that was left open shows, and the page is never told.
        if isWeb(e), openMenu(of: e) != nil || attrBool(e, kAXExpandedAttribute) { try closeList(e) }
        try menuNext()
        AXUIElementSetMessagingTimeout(e, 0.06)  // the app answers only once its menu has closed again: don't wait for that
        defer { AXUIElementSetMessagingTimeout(e, 0) }
        if !isWeb(e) { _ = settledFor(0.4) { openMenu(of: e) == nil } }  // the one before may still be fading out
        quiet.keepBehind(pid)
        let opened = perform(e, kAXPressAction) || perform(e, kAXShowMenuAction)
        guard opened else { throw CUError("popup did not open", .unopened) }
        func menu() -> AXUIElement? { openMenu(of: e) }
        // Web pages list a popup's options directly under it, native menus inside an AXMenu; names can arrive late.
        // So wait for the one wanted, or until the list has stopped growing.
        var items: [AXUIElement] = [], titles: [String] = [], since = CACurrentMediaTime()
        let q = title.lowercased()
        func wanted() -> Int? { let low = titles.map { $0.lowercased() }; return low.firstIndex(of: q) ?? low.firstIndex { $0.hasPrefix(q) } ?? low.firstIndex { $0.contains(q) } }
        let closed = isWeb(e) && isChromium(pid)
        func listed() -> Bool { settledFor(closed && !listIsOpen(e) ? 0.5 : 1.2) {
            for list in [menu().map { attrList($0, kAXChildrenAttribute) } ?? [], listIsOpen(e) ? attrList(e, kAXChildrenAttribute).filter { roleOf($0) == "MenuItem" } : []] {
                let names = list.map(nameOf)
                guard names.contains(where: { !$0.isEmpty }) else { continue }
                if names != titles { since = CACurrentMediaTime() }
                items = list; titles = names
                return wanted() != nil || CACurrentMediaTime() - since > 0.3
            }
            return false
        } }
        // Behind another window Chromium can say that it opened a list and show none. One that is closed is chosen from by writing.
        if closed, !listed(), items.isEmpty, !listIsOpen(e), setAttr(e, kAXFocusedAttribute, kCFBooleanTrue) {
            try ask([title])
            typeKeys(title, pid)
            var now = e
            if settledFor(0.6, { now = successor(now); return text(attr(now, kAXValueAttribute)).lowercased() == q }) { return }
        }
        // Whatever else happens on the screen can close a menu that has just opened. Opening it once more does no harm.
        if !listed(), items.isEmpty, menu() == nil, perform(e, kAXPressAction) { since = CACurrentMediaTime(); _ = listed() }
        guard let i = wanted() else {
            if let m = menu() { _ = perform(m, kAXCancelAction) }
            if items.isEmpty { try ask([title]); if setAttr(e, kAXValueAttribute, title as CFString), settledFor(0.5, { text(attr(e, kAXValueAttribute)).lowercased() == q }) { return } }
            throw CUError(items.isEmpty ? "its menu has no readable items: click it, then state" : "no option \"\(title)\"; options: " + titles.filter { !$0.isEmpty }.prefix(40).joined(separator: ", "), items.isEmpty ? .unopened : .several)
        }
        do { try ask([titles[i]]) } catch { if let m = menu() { _ = perform(m, kAXCancelAction) }; throw error }
        quiet.keepBehind(pid)  // the window comes up once more as the menu closes
        guard perform(items[i], kAXPressAction) else { throw CUError("option did not press", .unopened) }
        var now = e
        let shows = { now = self.successor(now); return text(attr(now, kAXValueAttribute)).lowercased() == titles[i].lowercased() }
        // A page's list goes on being there after it has closed, and says that it is closed.
        let shut = { self.isShut(now) }
        let page = isWeb(e), over = menu()
        _ = settledFor(0.5, shows)
        // Chosen. A page nobody sees often never tells that its list has closed, and a native menu only fades out now:
        // it is left out of what is read, and whatever opens the next menu waits for it.
        if page { _ = settledFor(0.1, shut) } else if let over { mem.fading = (over, CACurrentMediaTime() + 0.6) }
        chosenFrom = now  // keys go to a list for as long as it is open
        // A menu that only does things goes on showing its own name; one that shows a choice has to show this one.
        if roleOf(now) == "PopUpButton", !["", nameOf(now)].contains(was), !settledFor(1, shows), text(attr(now, kAXValueAttribute)) == was { throw CUError("it still shows \"\(was)\"", .effect) }
    }

    private func isShut(_ e: AXUIElement) -> Bool { isWeb(e) && attr(e, kAXExpandedAttribute) != nil ? !attrBool(e, kAXExpandedAttribute) : openMenu(of: e) == nil }
    private func listClosed() {
        guard let e = chosenFrom else { return }
        chosenFrom = nil
        _ = settledFor(0.4) { isShut(e) }
    }

    // MARK: What web pages have of their own

    private func isWeb(_ e: AXUIElement) -> Bool { webArea(of: e) != nil }
    private func webArea(of e: AXUIElement) -> AXUIElement? {
        var node: AXUIElement? = e
        for _ in 0..<60 { guard let n = node else { break }; let r = roleOf(n); if r == "WebArea" { return n }; if r == "Window" { break }; node = attrElement(n, kAXParentAttribute) }
        return nil
    }
    /// Chromium shows the chosen one of the options under a list that is closed.
    private func listIsOpen(_ e: AXUIElement) -> Bool { attr(e, kAXExpandedAttribute) == nil || attrBool(e, kAXExpandedAttribute) || openMenu(of: e) != nil }
    private func webOptions(_ e: AXUIElement) -> [AXUIElement] {
        func under(_ e: AXUIElement, _ depth: Int) -> [AXUIElement] { attrList(e, kAXChildrenAttribute).flatMap { roleOf($0) == "MenuItem" ? [$0] : depth > 0 ? under($0, depth - 1) : [] } }
        let own = under(e, 3)
        return own.isEmpty ? openMenu(of: e).map { under($0, 1) } ?? [] : own
    }
    /// The menu a control has open. It can hang under the control, under the app, or somewhere in the window beside what it belongs to.
    private func openMenu(of e: AXUIElement) -> AXUIElement? {
        if let near = (attrList(e, kAXChildrenAttribute) + attrList(appElement(pid), kAXChildrenAttribute)).first(where: { roleOf($0) == "Menu" }) { return near }
        var level = topWindow(attrElement(e, kAXWindowAttribute)).map { [$0] } ?? []
        for _ in 0..<5 where !level.isEmpty {
            level = level.flatMap { roleOf($0) == "WebArea" || roleOf($0) == "Table" ? [] : Array(attrList($0, kAXChildrenAttribute).prefix(60)) }
            if level.count > 300 { break }
            if let m = level.first(where: { roleOf($0) == "Menu" }) { return m }
        }
        return nil
    }
    private func option(_ ref: Ref, of options: [String]) -> String? {
        guard case .name(let name) = ref else { return nil }
        if let known = mem.targets[name] { return known.role == "MenuItem" ? options.first { $0 == known.label } : nil }
        return options.first { !$0.isEmpty && $0.lowercased() == name.lowercased() }
    }

    /// The drop-down of a page that this is an option of.
    private func dropDown(around option: AXUIElement) -> AXUIElement? {
        var node = attrElement(option, kAXParentAttribute)
        for _ in 0..<4 { guard let n = node else { return nil }; if roleOf(n) == "PopUpButton" { return ["", nameOf(n)].contains(text(attr(n, kAXValueAttribute))) ? nil : n }; node = attrElement(n, kAXParentAttribute) }
        return nil
    }

    /// Click an option of a list that a step before opened. The browser closes the list when the act that opened it ends, and
    /// can be told to press an option without doing so: look, and open it again if need be.
    /// `item`: the very one, if it is known. Two can have the same name.
    private func pick(_ option: String, from e: AXUIElement, item: AXUIElement? = nil) throws {
        var e = e
        let alike = webOptions(e).filter { nameOf($0) == option }, twins = alike.count > 1
        if twins, let item, attached(item) {
            guard perform(item, kAXPressAction), settledFor(0.5, { text(attr(successor(e), kAXValueAttribute)).lowercased() == option.lowercased() }) else { throw CUError("more than one option is called \"\(option)\", and this one did not take the press", .several) }
            try closeList(successor(e))
            return
        }
        if twins { throw CUError("more than one option is called \"\(option)\": click the one you mean by its id, in the same act that opens the list", .several) }
        let shows = { e = self.successor(e); return text(attr(e, kAXValueAttribute)).lowercased() == option.lowercased() }
        if shows() { try closeList(e); return }  // Chromium takes the choice back when the chosen one is pressed again
        if let item = webOptions(e).first(where: { nameOf($0) == option }), perform(item, kAXPressAction), settledFor(0.5, shows) {
            // While the list is open it shows what is pointed at, and closing it can take that back.
            if try !closeList(e) || !settledFor(0.2, { !shows() }) { return }
        }
        if !shows() {
            try closeList(e)
            try choose(e, option)
        }
        try closeList(e)
        guard settledFor(0.5, shows) else { throw CUError("it still shows \"\(text(attr(e, kAXValueAttribute)))\"", .effect) }
    }

    /// The value can change with the list still open, and then the next click on it would close it.
    /// Whether it had to be closed.
    @discardableResult private func closeList(_ e: AXUIElement) throws -> Bool {
        let shut = { !self.listIsOpen(e) || self.webOptions(e).isEmpty }
        if settledFor(0.25, shut) { return false }
        try pressKey("escape", pid, keys: true)
        syncEvents()
        _ = settledFor(0.4, shut)
        return true
    }

    private func dateParts(_ e: AXUIElement, _ depth: Int = 4) -> [AXUIElement] {
        let kids = attrList(e, kAXChildrenAttribute)
        if kids.count > 30 || ["Table", "Outline", "List", "Browser"].contains(roleOf(e)) { return [] }  // no date looks like that
        return kids.flatMap { roleOf($0) == "Incrementor" ? [$0] : depth > 0 ? dateParts($0, depth - 1) : [] }
    }
    private func typePart(_ e: AXUIElement, _ digits: String) throws {
        listClosed()
        try focusField(e)
        typeKeys(digits, pid)
        syncEvents()
    }

    /// Set a date or time field from the usual ways to write one.
    private func setDate(_ e: AXUIElement, _ said: String) throws {
        let s = said.trimmingCharacters(in: .whitespaces)
        func read(_ format: String) -> Date? { let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.isLenient = false; f.dateFormat = format; return f.date(from: s) }
        let local = DateFormatter(); local.dateStyle = .short; local.timeStyle = .none; local.isLenient = false
        let whole = NSRange(location: 0, length: (s as NSString).length)
        guard let date = ["yyyy-MM-dd", "yyyy-MM-dd'T'HH:mm", "yyyy-MM-dd HH:mm", "HH:mm", "HH:mm:ss", "h:mm a", "h:mma"].lazy.compactMap(read).first ?? local.date(from: s)
            ?? (try? NSDataDetector(types: NSTextCheckingResult.CheckingType.date.rawValue))?.firstMatch(in: s, range: whole).flatMap({ $0.range == whole ? $0.date : nil })
        else { throw CUError("cannot read \"\(s)\" as a date or time: write 2027-03-14 or 14:30") }
        var e = e
        let same = { e = self.successor(e); return (attr(e, kAXValueAttribute) as? Date).map { abs($0.timeIntervalSince(date)) < 60 || Calendar.current.isDate($0, inSameDayAs: date) && !s.contains(":") } ?? false }
        if attr(e, kAXValueAttribute) is Date, setAttr(e, kAXValueAttribute, date as CFDate), settledFor(0.3, same) { return }
        let parts = dateParts(e), c = Calendar(identifier: .gregorian).dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        guard !parts.isEmpty else { throw CUError("this date field cannot be set; click it and type") }
        // The half of the day has a name, or only letters where the others have numbers.
        func isHalf(_ part: AXUIElement) -> Bool { nameOf(part).uppercased().hasPrefix("AM") || ["am", "pm"].contains((attrString(part, kAXValueDescriptionAttribute) ?? "").lowercased()) }
        let half = parts.contains(where: isHalf)
        // In a language we cannot read, the parts of a date are at least in the order that is usual there.
        let order = (DateFormatter.dateFormat(fromTemplate: "yMd", options: 0, locale: .current) ?? "dMy").reduce(into: "") { if "yMd".contains($1), !$0.contains($1) { $0.append($1) } }
        var typed: [(part: AXUIElement, number: Int)] = []
        func put(_ part: AXUIElement, _ n: Int, _ format: String = "%02d") throws { try typePart(part, String(format: format, n)); typed.append((part, n)) }
        for (i, part) in parts.enumerated() {
            let name = isHalf(part) ? "am" : nameOf(part).lowercased(), known = ["year", "month", "day", "hour", "minute", "second", "am"].first { name.hasPrefix($0) }
            let kind = known ?? (parts.count == 3 && i < order.count ? ["y": "year", "M": "month", "d": "day"][String(Array(order)[i])] : nil)
            switch kind {
            case "year": try put(part, c.year!, "%04d")
            case "month": try put(part, c.month!)
            case "day": try put(part, c.day!)
            case "hour": try put(part, half ? (c.hour! + 11) % 12 + 1 : c.hour!)
            case "minute": try put(part, c.minute!)
            case "second": try put(part, c.second!)
            case "am": try typePart(part, c.hour! < 12 ? "a" : "p")
            default: break
            }
        }
        // Not every page gives the value of the whole field, but its parts say what they hold.
        let took = { if let last = typed.last?.part { nudge(self.pid, self.successor(last)) }; return typed.allSatisfy { Int(text(attr(self.successor($0.part), kAXValueAttribute))) == $0.number } }
        // A busy page can lose a digit.
        if !typed.isEmpty, !settledFor(isWeb(e) && isChromium(pid) ? 2.5 : 0.6, took) { for t in typed where Int(text(attr(successor(t.part), kAXValueAttribute))) != t.number { try typePart(successor(t.part), String(format: t.number > 99 ? "%04d" : "%02d", t.number)) } }
        if typed.isEmpty || !settledFor(0.6, took) { throw CUError("the field did not take it: it reads " + parts.map { "\(nameOf($0)) \"\(text(attr($0, kAXValueAttribute)))\"" }.joined(separator: ", "), .effect) }
    }

    private func settledFor(_ seconds: Double, _ ok: () -> Bool) -> Bool {
        // Time in which the app was too busy to answer is no time it had to do what it was asked.
        let began = CACurrentMediaTime(), chromium = isChromium(pid) && !isFront(pid)
        var stop = began + seconds, nudged = 0.0, before = began
        let last = stop + 3
        repeat {
            let asked = CACurrentMediaTime()
            if ok() { return true }
            let took = CACurrentMediaTime() - asked
            if took > 0.15 { stop = min(last, stop + took) } else if isSilent(pid) { stop = min(last, stop + CACurrentMediaTime() - before) }
            before = CACurrentMediaTime()
            // Most things are there within a few ms: look often at first, and ask a page that nobody sees to tell what is new.
            if chromium, CACurrentMediaTime() - nudged > 0.04 {
                let asked = CACurrentMediaTime()
                nudge(pid)
                nudged = CACurrentMediaTime()
                if nudged - asked > 0.15 { stop = min(last, stop + nudged - asked) }
            }
            nap(min(0.02, max(0.003, (CACurrentMediaTime() - began) * 0.15)))
        } while CACurrentMediaTime() < stop
        return ok()
    }

    /// What Chromium has not told yet about a page out of sight is not lost: written once more it would stand there twice.
    /// `old`: what the box read before.
    private func told(_ e: AXUIElement, _ old: String?, _ seconds: Double, _ ok: () -> Bool) -> Bool {
        guard isWeb(e), isChromium(pid) else { return settledFor(seconds, ok) }
        let stop = CACurrentMediaTime() + max(seconds, 2.5)
        var gone = false  // drawn anew: this one says nothing any more
        while true {
            nudge(pid, e)
            if settledFor(0.25, { if ok() { return true }; gone = isGone(e); return gone }) { return !gone }
            if CACurrentMediaTime() > stop - (textNow(e) == old ? 0 : max(0, 2.5 - max(seconds, 1.3))) { return false }
            nudge(pid, e)
        }
    }
    private func patience(_ e: AXUIElement, _ old: String?, _ seconds: Double) -> Double { isChromium(pid) ? textNow(e) == old ? 2.5 : max(seconds, 1.3) : seconds }

    /// Text without what the system makes of it: no curly quotes, long dashes or capitals.
    private func plain(_ s: String) -> String {
        var t = s.lowercased()
        for (fancy, simple) in [("\u{2018}", "'"), ("\u{2019}", "'"), ("\u{201C}", "\""), ("\u{201D}", "\""), ("\u{2014}", "--"), ("\u{2013}", "--"), ("\u{2026}", "..."), ("\r", "\n"), ("\u{00A0}", " ")] { t = t.replacingOccurrences(of: fancy, with: simple) }
        return t
    }
    private func chosenRange(_ e: AXUIElement) -> NSRange? {
        guard let r = patiently(e, kAXSelectedTextRangeAttribute), CFGetTypeID(r) == AXValueGetTypeID() else { return nil }
        var range = CFRange()
        return AXValueGetValue(r as! AXValue, .cfRange, &range) && range.location >= 0 ? NSRange(location: range.location, length: range.length) : nil
    }

    /// A page that is frozen while keys are on their way can lose all or some of them. They are typed again, and only if that explains what
    /// the box reads: what stood around the place is still there, and what is at the place is a part of what was sent, in its order.
    private func makeGood(_ s: String, in typedIn: AXUIElement, after before: String, at place: NSRange) throws {
        let old = before as NSString
        guard isWeb(typedIn), !s.isEmpty, !s.contains("\t"), attrString(typedIn, kAXSubroleAttribute) != "AXSecureTextField", NSMaxRange(place) <= old.length else { return }
        let head = old.substring(to: place.location), chosen = old.substring(with: place), tail = old.substring(from: NSMaxRange(place)), lines = s.filter(\.isNewline).count
        /// Where the new text stands, if some of it is missing.
        func short() -> NSRange? {
            guard let now = textNow(typedIn) as NSString?, attached(typedIn) else { return nil }
            let from = (head as NSString).length, length = now.length - from - (tail as NSString).length
            guard length >= 0, now.hasPrefix(head), now.hasSuffix(tail) else { return nil }
            let new = now.substring(with: NSRange(location: from, length: length))
            guard plain(new) != plain(s) else { return nil }
            var rest = Substring(plain(chosen) + plain(s))
            for c in plain(new) { guard let i = rest.firstIndex(of: c) else { return nil }; rest = rest[rest.index(after: i)...] }
            // A line end sends the message in many a chat, and what is left then is not what was lost.
            if lines > 0, new.filter(\.isNewline).count < lines, chosen.isEmpty || !new.hasPrefix(chosen) { return nil }
            // An editor that draws its text itself takes the keys in a box nobody sees, which stays empty.
            if now.length == 0, frame(typedIn).map({ $0.width < 40 || $0.height < 12 }) ?? true { return nil }
            return NSRange(location: from, length: length)
        }
        for _ in 0..<2 {
            guard short() != nil else { return }
            // Late is not lost: the page has to have come to rest first.
            var last = textNow(typedIn), since = CACurrentMediaTime()
            let stop = since + 6
            while CACurrentMediaTime() - since < patience(typedIn, before, 0.7), CACurrentMediaTime() < stop {
                nap(0.03)
                nudge(pid, typedIn)
                let asked = CACurrentMediaTime(), now = textNow(typedIn)
                since += CACurrentMediaTime() - asked
                if now != last { last = now; since = CACurrentMediaTime() }
            }
            guard let gap = short() else { return }
            if !hasCaret(typedIn) { _ = setAttr(typedIn, kAXFocusedAttribute, kCFBooleanTrue) }
            guard hasCaret(typedIn), (try? setSelection(typedIn, gap)) != nil, settledFor(0.3, { chosenRange(typedIn) == gap }) else { return }
            typeKeys(s, pid)
            syncEvents()
            if textNow(typedIn) == last { return }  // the page wants it so: a box for five signs, or for digits only
            plainly(s, in: typedIn, after: last ?? before, over: (last as NSString?)?.substring(with: gap) ?? "")
        }
    }

    /// Safari's engine looks at what is put in as well, and only leaves single signs alone that are typed: so one after the other is typed over.
    private func straighten(_ e: AXUIElement, _ want: String) -> Bool {
        for _ in 0..<12 {
            guard let now = attrString(e, kAXValueAttribute), now != want, let (at, sign) = firstOdd(now, want), (try? setSelection(e, at)) != nil else { break }
            syncEvents()
            typeKeys(sign, pid)
            syncEvents()
            _ = settledFor(0.25) { attrString(e, kAXValueAttribute) != now }
        }
        _ = settledFor(0.15) { attrString(e, kAXValueAttribute) != want }  // the last one may be looked at yet
        return attrString(e, kAXValueAttribute) == want
    }
    /// The first sign that is not what it was to be, and what belongs there.
    private func firstOdd(_ now: String, _ want: String) -> (NSRange, String)? {
        let fancy: [Character: String] = ["\u{2018}": "'", "\u{2019}": "'", "\u{201C}": "\"", "\u{201D}": "\"", "\u{2014}": "--", "\u{2013}": "--", "\u{2026}": "..."]
        var i = now.startIndex, rest = Substring(want)
        while i < now.endIndex {
            let c = now[i]
            if rest.first == c { rest = rest.dropFirst(); i = now.index(after: i); continue }
            let place = NSRange(i..<now.index(after: i), in: now)
            if let sign = fancy[c], rest.hasPrefix(sign) { return (place, sign) }
            guard let w = rest.first, w.lowercased() == c.lowercased() else { return nil }
            return (place, String(w))
        }
        return nil
    }
    /// With the caret right behind a word that begins a sentence, Safari's engine makes its first letter a capital only when nobody has
    /// typed for half a second, or when the caret leaves: long after it was looked at here. Put in anew without keys, the word stays.
    /// `length`: how long the text is once every key has arrived. Before that nothing may move, or the rest lands elsewhere.
    private func keepWord(_ e: AXUIElement, length: Int) {
        guard isWeb(e), !isChromium(pid), textRoles.contains(roleOf(e)), attrString(e, kAXSubroleAttribute) != "AXSecureTextField",
              settledFor(0.4, { (textNow(e) as NSString?)?.length == length }), let now = textNow(e) as NSString?,
              let caret = chosenRange(e), caret.length == 0, caret.location <= now.length else { return }
        let ahead = now.substring(to: caret.location), word = String(ahead.reversed().prefix { $0.isLetter || $0 == "'" }.reversed())
        guard let first = word.first, first.isLowercase, ahead.dropLast(word.count).last(where: { $0 == "\n" || !$0.isWhitespace }).map({ ".!?\n".contains($0) }) ?? true else { return }
        let place = NSRange(location: caret.location - (word as NSString).length, length: (word as NSString).length)
        guard (try? setSelection(e, place)) != nil else { return }
        if swap(place, for: word, in: e) { _ = settledFor(0.2) { chosenRange(e) == caret } }
        if chosenRange(e) != caret { try? setSelection(e, caret) }
    }
    /// The system makes quotes curly, two dashes one and the first letter a capital while somebody types. What was asked for is put in
    /// the place of that, and of nothing else.
    private func plainly(_ s: String, in typedIn: AXUIElement, after before: String, over chosen: String) {
        let e = successor(typedIn)
        defer { keepWord(e, length: (before as NSString).length - (chosen as NSString).length + (s as NSString).length) }
        // Chromium does no such thing: there it was the page's own doing.
        guard !isChromium(pid), attached(e), let now = textNow(e) as NSString?, !(now as String).contains(s) else { return }
        // What is new in the box lies between what it began with and what it ended with before.
        let old = before as NSString, room = min(old.length - (chosen as NSString).length, now.length)
        guard room >= 0 else { return }
        var head = 0, tail = 0
        while head < room, old.character(at: head) == now.character(at: head) { head += 1 }
        while tail < room - head, old.character(at: old.length - 1 - tail) == now.character(at: now.length - 1 - tail) { tail += 1 }
        let new = NSRange(location: head, length: now.length - head - tail)
        guard new.length > 0, plain(now.substring(with: new)) == plain(s), now.substring(with: new) != s else { return }
        let want = now.replacingCharacters(in: new, with: s)
        if !isWeb(e), (try? setSelection(e, new)) != nil, insertText(s, into: e), settledFor(0.4, { attrString(e, kAXValueAttribute) == want }) { return }
        if isWeb(e), straighten(e, want) { return (try? setSelection(e, NSRange(location: new.location + (s as NSString).length, length: 0))) ?? () }
        notes.append("the app changed what was typed: it reads \"\(clip((attrString(e, kAXValueAttribute) ?? now as String), 60))\"")
    }

    /// The field to edit: the one named, or the one that has the text when the text itself was given as the name.
    private func holder(of find: String, _ ref: Ref) throws -> AXUIElement {
        guard case .name(let name) = ref, name == find || find.contains(name) || name.contains(find), memory(pid).targets[name] == nil else { return try element(ref) }
        let fields = read(ReadOptions(words: wordsFor(find))).entries.compactMap { e -> AXUIElement? in
            guard ["TextArea", "TextField", "SearchField", "ComboBox"].contains(e.role), case .element(let x)? = e.target else { return nil }
            return attrString(x, kAXValueAttribute)?.contains(find) == true ? x : nil
        }
        let focused = attrElement(appElement(pid), kAXFocusedUIElementAttribute)
        if let e = fields.first(where: { same($0, focused) }) ?? (fields.count == 1 ? fields[0] : nil) { return e }
        return try element(ref)
    }

    private func places(of find: String, in text: NSString) -> [NSRange] {
        var found: [NSRange] = [], from = 0
        while from < text.length {
            let r = text.range(of: find, options: [], range: NSRange(location: from, length: text.length - from))
            guard r.location != NSNotFound, r.length > 0 else { break }
            found.append(r)
            from = r.location + r.length
        }
        return found
    }

    private func setSelection(_ e: AXUIElement, _ r: NSRange) throws {
        var cf = CFRange(location: r.location, length: r.length)
        guard setAttr(e, kAXSelectedTextRangeAttribute, AXValueCreate(.cfRange, &cf)!) else { throw CUError("text range is not selectable here") }
    }

    /// Safari's engine has a way of its own to put one text in the place of another: the page hears of it, what is around it keeps its
    /// looks, and nothing is corrected. The place is the selection.
    private func swap(_ place: NSRange, for s: String, in e: AXUIElement) -> Bool {
        guard settledFor(0.3, { chosenRange(e) == place }), let marked = attr(e, "AXSelectedTextMarkerRange") else { return false }
        var page = e
        while roleOf(page) != "WebArea" { guard let up = attrElement(page, kAXParentAttribute) else { return false }; page = up }
        let how: [String: Any] = ["AXTextOperationType": "TextOperationReplace", "AXTextOperationMarkerRanges": [marked], "AXTextOperationReplacementString": s, "AXTextOperationSmartReplace": false]
        var answer: AnyObject?
        return AXUIElementCopyParameterizedAttributeValue(page, "AXTextOperation" as CFString, how as CFDictionary, &answer) == .success
    }

    private func replaceText(_ e: AXUIElement, find: String, with: String, all: Bool) throws {
        guard let whole = attrString(e, kAXValueAttribute) as NSString? else { throw CUError("element has no text") }
        let found = places(of: find, in: whole)
        guard !found.isEmpty else { throw CUError("\"\(clip(find, 60))\" not found in text") }
        try focusField(e)
        // From the last to the first, so the places still ahead stay where they were.
        for (done, r) in (all ? found.reversed() : [found[0]]).enumerated() {
            guard CACurrentMediaTime() < deadline, !session.isCancelled else { throw CUError("stopped after the last \(done) of \(found.count) places; read the text before going on") }
            try setSelection(e, r)
            // Replacing the selection keeps the surrounding formatting; typing is the fallback.
            let before = attrString(e, kAXValueAttribute)
            if isWeb(e), !isChromium(pid), swap(r, for: with, in: e), settledFor(0.4, { attrString(e, kAXValueAttribute) != before }) || with == find { continue }
            // A page can say that it took it and leave everything as it was: in Chromium every one does, so there it is typed at once.
            if !(isWeb(e) && isChromium(pid)), insertText(with, into: e), !isWeb(e) || with == find || told(e, before, 0.4, { attrString(e, kAXValueAttribute) != before }) { continue }
            if with.isEmpty { try pressKey("delete", pid, keys: true) } else { try typeOver(with) }
            if all { syncEvents(); _ = settledFor(0.3) { attrString(e, kAXValueAttribute) != before } }
        }
        // A page can take a piece late, after it was typed as well, and the system can put a capital where a sentence starts.
        if isWeb(e) {
            let want = NSMutableString(string: whole)
            for r in (all ? found.reversed() : [found[0]]) { want.replaceCharacters(in: r, with: with) }
            if !told(e, whole as String, 0.4, { attrString(e, kAXValueAttribute) == want as String }), roleOf(e) == "TextField" || roleOf(e) == "TextArea" { try put(e, want as String) }
            if !isChromium(pid), textRoles.contains(roleOf(e)), settledFor(0.15, { attrString(e, kAXValueAttribute) != want as String }) { _ = straighten(e, want as String) }
        }
        guard with == find || settledFor(0.5, { attrString(e, kAXValueAttribute) != whole as String }) else { throw CUError("the app did not take it: the text is as before") }
        if all { notes.append("replaced \"\(clip(find, 40))\" in \(found.count) place\(found.count == 1 ? "" : "s")") }
        else if found.count > 1 { notes.append("\"\(clip(find, 40))\" occurs \(found.count) times; replaced the first (all:true replaces every one)") }
    }

    /// Choose words in a text, a whole text, or a row.
    private func select(_ ref: Ref, _ find: String?) throws {
        var words = find
        if words == nil, case .name(let name) = ref, mem.targets[name] == nil { words = name }
        let e = try words.map { try holder(of: $0, ref) } ?? element(ref)
        guard textRoles.contains(roleOf(e)), let whole = attrString(e, kAXValueAttribute) as NSString? else {
            if find != nil { throw CUError("this is not a text field, so no words can be selected in it") }
            try askBeforePressing(.element(e), ref)
            return try click(.element(e), right: false, count: 1, mods: [])
        }
        workIn(e)
        let found = words.map { places(of: $0, in: whole) } ?? []
        if let find, found.isEmpty { throw CUError("\"\(clip(find, 60))\" not found in text") }
        try focusField(e)
        let want = found.first ?? NSRange(location: 0, length: whole.length)
        try setSelection(e, want)
        guard settledFor(0.4, { (attrString(e, kAXSelectedTextAttribute) as NSString?)?.length == want.length }) else { throw CUError("the app did not select it") }
        if found.count > 1 { notes.append("\"\(clip(words!, 40))\" occurs \(found.count) times; selected the first (a longer piece of the text picks another)") }
    }

    // MARK: Scrolling and waiting

    private func scroll(_ ref: Ref?, _ move: ScrollMove) throws {
        let t: Target
        if let ref { t = try resolve(ref) } else { t = .element(try frontWindow()) }
        switch move {
        case .by(let dx, let dy): let p = try point(t); scrollAt(p, pid, ground(of: t, at: p), dx: dx, dy: dy)
        case .to(let fraction):
            guard case .element(var e) = t else { throw CUError("scroll to needs an element") }
            for _ in 0..<12 {
                if let bar = attrElement(e, kAXVerticalScrollBarAttribute) {
                    if setAttr(bar, kAXValueAttribute, fraction as CFNumber) { return }
                    break
                }
                guard let up = attrElement(e, kAXParentAttribute) else { break }
                e = up
            }
            let p = try point(t)
            for _ in 0..<12 { scrollAt(p, pid, ground(of: t, at: p), dx: 0, dy: fraction < 0.5 ? 100 : -100) }
        }
    }

    private func pause(_ seconds: Double) {
        let stop = CACurrentMediaTime() + seconds
        while CACurrentMediaTime() < stop && !session.isCancelled { nap(min(0.05, max(0.001, stop - CACurrentMediaTime()))) }
    }

    /// A check: true now or within `timeout`, else the act stops here and says what was there instead.
    private func expect(_ ref: Ref, _ value: Any?, gone: Bool, timeout: Double) throws {
        guard case .name(let name) = ref else { throw CUError("expect takes an id, a label or text") }
        guard let value else { return try waitFor(name, gone: gone, timeout: timeout) }
        let want: [String]
        switch value {
        case let n as NSNumber where CFGetTypeID(n) == CFBooleanGetTypeID(): want = [n.boolValue ? "1" : "0"]
        case let n as NSNumber: want = [n.stringValue]
        default: want = ["\(value)".replacingOccurrences(of: "⏎", with: "\n")]
        }
        let stop = min(deadline, CACurrentMediaTime() + timeout)
        var was = "", found = false, several: [Entry] = []
        let known = mem.targets[name]?.element.map { [$0] } ?? []
        repeat {
            let snap = read(ReadOptions(words: known.isEmpty ? wordsFor(name) : [], also: known)), entries = snap.entries
            several = []
            var entry = entries.first { $0.id == name }
            if entry == nil { switch Act.match(name, in: entries, whole: snap.searchCut) { case .one(let e): entry = e; case .many(let all): several = all; case .none: break } }
            if let entry, entry.target != nil {
                found = true
                was = entry.value
                if was.isEmpty, !Act.valueRoles.contains(entry.role) || entry.role == "Image" { was = entry.label }  // an empty field is empty, whatever it is called
                if want.contains(where: { $0.lowercased() == was.lowercased() }) { return }
                if let a = Double(was), let b = Double(want[0]), abs(a - b) < 1e-6 { return }
            }
            nap(0.05)
        } while CACurrentMediaTime() < stop && !session.isCancelled
        if !several.isEmpty { throw CUError("\"\(name)\" fits \(several.count) things, use the id of the one you mean: " + choices(several), .several) }
        throw CUError(found ? "expected \(name) to be \"\(want[0])\" but it is \(was.isEmpty ? "empty" : "\"\(clip(was, 120))\"")" : "expected \(name) to be \"\(want[0])\" but it is not on screen")
    }

    /// Is this in a row that a long table or list has scrolled out of view?
    private func inTable(_ q: String, within limit: Double) -> Bool { goesOn && far(q, limit).there }
    /// `sure`: every row was looked at.
    private func far(_ q: String, _ limit: Double) -> (there: Bool, sure: Bool) {
        let snap = read(ReadOptions(search: q, first: true, searchLimit: limit, budget: limit + 1))
        return (snap.entries.contains { $0.id != nil && $0.says(q) }, !snap.short)
    }

    /// `new`: something was just pressed, so text that was there all along ("Open Sheet" while waiting for "Sheet")
    /// is most likely not what it should bring. Look a little longer for something new, then settle for it and say so.
    private func waitFor(_ wanted: String, gone: Bool, timeout: Double, new: Bool = false) throws {
        let q = wanted.lowercased(), began = CACurrentMediaTime()
        let stop = min(deadline, began + timeout)
        var unreadable = false
        var searched = CFTimeInterval(0), there = Set(places().map(ElementKey.init)), asking: (e: AXUIElement, since: CFTimeInterval)?
        if let shown = placesBefore { there = shown }
        // An id is that element, not text that happens to read "e1".
        let known = mem.targets[wanted]
        let hit = { (e: Entry) in known != nil ? e.id == wanted : e.says(q) }
        // What has been seen as a button or a line of text is not waited for in every row of a list beside it.
        let elsewhere = gone && mem.targets.values.contains { $0.role != "Row" && !$0.text.contains("[r") && $0.says(q) }
        repeat {
            let snap = read(ReadOptions(words: known == nil ? wordsFor(q) : [], also: known?.element.map { [$0] } ?? [])), hits = snap.entries.filter(hit)
            unreadable = gone && hits.isEmpty && snap.unreadablePage
            // Out of view is not gone.
            if gone, hits.isEmpty, known == nil, !unreadable {
                if snap.cut || snap.partial && !snap.unanswered { throw CUError("cannot tell whether \"\(clip(wanted, 60))\" is gone: this window has more in it than is read") }
                let rest = goesOn && !elsewhere ? far(q, 2.5) : (false, true)
                if !rest.0, !rest.1 { notes.append("\"\(clip(wanted, 60))\" is not in view, but not every row of the long list was looked at for it; the same again goes on from there") }
                if rest.0 { waitedInVain = true; throw CUError("\"\(clip(wanted, 60))\" is still there, further down a list and out of view") }
            }
            // A row can be scrolled out of view and still be there.
            if gone, hits.isEmpty, known?.role == "Row", case .element(let e)? = known?.target, attr(e, kAXRoleAttribute) != nil { nap(0.05); continue }
            // What was waited for is the name of a window that our steps opened, and that is where the next ones belong.
            if !gone, known == nil, mayOpen, hits.isEmpty || hits.allSatisfy({ $0.text.hasPrefix("# other windows") }), appTurn(pid).handovers == handovers,
               let w = windowList(appElement(pid)).first(where: { w in !there.contains(ElementKey(w)) && !same(w, mem.window) && (attrString(w, kAXTitleAttribute) ?? "").lowercased().contains(q) }) { work(in: w); return }
            // An app that is too busy to answer shows nothing, which does not mean that it is gone.
            if gone != hits.isEmpty || unreadable || gone && snap.unanswered && !app.isTerminated { /* not yet */ } else if gone || !new { return } else {
                guard let old = hits.first, !hits.contains(where: { menuAsked && $0.role == "MenuItem" }), hits.allSatisfy({ e in e.id.map { start[$0] == e.text } ?? false }) else { return }
                if CACurrentMediaTime() - began > min(1, timeout * 0.8) { notes.append("\"\(wanted)\" was already on screen before these steps: \(old.line)"); return }
            }
            // A question often does not show the name of its command: what was waited for is there all the same.
            if hits.isEmpty, !gone, let asked = question, asked.command.lowercased().contains(q) || q.contains(asked.command.lowercased()), places().contains(where: { !asked.there.contains(ElementKey($0)) }) {
                notes.append("what \"\(asked.command)\" asks is open, and does not show that name"); return
            }
            if !gone, hits.isEmpty, let q = places().first(where: isQuestion) {
                if asking.map({ !same($0.e, q) }) ?? true { asking = (q, CACurrentMediaTime()) }
                // One that was open before may only be saying what the app is doing: that gets longer.
                if CACurrentMediaTime() - asking!.since > (there.contains(ElementKey(q)) ? 2.5 : 1.2) { waitedInVain = true; throw CUError("\"\(clip(wanted, 60))\" did not appear, because the app asks something first: answer that") }
            } else { asking = nil }
            let seen = CACurrentMediaTime()
            // In a long table it may have arrived out of view: look at the likeliest rows now, at all of them before giving up.
            if hits.isEmpty, !gone, known == nil, seen - began > 0.4, lastChange(pid) > searched || searched == 0 { searched = seen; if inTable(q, within: 0) { return } }
            while CACurrentMediaTime() < min(stop, seen + 0.25) && lastChange(pid) < seen { nap(0.015) }
        } while CACurrentMediaTime() < stop && !session.isCancelled
        guard !session.isCancelled else { throw CUError("stopped") }
        if unreadable { throw CUError("cannot tell whether \"\(clip(wanted, 60))\" is gone: the page cannot be read yet") }
        if !gone, known == nil, inTable(q, within: min(2, timeout * 0.4)) { return }
        waitedInVain = true
        throw CUError("\"\(wanted)\" \(gone ? "is still" : "did not appear") on screen after \(Int(timeout)) s")
    }

    /// Wait until the app has finished reacting, then read it once (waits out spinners and page loads up to 4 s).
    /// If nothing changed at first, give a slow app a little longer before saying so.
    func settle(comparedTo before: Snapshot) -> Snapshot {
        syncEvents()
        waitQuiet(pid, atMost: 0.4)
        var snap = read()
        if filled != nil, !snap.entries.contains(where: { e in ["MenuItem", "Row", "ListItem", "Button", "Link"].contains(e.role) && !e.label.isEmpty && !offered.contains(e.role + e.label) && !offered.contains(e.id ?? "") }) {
            leaveBox()
            waitQuiet(pid, atMost: 0.3)
            snap = read()
        }
        leave(done: true)
        let start = CACurrentMediaTime()
        // A new page whose title came before its content.
        let title = { let d = diff(before, snap); return !d.isEmpty && d.split(separator: "\n").allSatisfy { $0.hasPrefix("#") } }
        while title() && CACurrentMediaTime() - start < 1.2 && CACurrentMediaTime() < deadline { nap(0.05); snap = read() }
        snap = loaded(pid, snap, by: min(start + 4, deadline)) { hasQuit(app) ? nil : read() }
        // A new file or folder is listed a moment before its name is.
        while snap.entries.contains(where: { $0.role == "Row" && $0.label.isEmpty && $0.text.hasSuffix("*selected") }) && CACurrentMediaTime() - start < 1 { nap(0.05); snap = read() }
        // A menu that was just used takes a moment to fade out, and on a busy Mac only does what was chosen after that.
        // The menu can belong to the app or to what was clicked for it, as with SwiftUI.
        let itemThere = { self.itemPressed.map { i in snap.entries.contains { $0.element.map { same($0, i) } ?? false } } ?? false }
        while menuPressed && (snap.entries.contains(where: { $0.text == "# open menu" }) || itemThere()) && CACurrentMediaTime() - start < (choicePressed ? 2 : 0.6) { nap(0.05); snap = read() }
        // Finder lists files that were pasted or moved about a second later.
        while !waitedInVain && !hasQuit(app) && diff(before, snap).isEmpty && CACurrentMediaTime() - start < (commanded ? 1.6 : confirmed ? 0.1 : 0.5) {
            nap(0.05)
            if lastChange(pid) > snap.takenAt || CACurrentMediaTime() - start > 0.4 { snap = read() }
        }
        return snap
    }
}

/// Returns once the app has been quiet for 25 ms (or right away-ish if it sends no notifications).
func waitQuiet(_ pid: pid_t, atMost limit: Double) {
    if isChromium(pid), !isFront(pid) { nudge(pid) }  // so that it tells now what the next look is for
    guard watch(pid) else { nap(0.05); return }
    let start = CACurrentMediaTime()
    while CACurrentMediaTime() - start < limit {
        nap(0.004)
        let now = CACurrentMediaTime()
        if now - start > 0.012 && now - lastChange(pid) > 0.025 { return }
    }
}
