// CuFuzz: draws the controls that tests/fuzz.py tells it to, as a Mac app does, and reports what it was told by events.
// $CU_FUZZ_LOOK = appkit | swiftui | webkit (the same page as in a browser, in the engine Safari uses). $CU_FUZZ_URL = the tester.
import AppKit
import SwiftUI
import WebKit

let env = ProcessInfo.processInfo.environment, look = env["CU_FUZZ_LOOK"] ?? "appkit", base = env["CU_FUZZ_URL"] ?? "http://127.0.0.1:8941/"
struct Control: Identifiable { let page: Int, id: Int, kind: String, name: String, style: Int, live: Bool, gap: Bool, options: [String], rows: [String], cols: [String], step: Double, max: Double, after: Double }

/// What the app knows, and the mood it is in.
final class Store: ObservableObject {
    @Published var controls: [Control] = []
    @Published var state: [Int: Any] = [:]
    @Published var shown: Set<Int> = []
    @Published var asking: Int?
    @Published var banner = ""
    @Published var drawing = 0  // goes up when everything is to be drawn anew
    var seed = -1, mood = "calm", n = 0, painted: (Int?) -> Void = { _ in }
    let web = URLSession(configuration: .ephemeral)

    func send() {
        n += 1; var s: [String: Any] = [:]; for (k, v) in state { s[String(k)] = v }
        var r = URLRequest(url: URL(string: base + "log")!); r.httpMethod = "POST"; r.httpBody = try! JSONSerialization.data(withJSONObject: ["n": n, "seed": seed, "state": s, "open": Dictionary(uniqueKeysWithValues: shown.map { (String($0), true) })]); web.dataTask(with: r).resume()
    }
    func commit(_ c: Control, redraw: Bool = true, _ v: @escaping (Any?) -> Any) {
        let go = { [self] in
            guard seed == c.page else { return }
            state[c.id] = v(state[c.id]); send()
            if redraw, mood == "redraw" { drawing += 1; painted(nil) } else if redraw { painted(c.id) }
        }
        guard mood == "slow" else { return go() }
        // Slow, but in order: an app that lets an old answer overtake a new one is wrong by itself.
        let at = max(DispatchTime.now() + .random(in: 0.12...0.6), (due[c.id] ?? .now()) + 0.003); due[c.id] = at
        DispatchQueue.main.asyncAfter(deadline: at, execute: go)
    }
    var due: [Int: DispatchTime] = [:]
    func later(_ c: Control, _ go: @escaping () -> Void) { DispatchQueue.main.asyncAfter(deadline: .now() + c.after / 1000, execute: go) }
    func show(_ c: Control) { later(c) { self.shown.insert(c.id); self.painted(c.id); self.send() } }

