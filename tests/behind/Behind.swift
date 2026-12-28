// CuBehind: a list whose rows can be carried, a drop-down, and a box that is made anew a moment after it was clicked.
// Writes what it knows to $CU_BEHIND_LOG after every change.
import AppKit

final class Main: NSObject, NSApplicationDelegate, NSTableViewDataSource, NSTableViewDelegate, NSTextFieldDelegate {
    let window = NSWindow(contentRect: NSRect(x: 200, y: 200, width: 420, height: 420), styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
    let table = NSTableView(), size = NSPopUpButton(frame: NSRect(x: 20, y: 60, width: 160, height: 26))
    var rows = ["Apples", "Bread", "Cheese", "Dates", "Eggs"], box = NSTextField(), text = "first words", redraws = 0, presses = 0, answers = 0, chosen = ""

    func log() {
        let all: [String: Any] = ["rows": rows, "size": size.titleOfSelectedItem ?? "", "box": text, "redraws": redraws, "presses": presses, "answers": answers, "chosen": chosen]
        try! JSONSerialization.data(withJSONObject: all).write(to: URL(fileURLWithPath: ProcessInfo.processInfo.environment["CU_BEHIND_LOG"]!), options: .atomic)
    }
    func applicationDidFinishLaunching(_: Notification) {
        let column = NSTableColumn(identifier: .init("a")); column.width = 300; column.title = "Name"; table.addTableColumn(column)
        table.dataSource = self; table.delegate = self; table.registerForDraggedTypes([.string])
        let scroll = NSScrollView(frame: NSRect(x: 20, y: 120, width: 380, height: 280)); scroll.documentView = table; window.contentView!.addSubview(scroll)
        size.addItems(withTitles: ["Small", "Middle", "Large"]); size.setAccessibilityLabel("Size"); size.target = self; size.action = #selector(chose); window.contentView!.addSubview(size)
        for (i, (name, what)) in [("Count", #selector(count)), ("Ask later", #selector(ask))].enumerated() {
            let b = NSButton(title: name, target: self, action: what); b.frame = NSRect(x: 200 + i * 100, y: 58, width: 95, height: 28); window.contentView!.addSubview(b)
        }
        draw(); window.title = "Behind"; window.orderBack(nil); log()
        // The caret comes: the box goes, and another like it stands there, as in apps that draw their window anew for every change.
        Timer.scheduledTimer(withTimeInterval: 0.01, repeats: true) { _ in
            guard self.redraws == 0, self.box.currentEditor() != nil else { return }
            self.redraws = 1; DispatchQueue.main.asyncAfter(deadline: .now() + 0.02) { self.draw(); self.log() }
        }
    }
    func draw() {
        box.delegate = nil; box.removeFromSuperview()
        box = NSTextField(frame: NSRect(x: 20, y: 20, width: 300, height: 24)); box.stringValue = text; box.setAccessibilityLabel("Remark"); box.delegate = self; window.contentView!.addSubview(box)
    }
    @objc func chose() { log() }
    @objc func count() { presses += 1; log() }
    /// The question comes when the click is long over, and brings the window up with it.
    @objc func ask() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.9) {
            let a = NSAlert(); a.messageText = "Keep the changes?"; a.addButton(withTitle: "Keep"); a.addButton(withTitle: "Drop")
            a.beginSheetModal(for: self.window) { _ in self.answers += 1; self.log() }
        }
    }
    func tableViewSelectionDidChange(_: Notification) { chosen = table.selectedRow < 0 ? "" : rows[table.selectedRow]; log() }
    func controlTextDidChange(_: Notification) { text = box.stringValue; log() }
    func numberOfRows(in _: NSTableView) -> Int { rows.count }
    func tableView(_: NSTableView, viewFor _: NSTableColumn?, row: Int) -> NSView? { NSTextField(labelWithString: rows[row]) }
    func tableView(_: NSTableView, pasteboardWriterForRow row: Int) -> NSPasteboardWriting? { rows[row] as NSString }
    func tableView(_ t: NSTableView, validateDrop _: NSDraggingInfo, proposedRow _: Int, proposedDropOperation how: NSTableView.DropOperation) -> NSDragOperation { how == .above ? .move : [] }
    func tableView(_ t: NSTableView, acceptDrop info: NSDraggingInfo, row: Int, dropOperation _: NSTableView.DropOperation) -> Bool {
        guard let name = info.draggingPasteboard.string(forType: .string), let from = rows.firstIndex(of: name) else { return false }
        rows.remove(at: from); rows.insert(name, at: row > from ? row - 1 : row); t.reloadData(); log(); return true
    }
}
let app = NSApplication.shared, main = Main()
app.setActivationPolicy(.regular); app.delegate = main; app.run()
