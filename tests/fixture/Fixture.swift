// CuFixture: a disposable app covering the controls computer use has to handle.
// It writes what actually happened to $CU_FIXTURE_LOG (JSON), so tests check the app, not the tool's own report.
import AppKit
import SwiftUI

let logPath = ProcessInfo.processInfo.environment["CU_FIXTURE_LOG"] ?? NSTemporaryDirectory() + "cu-fixture.json"

final class Model: ObservableObject {
    @Published var name = "" { didSet { save() } }
    @Published var search = "" { didSet { save() } }
    @Published var notes = "alpha beta gamma" { didSet { save() } }
    @Published var agree = false { didSet { save() } }
    @Published var size = "Small" { didSet { save() } }
    @Published var volume = 20.0 { didSet { save() } }
    @Published var count = 0 { didSet { save() } }
    @Published var status = "Idle" { didSet { save() } }
    @Published var sheet = false { didSet { save() } }
    @Published var sheetText = "" { didSet { save() } }
    var canvas: [[String: Any]] = [] { didSet { save() } }
    var row = -1 { didSet { save() } }
    var rows: [Int] = [] { didSet { save() } }
    var rowDouble = -1 { didSet { save() } }
    var activations = 0 { didSet { save() } }
    var wheel = 0.0 { didSet { save() } }
    var deleted = "" { didSet { save() } }
    func save() {
        let d: [String: Any] = ["name": name, "search": search, "notes": notes, "agree": agree, "size": size, "volume": volume, "count": count,
                                "status": status, "sheet": sheet, "sheetText": sheetText, "canvas": canvas, "row": row, "rows": rows, "rowDouble": rowDouble,
                                "activations": activations, "wheel": wheel, "deleted": deleted, "recipient": Traps.recipient.stringValue, "fixed": Traps.fixed.stringValue]
        try? JSONSerialization.data(withJSONObject: d).write(to: URL(fileURLWithPath: logPath), options: .atomic)
    }
}
let model = Model()

/// Custom-drawn area with no accessibility children: only real mouse events reach it.
final class CanvasNSView: NSView {
    override var isFlipped: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    func add(_ kind: String, _ e: NSEvent) {
        let p = convert(e.locationInWindow, from: nil)
        model.canvas.append(["kind": kind, "x": Int(p.x), "y": Int(p.y), "clicks": e.type == .scrollWheel || e.type == .mouseMoved ? 0 : e.clickCount, "mods": Int(e.modifierFlags.intersection(.deviceIndependentFlagsMask).rawValue)])
    }
    override func mouseDown(with e: NSEvent) { add("down", e) }
    override func mouseUp(with e: NSEvent) { add("up", e) }
    override func mouseDragged(with e: NSEvent) { add("drag", e) }
    override func rightMouseDown(with e: NSEvent) { add("right", e) }
    override func scrollWheel(with e: NSEvent) { model.wheel += Double(e.scrollingDeltaY) }
    override func updateTrackingAreas() {
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: bounds, options: [.mouseMoved, .mouseEnteredAndExited, .activeAlways], owner: self))
    }
    override func mouseMoved(with e: NSEvent) { add("move", e) }
    override func draw(_ r: NSRect) {
        NSColor.systemIndigo.setFill(); bounds.fill()
        ("CANVAS TARGET" as NSString).draw(at: NSPoint(x: 20, y: 20), withAttributes: [.font: NSFont.boldSystemFont(ofSize: 22), .foregroundColor: NSColor.white])
    }
}
struct Canvas: NSViewRepresentable { func makeNSView(context: Context) -> CanvasNSView { CanvasNSView() }; func updateNSView(_ v: CanvasNSView, context: Context) {} }

final class TableSource: NSObject, NSTableViewDataSource, NSTableViewDelegate {
    func numberOfRows(in t: NSTableView) -> Int { 2000 }
    func tableView(_ t: NSTableView, viewFor c: NSTableColumn?, row: Int) -> NSView? {
        let f = NSTextField(labelWithString: c?.identifier.rawValue == "a" ? "Item \(row + 1)" : "\(row * 7 % 1000)"); return f
    }
    func tableViewSelectionDidChange(_ n: Notification) { let t = n.object as! NSTableView; model.row = t.selectedRow + 1; model.rows = t.selectedRowIndexes.map { $0 + 1 } }
    @objc func dbl(_ t: NSTableView) { model.rowDouble = t.clickedRow + 1 }
}
let source = TableSource()
struct BigTable: NSViewRepresentable {
    func makeNSView(context: Context) -> NSScrollView {
        let t = NSTableView(); for (id, title) in [("a", "Name"), ("b", "Value")] { let c = NSTableColumn(identifier: .init(id)); c.title = title; c.width = 120; t.addTableColumn(c) }
        t.allowsMultipleSelection = true; t.dataSource = source; t.delegate = source; t.target = source; t.doubleAction = #selector(TableSource.dbl(_:))
        let s = NSScrollView(); s.documentView = t; s.hasVerticalScroller = true; return s
    }
    func updateNSView(_ v: NSScrollView, context: Context) {}
}