    func poll() {
        web.dataTask(with: URL(string: base + "spec")!) { d, _, _ in
            if let d, let s = try? JSONSerialization.jsonObject(with: d) as? [String: Any], let seed = s["seed"] as? Int { DispatchQueue.main.async { if seed != self.seed { self.take(s, seed) } } }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.06) { self.poll() }
        }.resume()
    }
    func take(_ s: [String: Any], _ new: Int) {
        seed = new; mood = s["mood"] as! String; state = [:]; shown = []; asking = nil; banner = ""
        controls = (s["controls"] as! [[String: Any]]).map { c in
            let k = c["kind"] as! String, id = c["id"] as! Int; var v = c["value"]!
            if ["check", "toggle", "fold"].contains(k) { v = (v as! NSNumber).boolValue }
            state[id] = v
            func n(_ k: String) -> Double { (c[k] as? NSNumber)?.doubleValue ?? 0 }
            return Control(page: new, id: id, kind: k, name: c["name"] as! String, style: c["style"] as! Int, live: c["on"] as? String == "input", gap: (c["gap"] as! NSNumber).boolValue, options: c["options"] as? [String] ?? [], rows: c["rows"] as? [String] ?? [], cols: c["cols"] as? [String] ?? [], step: n("step"), max: n("max"), after: n("after"))
        }
        drawing += 1; painted(nil); send()
    }
    func live() {
        poll()
        Timer.scheduledTimer(withTimeInterval: 0.42, repeats: true) { [self] _ in
            if mood == "stall", Double.random(in: 0...1) < 0.35 { Thread.sleep(forTimeInterval: .random(in: 0.15...0.65)) }
            if mood == "shift" { banner = Bool.random() ? "News of the hour: number \(Int.random(in: 0..<99))" : ""; painted(-1) }
        }
    }
    func text(_ c: Control) -> String { state[c.id] as? String ?? "" }
    func on(_ c: Control) -> Bool { state[c.id] as? Bool ?? false }
    func count(_ c: Control) -> Int { (state[c.id] as? NSNumber)?.intValue ?? 0 }
}
let store = Store()
let days: DateFormatter = { let f = DateFormatter(); f.calendar = Calendar(identifier: .gregorian); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy-MM-dd"; return f }()

// MARK: AppKit

final class Down: NSView { override var isFlipped: Bool { true } }
/// One control and everything that hears it.
final class Part: NSObject, NSTextFieldDelegate, NSTextViewDelegate, NSTableViewDataSource, NSTableViewDelegate {
    let c: Control, holder = NSStackView()
    init(_ c: Control) { self.c = c; super.init(); holder.orientation = .horizontal; holder.alignment = .centerY; if c.gap { holder.heightAnchor.constraint(greaterThanOrEqualToConstant: 420).isActive = true }; draw() }
    func draw() {
        let had = (holder.window?.firstResponder as? NSView).map { $0.isDescendant(of: holder) } ?? false
        holder.arrangedSubviews.forEach { $0.removeFromSuperview() }
        for v in make() { holder.addArrangedSubview(v) }
        if had, let v = holder.arrangedSubviews.first(where: { $0.acceptsFirstResponder }) { holder.window?.makeFirstResponder(v) }
    }
    /// The ways an app says what a box is called: a label before it, a title element, a label for VoiceOver, a placeholder.
    func named(_ v: NSView) -> [NSView] {
        let l = NSTextField(labelWithString: c.name)
        switch c.style {
        case 0: return [l, v]
        case 1: v.setAccessibilityTitleUIElement(l); return [l, v]
        case 3 where v is NSTextField: (v as! NSTextField).placeholderString = c.name; return [v]
        default: v.setAccessibilityLabel(c.name); return [v]
        }
    }
    func field(_ s: String, _ id: String = "", _ width: CGFloat = 260) -> NSTextField { let f = NSTextField(string: s); f.identifier = .init(id); f.delegate = self; f.widthAnchor.constraint(equalToConstant: width).isActive = true; return f }
    func area(_ s: String) -> (NSView, NSTextView) { let s0 = NSTextView.scrollableTextView(), t = s0.documentView as! NSTextView; t.string = s; t.delegate = self; t.isRichText = c.kind == "rich"; t.isAutomaticQuoteSubstitutionEnabled = false; t.isAutomaticDashSubstitutionEnabled = false; t.isAutomaticTextReplacementEnabled = false; t.isAutomaticSpellingCorrectionEnabled = false; s0.widthAnchor.constraint(equalToConstant: 320).isActive = true; s0.heightAnchor.constraint(equalToConstant: 54).isActive = true; return (s0, t) }
    func button(_ title: String, _ a: Selector) -> NSButton { NSButton(title: title, target: self, action: a) }
    func make() -> [NSView] {
        switch c.kind {
        case "text": return named(field(store.text(c)))
        case "number": let f = field(store.text(c), "", 80); let n = NumberFormatter(); n.usesGroupingSeparator = false; n.minimum = 0; n.maximum = c.max as NSNumber; f.formatter = n; return c.style == 3 ? [NSTextField(labelWithString: c.name), f] : named(f)
        case "area", "rich": let (s, t) = area(store.text(c)); if c.style % 2 == 0 { t.setAccessibilityLabel(c.name); return [s] }; return [NSTextField(labelWithString: c.name), s]
        case "range": let s = NSSlider(value: Double(store.text(c)) ?? 0, minValue: 0, maxValue: c.max, target: self, action: #selector(slid)); s.numberOfTickMarks = Int(c.max / c.step) + 1; s.allowsTickMarkValuesOnly = true; s.isContinuous = c.live; s.widthAnchor.constraint(equalToConstant: 260).isActive = true; return named(s)
        case "date": let d = NSDatePicker(); d.datePickerElements = .yearMonthDay; d.datePickerStyle = c.live ? .textFieldAndStepper : .textField; d.dateValue = days.date(from: store.text(c)) ?? Date(); d.target = self; d.action = #selector(dated); return named(d)
        case "select": let p = NSPopUpButton(); p.addItems(withTitles: c.options); p.selectItem(withTitle: store.text(c)); p.target = self; p.action = #selector(picked); return named(p)
        case "menu": let p = NSPopUpButton(frame: .zero, pullsDown: true); p.addItems(withTitles: [c.name] + c.options); p.target = self; p.action = #selector(picked); return [p, NSTextField(labelWithString: "(\(store.text(c)))")]
        case "check": let b = NSButton(checkboxWithTitle: c.name, target: self, action: #selector(ticked)); b.state = store.on(c) ? .on : .off; return [b]
        case "toggle": let s = NSSwitch(); s.state = store.on(c) ? .on : .off; s.target = self; s.action = #selector(ticked); return named(s)
        case "fold": let b = NSButton(title: "", target: self, action: #selector(ticked)); b.bezelStyle = .disclosure; b.setButtonType(.pushOnPushOff); b.state = store.on(c) ? .on : .off; b.setAccessibilityLabel(c.name); return [b, NSTextField(labelWithString: c.name)] + (store.on(c) ? [NSTextField(labelWithString: "What is inside")] : [])
        case "radio": return [NSTextField(labelWithString: c.name)] + c.options.map { let b = NSButton(radioButtonWithTitle: $0, target: self, action: #selector(titled)); b.state = store.text(c) == $0 ? .on : .off; return b }
        case "tabs": let s = NSSegmentedControl(labels: c.options, trackingMode: .selectOne, target: self, action: #selector(turned)); s.selectedSegment = c.options.firstIndex(of: store.text(c)) ?? -1; s.setAccessibilityLabel(c.name); return [s]
        case "count": return [button(c.name, #selector(pressed)), NSTextField(labelWithString: "(\(store.count(c)))")]
        case "late": return [button("Add " + c.name, #selector(add))] + (store.shown.contains(c.id) ? [{ let f = field(store.text(c)); f.setAccessibilityLabel(c.name); return f }()] : [])
        case "ask": return [button("Remove " + c.name, #selector(ask)), NSTextField(labelWithString: "(\(store.count(c)))")]
        case "list", "cells":
            let t = NSTableView(), s = NSScrollView(); s.documentView = t; s.hasVerticalScroller = true; s.borderType = .bezelBorder; s.widthAnchor.constraint(equalToConstant: 420).isActive = true; s.heightAnchor.constraint(equalToConstant: 112).isActive = true; t.setAccessibilityLabel(c.name); t.rowHeight = 22
            for (i, x) in (c.kind == "list" ? [c.name] : [""] + c.cols).enumerated() { let k = NSTableColumn(identifier: .init(x)); k.title = x; k.width = c.kind == "list" ? 380 : i == 0 ? 90 : 90; t.addTableColumn(k) }
            t.dataSource = self; t.delegate = self; t.reloadData()
            if let i = c.options.firstIndex(of: store.text(c)) { quiet = true; t.selectRowIndexes([i], byExtendingSelection: false); quiet = false }
            return [s]
        default: return []
        }
    }
    var quiet = false
    func numberOfRows(in t: NSTableView) -> Int { c.kind == "list" ? c.options.count : c.rows.count }
    func tableView(_ t: NSTableView, viewFor k: NSTableColumn?, row: Int) -> NSView? {
        if c.kind == "list" { return NSTextField(labelWithString: c.options[row]) }
        guard let col = k?.identifier.rawValue, col != "" else { return NSTextField(labelWithString: c.rows[row]) }
        let key = c.rows[row] + ", " + col, f = NSTextField(string: (store.state[c.id] as? [String: Any])?[key] as? String ?? ""); f.identifier = .init(key); f.delegate = self; f.isBordered = false; f.drawsBackground = false; return f
    }
    func tableViewSelectionDidChange(_ n: Notification) { guard c.kind == "list", !quiet, let t = n.object as? NSTableView, t.selectedRow >= 0 else { return }; let v = c.options[t.selectedRow]; store.commit(c) { _ in v } }
    func controlTextDidChange(_ n: Notification) { guard let f = n.object as? NSTextField, c.kind == "late" || c.kind == "text" && c.live else { return }; let v = f.stringValue; store.commit(c, redraw: false) { _ in v } }
    func controlTextDidEndEditing(_ n: Notification) {
        guard let f = n.object as? NSTextField, c.kind != "late", !(c.kind == "text" && c.live) else { return }
        let v = f.stringValue, k = f.identifier?.rawValue ?? "", cells = c.kind == "cells"
        if cells ? (store.state[c.id] as? [String: Any])?[k] as? String == v : store.text(c) == v { return }
        store.commit(c) { old in if cells { var d = old as! [String: Any]; d[k] = v; return d }; return v }
    }
    func textDidChange(_ n: Notification) { guard c.live || c.kind == "rich", let t = n.object as? NSTextView else { return }; let v = t.string; store.commit(c, redraw: false) { _ in v } }
    func textDidEndEditing(_ n: Notification) { guard !c.live, c.kind == "area", let t = n.object as? NSTextView, t.string != store.text(c) else { return }; let v = t.string; store.commit(c) { _ in v } }
    @objc func slid(_ s: NSSlider) { let v = String(Int(s.doubleValue.rounded())); store.commit(c, redraw: !c.live) { _ in v } }
    @objc func dated(_ d: NSDatePicker) { let v = days.string(from: d.dateValue); store.commit(c, redraw: false) { _ in v } }
    @objc func picked(_ p: NSPopUpButton) { let v = p.titleOfSelectedItem ?? ""; store.commit(c) { _ in v } }
    @objc func ticked(_ b: NSControl) { let v = b.integerValue != 0; store.commit(c) { _ in v } }
    @objc func titled(_ b: NSButton) { let v = b.title; store.commit(c) { _ in v } }
    @objc func turned(_ s: NSSegmentedControl) { let v = s.label(forSegment: s.selectedSegment) ?? ""; store.commit(c) { _ in v } }
    @objc func pressed() { store.commit(c) { ($0 as! NSNumber).intValue + 1 } }
    @objc func add() { store.show(c) }
    @objc func ask(_ b: NSButton) {
        guard let w = b.window else { return }
        store.later(c) { let a = NSAlert(); a.messageText = "Really remove \(self.c.name)?"; a.addButton(withTitle: "Yes, remove it"); a.addButton(withTitle: "Keep it"); a.beginSheetModal(for: w) { r in store.commit(self.c) { ($0 as! NSNumber).intValue + (r == .alertFirstButtonReturn ? 1 : 0) } } }
    }
}
final class Classic {
    let stack = NSStackView(), scroll = NSScrollView(), news = NSTextField(labelWithString: ""), head = NSTextField(labelWithString: ""), spare = NSTextField(string: ""); var parts: [Part] = []
    init(_ w: NSWindow) {
        stack.orientation = .vertical; stack.alignment = .leading; stack.spacing = 12; stack.edgeInsets = NSEdgeInsets(top: 14, left: 16, bottom: 14, right: 16); stack.translatesAutoresizingMaskIntoConstraints = false
        let d = Down(); d.translatesAutoresizingMaskIntoConstraints = false; d.addSubview(stack); scroll.documentView = d; scroll.hasVerticalScroller = true; w.contentView = scroll; news.font = .systemFont(ofSize: 24); spare.setAccessibilityLabel("Find in help"); spare.widthAnchor.constraint(equalToConstant: 200).isActive = true  // no app has only one box, or that one could never be left
        NSLayoutConstraint.activate([stack.topAnchor.constraint(equalTo: d.topAnchor), stack.leadingAnchor.constraint(equalTo: d.leadingAnchor), stack.trailingAnchor.constraint(equalTo: d.trailingAnchor), stack.bottomAnchor.constraint(equalTo: d.bottomAnchor), d.widthAnchor.constraint(equalTo: scroll.contentView.widthAnchor), d.topAnchor.constraint(equalTo: scroll.contentView.topAnchor)])
    }
    func paint(_ id: Int?) {
        if id == -1 { news.stringValue = store.banner; news.isHidden = store.banner.isEmpty; return }
        if let id { if let p = parts.first(where: { $0.c.id == id }), !["text", "area"].contains(p.c.kind) { p.draw() }; return }
        if parts.first?.c.name != store.controls.first?.name || parts.count != store.controls.count, let s = scroll.window?.attachedSheet { scroll.window?.endSheet(s) }
        head.stringValue = "Page \(store.seed)"; news.isHidden = true; stack.arrangedSubviews.forEach { $0.removeFromSuperview() }
        parts = store.controls.map(Part.init); for v in [news, head] + parts.map(\.holder) + [spare] { stack.addArrangedSubview(v) }
    }
}

// MARK: SwiftUI

struct Box: View {  // a text box that says what is in it while typing, or when it is left
    let c: Control, multi: Bool; @State var words: String; @FocusState var focus: Bool; @ObservedObject var s = store
    func say() { if s.text(c) != words { let v = words; s.commit(c, redraw: !(c.live || c.kind == "late")) { _ in v } } }
    var body: some View {
        Group { if multi { TextEditor(text: $words).frame(width: 320, height: 54).accessibilityLabel(c.name) } else if c.style == 0 { LabeledContent(c.name) { TextField("", text: $words).labelsHidden().accessibilityLabel(c.name) } } else if c.style == 1 { TextField(c.name, text: $words) } else if c.style == 2 { HStack { Text(c.name); TextField("", text: $words, prompt: Text("Type here")) } } else { TextField(c.name, text: $words, prompt: Text("Type here")).accessibilityLabel(c.name) } }
            .frame(width: 340).focused($focus).autocorrectionDisabled()
            .onChange(of: words) { if c.live || c.kind == "late" || c.kind == "rich" { say() } }.onChange(of: focus) { if !focus { say() } }.onSubmit { say() }
    }
}
struct Cell: View { let c: Control, key: String; @State var words: String; @FocusState var focus: Bool
    var body: some View { TextField(key, text: $words).labelsHidden().accessibilityLabel(key).frame(width: 70).focused($focus).onChange(of: focus) { if !focus, (store.state[c.id] as? [String: Any])?[key] as? String != words { let v = words, k = key; store.commit(c) { var d = $0 as! [String: Any]; d[k] = v; return d } } } }
}
struct Modern: View {
    @ObservedObject var s = store
    @State var spare = ""
    // The same again is no change: SwiftUI writes a number back when its box gets the caret.
    func binding<T>(_ c: Control, _ get: @escaping () -> T, _ put: @escaping (T) -> Any = { $0 }) -> Binding<T> { Binding(get: get, set: { v in let new = put(v); if "\(new)" != "\(s.state[c.id] ?? "")" { s.commit(c) { _ in new } } }) }
    @ViewBuilder func one(_ c: Control) -> some View {
        let words = binding(c, { s.text(c) }), on = binding(c, { s.on(c) })
        switch c.kind {
        case "text", "area", "rich": Box(c: c, multi: c.kind != "text", words: s.text(c))
        case "number": TextField(c.name, value: binding(c, { Int(s.text(c)) ?? 0 }, { String($0) }), format: .number.grouping(.never)).frame(width: 200)
        case "range": Slider(value: binding(c, { Double(s.text(c)) ?? 0 }, { String(Int($0.rounded())) }), in: 0...c.max, step: c.step) { Text(c.name) }.frame(width: 320)
        case "date": DatePicker(c.name, selection: binding(c, { days.date(from: s.text(c)) ?? Date() }, { days.string(from: $0) }), displayedComponents: .date)
        case "select": Picker(c.name, selection: words) { ForEach(c.options, id: \.self) { Text($0) } }.frame(width: 300)
        case "radio": Picker(c.name, selection: words) { ForEach(c.options, id: \.self) { Text($0) } }.pickerStyle(.radioGroup)
        case "tabs": Picker(c.name, selection: words) { ForEach(c.options, id: \.self) { Text($0) } }.pickerStyle(.segmented).frame(width: 380)
        case "check": Toggle(c.name, isOn: on).toggleStyle(.checkbox)
        case "toggle": Toggle(c.name, isOn: on).toggleStyle(.switch)
        case "count": HStack { Button(c.name) { s.commit(c) { ($0 as! NSNumber).intValue + 1 } }; Text("(\(s.count(c)))") }
        case "list": List(c.options, id: \.self, selection: Binding(get: { s.text(c) as String? }, set: { v in if let v { s.commit(c) { _ in v } } })) { Text($0) }.frame(width: 300, height: 110).accessibilityLabel(c.name)
        case "menu": HStack { Menu(c.name) { ForEach(c.options, id: \.self) { o in Button(o) { s.commit(c) { _ in o } } } }.frame(width: 220); Text("(\(s.text(c)))") }
        case "fold": DisclosureGroup(c.name, isExpanded: on) { Text("What is inside") }.frame(width: 300)
        case "late": HStack { Button("Add " + c.name) { s.show(c) }; if s.shown.contains(c.id) { Box(c: c, multi: false, words: s.text(c)) } }
        case "ask": HStack { Button("Remove " + c.name) { s.later(c) { s.asking = c.id } }; Text("(\(s.count(c)))") }
        case "cells": Grid { GridRow { Text(""); ForEach(c.cols, id: \.self) { Text($0) } }; ForEach(c.rows, id: \.self) { r in GridRow { Text(r); ForEach(c.cols, id: \.self) { k in Cell(c: c, key: r + ", " + k, words: (s.state[c.id] as? [String: Any])?[r + ", " + k] as? String ?? "") } } } }
        default: EmptyView()
        }
    }
    var body: some View {
        ScrollView { VStack(alignment: .leading, spacing: 12) {
            if !s.banner.isEmpty { Text(s.banner).font(.title) }
            Text("Page " + String(s.seed)).font(.headline)
            ForEach(s.controls) { c in one(c).frame(minHeight: c.gap ? 420 : nil) }.id(s.drawing)
            TextField("Find in help", text: $spare).frame(width: 200)
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading) }
        .alert("Really remove \(s.controls.first { $0.id == s.asking }?.name ?? "")?", isPresented: Binding(get: { s.asking != nil }, set: { if !$0 { s.asking = nil } })) {
            let c = s.controls.first { $0.id == s.asking }
            Button("Yes, remove it") { if let c { s.commit(c) { ($0 as! NSNumber).intValue + 1 } } }; Button("Keep it", role: .cancel) { if let c { s.commit(c) { $0! } } }
        }
    }
}

// MARK: The app

let app = NSApplication.shared; app.setActivationPolicy(.regular)
let bar = NSMenu(), first = NSMenuItem(), edit = NSMenuItem(), menu = NSMenu(title: "Edit"); bar.addItem(first); first.submenu = NSMenu(); first.submenu!.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
for (t, a, k) in [("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] { menu.addItem(withTitle: t, action: Selector((a)), keyEquivalent: k) }
edit.submenu = menu; bar.addItem(edit); app.mainMenu = bar
if look == "user" {  // the window of somebody who is typing; it writes down what it got, and how often it lost the front
    final class Person: NSObject, NSTextViewDelegate { var lost = 0, text = ""; func say() { try? JSONSerialization.data(withJSONObject: ["lost": lost, "text": text]).write(to: URL(fileURLWithPath: env["CU_USER_LOG"]!), options: .atomic) }; func textDidChange(_ n: Notification) { text = (n.object as! NSTextView).string; say() } }
    let me = Person(), w = NSWindow(contentRect: NSRect(x: 60, y: 60, width: 460, height: 260), styleMask: [.titled], backing: .buffered, defer: false), s = NSTextView.scrollableTextView(), t = s.documentView as! NSTextView
    t.isRichText = false; t.isAutomaticTextCompletionEnabled = false; t.isAutomaticSpellingCorrectionEnabled = false; t.isAutomaticTextReplacementEnabled = false; t.delegate = me; w.title = "Somebody typing"; w.contentView = s
    NotificationCenter.default.addObserver(forName: NSApplication.didResignActiveNotification, object: nil, queue: nil) { _ in me.lost += 1; me.say() }
    w.makeKeyAndOrderFront(nil); w.makeFirstResponder(t); app.activate(ignoringOtherApps: true); me.say(); withExtendedLifetime(me) { app.run() }
}
let window = NSWindow(contentRect: NSRect(x: 160, y: 120, width: 780, height: 700), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false); window.title = "Fuzz"; window.isReleasedWhenClosed = false
var classic: Classic?, view: WKWebView?
switch look {
case "webkit": let w = WKWebView(frame: .zero); window.contentView = w; view = w; w.load(URLRequest(url: URL(string: base)!))
case "swiftui": window.contentView = NSHostingView(rootView: Modern()); store.live()
default: classic = Classic(window); store.painted = { classic?.paint($0) }; store.live()
}
window.setContentSize(NSSize(width: 780, height: 700)); window.orderBack(nil); app.run()
