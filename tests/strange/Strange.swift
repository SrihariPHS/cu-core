// CuStrange: controls and documents built in ways the engine has never been told about. One look at a time ($CU_STRANGE),
// each an app of its own to whoever drives it. What really happened goes to $CU_FIXTURE_LOG as JSON.
import AppKit
import WebKit

let kind = ProcessInfo.processInfo.environment["CU_STRANGE"] ?? "lists"
let logPath = ProcessInfo.processInfo.environment["CU_FIXTURE_LOG"] ?? NSTemporaryDirectory() + "cu-strange.json"
var state: [String: Any] = [:]
func note(_ k: String, _ v: Any) { state[k] = v; try? JSONSerialization.data(withJSONObject: state).write(to: URL(fileURLWithPath: logPath), options: .atomic) }

func item(_ menu: NSMenu, _ title: String, _ action: Selector?, _ key: String, _ target: AnyObject? = nil) { let i = menu.addItem(withTitle: title, action: action, keyEquivalent: key); i.target = target }
/// The menus in another language: nothing may depend on English names.
func menus() {
    let bar = NSMenu(); func menu(_ t: String) -> NSMenu { let i = NSMenuItem(); let m = NSMenu(title: t); i.submenu = m; bar.addItem(i); return m }
    let app = menu("CuStrange"); item(app, "Beenden", #selector(NSApplication.terminate(_:)), "q")
    let file = menu("Ablage"); item(file, "Neu", #selector(NSDocumentController.newDocument(_:)), "n"); item(file, "Sichern …", #selector(NSDocument.save(_:)), "s"); item(file, "Fenster zumachen", #selector(NSWindow.performClose(_:)), "w")
    let edit = menu("Bearbeiten"); item(edit, "Widerrufen", Selector(("undo:")), "z"); item(edit, "Kopieren", #selector(NSText.copy(_:)), "c"); item(edit, "Einsetzen", #selector(NSText.paste(_:)), "v"); item(edit, "Alles auswählen", #selector(NSText.selectAll(_:)), "a")
    NSApp.mainMenu = bar
}
func editor(_ frame: NSRect) -> (NSScrollView, NSTextView) {
    let s = NSTextView.scrollableTextView(); s.frame = frame; s.autoresizingMask = [.width, .height]; let t = s.documentView as! NSTextView
    t.allowsUndo = true; t.isRichText = false; t.setAccessibilityLabel("Text"); return (s, t)
}

/// A classic document: no autosave, so what is not saved is only in the window.
@objc(Paper) final class Paper: NSDocument {
    var text: NSTextView!, words = ""
    override class var autosavesInPlace: Bool { false }
    override class var readableTypes: [String] { ["public.plain-text"] }
    override class var writableTypes: [String] { ["public.plain-text"] }
    override func fileNameExtension(forType t: String, saveOperation: NSDocument.SaveOperationType) -> String? { "txt" }
    override func makeWindowControllers() {
        let w = NSWindow(contentRect: NSRect(x: 240, y: 240, width: 460, height: 260), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        let (s, t) = editor(w.contentView!.bounds); w.contentView!.addSubview(s); t.string = words; text = t; w.initialFirstResponder = t
        addWindowController(NSWindowController(window: w)); w.makeFirstResponder(t)
    }
    override func data(ofType: String) throws -> Data { Data(text.string.utf8) }
    override func read(from d: Data, ofType: String) throws { words = String(decoding: d, as: UTF8.self) }
    override func close() { note("closed", (state["closed"] as? Int ?? 0) + 1); super.close() }
}
final class Papers: NSDocumentController { override var defaultType: String? { "public.plain-text" }; override func documentClass(forType: String) -> AnyClass? { Paper.self } }

/// A window that keeps its own account of changes, by what can be undone, and asks in an alert of its own.
final class Homemade: NSObject, NSWindowDelegate {
    var windows: [NSWindow] = [], dirty = Set<NSWindow>(), made = 0
    @objc func newDocument(_ s: Any?) {
        made += 1
        let w = NSWindow(contentRect: NSRect(x: 260, y: 260, width: 460, height: 260), styleMask: [.titled, .closable], backing: .buffered, defer: false)
        w.isReleasedWhenClosed = false; w.title = "Zettel \(made)"; w.delegate = self; let (s, t) = editor(w.contentView!.bounds); w.contentView!.addSubview(s); windows.append(w); w.makeKeyAndOrderFront(nil); w.makeFirstResponder(t)
        NotificationCenter.default.addObserver(forName: .NSUndoManagerDidCloseUndoGroup, object: t.undoManager, queue: nil) { [weak self, weak w] _ in if let w { self?.dirty.insert(w) } }
    }
    func windowShouldClose(_ w: NSWindow) -> Bool {
        guard dirty.contains(w) else { note("closed", (state["closed"] as? Int ?? 0) + 1); return true }
        let a = NSAlert(); a.messageText = "Verwerfen?"; a.addButton(withTitle: "Behalten"); a.addButton(withTitle: "Wegwerfen")
        a.beginSheetModal(for: w) { if $0 == .alertSecondButtonReturn { self.dirty.remove(w); w.close() } }
        return false
    }
}

/// Pressed only by a real mouse, and says so to nobody but its label.
final class Painted: NSView {
    override var isFlipped: Bool { true }
    override func acceptsFirstMouse(for e: NSEvent?) -> Bool { true }
    override func mouseUp(with e: NSEvent) { note("painted", (state["painted"] as? Int ?? 0) + 1) }
    override func draw(_ r: NSRect) { NSColor.systemTeal.setFill(); bounds.fill(); ("Painted knob" as NSString).draw(at: NSPoint(x: 8, y: 8), withAttributes: [.foregroundColor: NSColor.white, .font: NSFont.systemFont(ofSize: 15)]) }
    override func isAccessibilityElement() -> Bool { true }
    override func accessibilityRole() -> NSAccessibility.Role? { .button }
    override func accessibilityLabel() -> String? { "Painted knob" }
}

final class Lists: NSObject, NSTableViewDataSource, NSTableViewDelegate, NSOutlineViewDataSource, NSOutlineViewDelegate, NSSearchFieldDelegate {
    // In no order at all, with gaps at the top, in the middle and at the end.
    let rows: [String] = { var r = (0..<4000).map { "part \(($0 * 2654435761) % 4001) of \(["mill", "loom", "kiln", "forge"][$0 % 4])" }; for i in [0, 1, 1999, 2000, 3999] { r[i] = "" }; return r }()
    let tree = ["Metals": ["Iron", "Copper", "Zinc"], "Woods": ["Oak", "Ash", "Elm"]]
    let table = NSTableView(), outline = NSOutlineView(), popover = NSPopover()
    func numberOfRows(in t: NSTableView) -> Int { rows.count }
    func tableView(_ t: NSTableView, viewFor c: NSTableColumn?, row: Int) -> NSView? { if t is NSOutlineView { return nil }; return NSTextField(labelWithString: rows[row]) }
    func tableViewSelectionDidChange(_ n: Notification) { if table.selectedRow >= 0 { note("row", rows[table.selectedRow]) } }
    func outlineView(_ o: NSOutlineView, numberOfChildrenOfItem i: Any?) -> Int { (i as? String).map { tree[$0]?.count ?? 0 } ?? tree.count }
    func outlineView(_ o: NSOutlineView, child n: Int, ofItem i: Any?) -> Any { (i as? String).map { tree[$0]![n] } ?? tree.keys.sorted()[n] }
    func outlineView(_ o: NSOutlineView, isItemExpandable i: Any) -> Bool { tree[i as! String] != nil }
    func outlineView(_ o: NSOutlineView, viewFor c: NSTableColumn?, item: Any) -> NSView? { NSTextField(labelWithString: item as! String) }
    func outlineViewSelectionDidChange(_ n: Notification) { note("leaf", outline.item(atRow: outline.selectedRow) as? String ?? "") }
    func controlTextDidChange(_ n: Notification) { if let f = n.object as? NSTextField { note(f.identifier!.rawValue, f.stringValue) } }
    @objc func said(_ c: NSControl) {
        let k = c.identifier!.rawValue
        switch c {
        case let s as NSSegmentedControl: note(k, s.label(forSegment: s.selectedSegment) ?? "")
        case let p as NSPopUpButton: note(k, p.titleOfSelectedItem ?? "")
        case let d as NSDatePicker: let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"; note(k, f.string(from: d.dateValue))
        case let s as NSSwitch: note(k, s.state == .on)
        case is NSSlider: note(k, c.integerValue)
        case let b as NSButton where k == "more": popover.show(relativeTo: b.bounds, of: b, preferredEdge: .maxY)
        case is NSButton: note(k, (state[k] as? Int ?? 0) + 1)
        default: note(k, c.stringValue)
        }
    }
    func open() {
        let w = NSWindow(contentRect: NSRect(x: 200, y: 200, width: 820, height: 520), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false); w.title = "Werkstatt"; w.isReleasedWhenClosed = false
        let v = w.contentView!
        func add<T: NSControl>(_ c: T, _ id: String, _ label: String, _ x: CGFloat, _ y: CGFloat, _ width: CGFloat = 200, _ h: CGFloat = 26) -> T { c.identifier = .init(id); c.setAccessibilityLabel(label); c.frame = NSRect(x: x, y: y, width: width, height: h); if !(c is NSTableView) { c.target = self; c.action = #selector(said) }; v.addSubview(c); return c }
        for (t, x, width) in [(table as NSTableView, CGFloat(10), CGFloat(250)), (outline, 270, 180)] {
            let s = NSScrollView(frame: NSRect(x: x, y: 10, width: width, height: 300)); s.hasVerticalScroller = true; s.documentView = t; v.addSubview(s)
            let c = NSTableColumn(identifier: .init("c")); c.width = width - 20; c.title = "Teil"; t.addTableColumn(c); if t === outline { outline.outlineTableColumn = c }; t.dataSource = self; t.delegate = self
        }
        let seg = add(NSSegmentedControl(labels: ["Left", "Middle", "Right"], trackingMode: .selectOne, target: nil, action: nil), "segment", "Align", 10, 470, 220); seg.selectedSegment = 0
        let combo = add(NSComboBox(), "combo", "Material", 240, 470); combo.addItems(withObjectValues: ["Glass", "Paper", "Stone"]); combo.delegate = nil
        let pop = add(NSPopUpButton(), "popup", "Finish", 460, 470); pop.addItems(withTitles: ["Matte", "Satin", "Gloss"])
        let date = add(NSDatePicker(), "date", "Due", 10, 430); date.datePickerElements = .yearMonthDay; date.dateValue = Date(timeIntervalSince1970: 1_700_000_000)
        _ = add(NSSwitch(), "switch", "Express", 240, 430, 60); let sl = add(NSSlider(value: 5, minValue: 0, maxValue: 200, target: nil, action: nil), "slider", "Heat", 460, 430); sl.isContinuous = true
        let field = add(NSTextField(), "field", "Maker", 10, 390); field.delegate = self
        let secure = add(NSSecureTextField(), "secret", "Passphrase", 240, 390); secure.delegate = self
        let find = add(NSSearchField(), "search", "Suche", 460, 390); find.delegate = self; find.sendsWholeSearchString = true
        let more = add(NSButton(title: "Mehr", target: nil, action: nil), "more", "Mehr", 10, 350, 100); _ = more
        let knob = Painted(frame: NSRect(x: 460, y: 340, width: 120, height: 34)); v.addSubview(knob)
        let inside = NSViewController(); inside.view = NSView(frame: NSRect(x: 0, y: 0, width: 200, height: 60)); let b = NSButton(title: "Im Popover", target: self, action: #selector(said)); b.identifier = .init("inside"); b.frame = NSRect(x: 20, y: 15, width: 150, height: 30); inside.view.addSubview(b); popover.contentViewController = inside; popover.behavior = .semitransient
        w.makeKeyAndOrderFront(nil); outline.reloadData(); table.reloadData()
    }
}

final class Delegate: NSObject, NSApplicationDelegate {
    let homemade = Homemade(), lists = Lists(); var page: NSWindow?
    func applicationShouldOpenUntitledFile(_ s: NSApplication) -> Bool { kind == "documents" }
    func applicationDidFinishLaunching(_ n: Notification) {
        note("ready", true)
        switch kind {
        case "homemade": homemade.newDocument(nil); NSApp.mainMenu!.item(at: 1)!.submenu!.item(at: 0)!.action = #selector(Homemade.newDocument(_:)); NSApp.mainMenu!.item(at: 1)!.submenu!.item(at: 0)!.target = homemade
        case "web":
            let w = NSWindow(contentRect: NSRect(x: 220, y: 160, width: 760, height: 640), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false); w.title = "WebKit"; w.isReleasedWhenClosed = false
            let view = WKWebView(frame: w.contentView!.bounds); view.autoresizingMask = [.width, .height]; w.contentView!.addSubview(view); view.load(URLRequest(url: URL(string: ProcessInfo.processInfo.environment["CU_PAGE"]!)!)); w.makeKeyAndOrderFront(nil); page = w
        case "lists": lists.open()
        default: break
        }
    }
}
let papers = Papers()  // the first one made is the app's
let app = NSApplication.shared, delegate = Delegate(); app.setActivationPolicy(.regular); app.delegate = delegate; menus(); app.run()