struct Main: View {
    @ObservedObject var m = model
    var body: some View {
        HStack(alignment: .top, spacing: 16) {
            VStack(alignment: .leading, spacing: 10) {
                TextField("Full name", text: $m.name)
                TextField("Search items", text: $m.search).onSubmit { m.status = "Searched \(m.search)" }
                TextEditor(text: $m.notes).frame(height: 60).accessibilityLabel("Notes")
                Toggle("I agree", isOn: $m.agree)
                Picker("Size", selection: $m.size) { ForEach(["Small", "Medium", "Large", "Extra Large"], id: \.self) { Text($0) } }
                Slider(value: $m.volume, in: 0...100) { Text("Volume") }
                Stepper("Count \(m.count)", value: $m.count)
                HStack {
                    Button("Load Data") { m.status = "Loading"; DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { m.status = "Loaded 42 records" } }
                    Button("Open Sheet") { DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { m.sheet = true } }
                }
                Text("Hold here").padding(6).background(Color.yellow.opacity(0.4)).accessibilityLabel("Context Area")
                    .contextMenu { Button("Archive") { m.status = "Archived" }; Button("Duplicate") { m.status = "Duplicated" } }
                Text(m.status).accessibilityIdentifier("status")
            }.frame(width: 300)
            VStack { Canvas().frame(width: 320, height: 200); BigTable().frame(width: 320, height: 220) }
        }.padding(16)
        .sheet(isPresented: $m.sheet) {
            VStack { TextField("Sheet field", text: $m.sheetText); Button("Confirm Sheet") { m.status = "Confirmed \(m.sheetText)"; m.sheet = false }.keyboardShortcut(.defaultAction) }.padding(30).frame(width: 300)
        }
    }
}

/// Things that go wrong quietly: two buttons of one name, a button that becomes another one, fields that do not take what they are given.
final class Unreachable: NSTextField {
    override var acceptsFirstResponder: Bool { false }
    override func becomeFirstResponder() -> Bool { false }
    override func mouseDown(with e: NSEvent) {}
}
final class Fixed: NSTextField {
    override var stringValue: String { get { super.stringValue } set { super.stringValue = "as it was" } }
    override func textDidChange(_ n: Notification) { currentEditor()?.string = "as it was" }
}
struct Plain: NSViewRepresentable { let view: NSTextField; func makeNSView(context: Context) -> NSTextField { view }; func updateNSView(_ v: NSTextField, context: Context) {} }
struct Traps: View {
    static let recipient: NSTextField = { let f = Unreachable(string: ""); f.setAccessibilityLabel("Recipient"); return f }()
    static let fixed: NSTextField = { let f = Fixed(string: "as it was"); f.setAccessibilityLabel("Fixed"); return f }()
    static var window: NSWindow?
    @ObservedObject var m = model
    @State var last = false
    @State var ready = false
    @State var name = ""
    var body: some View {
        VStack(alignment: .leading) {
            ForEach(["Alpha", "Beta"], id: \.self) { w in HStack { Text(w); Button("Delete") { m.deleted += w } } }
            Button(last ? "Send" : "Next") { if last { m.status = "Sent" } else { last = true } }
            Button("Start over") { last = false; ready = false; m.status = "Idle"; m.deleted = "" }
            HStack {
                Button("Get ready") { DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { ready = true } }
                Button(ready ? "Send now" : "Working") { m.status = "Sent now" }.disabled(!ready)
                Button("Send it") { m.status = "Sent it" }.help("Sends the message")
            }
            // As a link does: another app opens it and comes to the front.
            Button("Open Elsewhere") { let env = ProcessInfo.processInfo.environment; if let f = env["CU_ELSEWHERE"], let a = env["CU_ELSEWHERE_APP"] { NSWorkspace.shared.open([URL(fileURLWithPath: f)], withApplicationAt: URL(fileURLWithPath: a), configuration: NSWorkspace.OpenConfiguration()) } }
            TextField("Name", text: $name)
            Plain(view: Traps.recipient)
            Plain(view: Traps.fixed)
            Text(name.isEmpty ? "no name" : "name is \(name)")
        }.padding(16).frame(width: 340)
    }
    static func show() {
        let w = NSWindow(contentRect: NSRect(x: 80, y: 300, width: 340, height: 300), styleMask: [.titled, .closable], backing: .buffered, defer: false)
        w.title = "Traps"; w.isReleasedWhenClosed = false; w.contentView = NSHostingView(rootView: Traps()); w.orderBack(nil); window = w
    }
}

/// What older apps still do. Unlike NSApp.activate, macOS does not refuse it from behind.
func takeFront() {
    typealias Call = @convention(c) (UnsafeMutableRawPointer) -> Int32
    let this = UnsafeMutableRawPointer(bitPattern: -2); var psn = [UInt32](repeating: 0, count: 2)
    guard let current = dlsym(this, "GetCurrentProcess"), let front = dlsym(this, "SetFrontProcess") else { return }
    _ = unsafeBitCast(current, to: Call.self)(&psn)
    _ = unsafeBitCast(front, to: Call.self)(&psn)
}

final class Delegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ n: Notification) { model.save() }
    func applicationDidBecomeActive(_ n: Notification) { model.activations += 1 }
    /// A file that says "activate" makes the app behave like a difficult one.
    func application(_ app: NSApplication, open urls: [URL]) {
        for url in urls {
            switch (try? String(contentsOf: url, encoding: .utf8)) ?? "" {
            case "activate": takeFront(); model.status = "Activated"
            case "traps": Traps.show()
            default: model.status = "Opened \(url.lastPathComponent)"
            }
        }
    }
}
@main struct FixtureApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) var d
    var body: some Scene { Window("CuFixture", id: "main") { Main() }.windowResizability(.contentSize).commands {
        CommandMenu("Message") {
            Button("Send Message") { model.status = "Message sent" }.keyboardShortcut(.return, modifiers: .command)
            Menu("Send As") { Button("Plain Text") { model.status = "Sent plain" } }
            Button("Remove All Items") { model.status = "Removed all" }
            Button("Remove Selected Item") { model.status = "Removed one" }
            Button("Send Later") { model.status = "Sent later" }.keyboardShortcut(KeyEquivalent(Character(UnicodeScalar(NSF5FunctionKey)!)), modifiers: [])
        }
    } }
}
