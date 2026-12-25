// The app's menu bar: listing, resolving a path, and finding the item behind a shortcut.
import ApplicationServices
import Foundation
import QuartzCore

func menuChildren(_ element: AXUIElement) -> [AXUIElement] {
    let kids = (attr(element, kAXChildrenAttribute) as? [AXUIElement]) ?? []
    // A menu bar item / menu item with a submenu holds one AXMenu whose children are the items.
    if kids.count == 1, (attr(kids[0], kAXRoleAttribute) as? String) == "AXMenu" {
        return (attr(kids[0], kAXChildrenAttribute) as? [AXUIElement]) ?? []
    }
    return kids
}

func shortcut(_ item: AXUIElement) -> String {
    guard let char = attr(item, "AXMenuItemCmdChar") as? String, !char.isEmpty else { return "" }
    let mods = (attr(item, "AXMenuItemCmdModifiers") as? Int) ?? 0
    var s = ""
    if mods & 4 != 0 { s += "ctrl+" }
    if mods & 2 != 0 { s += "alt+" }
    if mods & 1 != 0 { s += "shift+" }
    if mods & 8 == 0 { s += "cmd+" }
    if isLetter(char) { return s + char.lowercased() }
    let code = (attr(item, "AXMenuItemCmdVirtualKey") as? NSNumber)?.intValue
    return keyCodes.filter { Int($0.value) == code && $0.key.count > 1 }.map(\.key).max().map { s + $0 } ?? ""
}

/// Function keys and the like come as characters from a range of their own, or as control characters.
private func isLetter(_ char: String) -> Bool { char.unicodeScalars.allSatisfy { $0.value > 0x20 && $0.value != 0x7F && !(0xF700...0xF8FF).contains($0.value) } }

/// Is there a menu of this name in the menu bar?
func hasMenu(_ pid: pid_t, _ title: String) -> Bool {
    let q = title.trimmingCharacters(in: .whitespaces).lowercased()
    return attrElement(AXUIElementCreateApplication(pid), kAXMenuBarAttribute).map { menuChildren($0).contains { nameOf($0).lowercased() == q } } ?? false
}

func resolveMenu(_ pid: pid_t, _ path: String) throws -> AXUIElement {
    let app = AXUIElementCreateApplication(pid)
    guard let bar = attr(app, kAXMenuBarAttribute) else { throw CUError("app has no menu bar") }
    var node = bar as! AXUIElement
    for part in path.split(separator: ">").map({ $0.trimmingCharacters(in: .whitespaces).lowercased() }) where !part.isEmpty {
        let items = menuChildren(node)
        let names = items.map { (attr($0, kAXTitleAttribute) as? String) ?? "" }, titles = names.map { $0.lowercased() }
        // The dots only say that a question follows. A part of a name will do if it fits one command and no other.
        func bare(_ s: String) -> String { s.replacingOccurrences(of: "...", with: "…").trimmingCharacters(in: CharacterSet(charactersIn: " …")) }
        let fits = [{ (t: String) in t.hasPrefix(part) }, { $0.contains(part) }].lazy.map { f in titles.indices.filter { f(titles[$0]) } }.first { !$0.isEmpty } ?? []
        if titles.firstIndex(of: part) == nil, !titles.contains(where: { bare($0) == bare(part) }), Set(fits.map { titles[$0] }).count > 1 {
            throw CUError("\"\(part)\" fits several menu items, give the whole name: \(fits.prefix(12).map { names[$0] }.joined(separator: ", "))")
        }
        guard let i = titles.firstIndex(of: part) ?? titles.firstIndex(where: { bare($0) == bare(part) }) ?? fits.first else {
            throw CUError("no menu item \"\(part)\"; have: \(titles.filter { !$0.isEmpty }.prefix(30).joined(separator: ", "))")
        }
        node = items[i]
    }
    return node
}

/// An app greys out most of its commands while none of its windows has the keys, which says nothing about whether they
/// work: a step gives it the keys first. So does this, or an agent believes that it cannot export or save.
func listMenu(_ pid: pid_t, _ path: String) throws -> String {
    if memory(pid).window == nil { _ = snapshot(pid) }
    return try withTurn(pid) {
        let focus = KeyFocus()
        defer { focus.release() }
        if !isFront(pid) { focus.take(pid, memory(pid).window) }
        let stop = CACurrentMediaTime() + 0.6
        var list = try menuLines(pid, path), same = 0
        while !isFront(pid), same < 3, CACurrentMediaTime() < stop {
            Thread.sleep(forTimeInterval: 0.05)
            let now = try menuLines(pid, path)
            same = now == list ? same + 1 : 0
            list = now
        }
        return list + "\n(to choose one: act {menu:\"\(path.isEmpty ? "File > Save" : path + " > ...")\"})"
    }
}

private func menuLines(_ pid: pid_t, _ path: String) throws -> String {
    let node = try resolveMenu(pid, path)
    var out: [String] = []
    for item in menuChildren(node) {
        let title = (attr(item, kAXTitleAttribute) as? String) ?? ""
        if title.isEmpty { continue }
        var line = title
        let key = shortcut(item)
        if !key.isEmpty { line += "  (\(key))" }
        if (attr(item, kAXEnabledAttribute) as? Bool) == false { line += " (disabled)" }
        if !menuChildren(item).isEmpty && (attr(item, kAXRoleAttribute) as? String) == "AXMenuItem" { line += " >" }
        out.append(line)
    }
    return out.joined(separator: "\n")
}

/// Press a menu item once the app has it and has it enabled. An app behind brings its menus up to date only when they are
/// looked through again, not when an item is asked, so `find` looks for it afresh each time. macOS calls pressing a
/// disabled item a success although nothing happens. False if it stays disabled.
func pressMenuItem(_ find: () throws -> AXUIElement?) throws -> Bool {
    // An app in the background greys its menus out, and once it has the keys again it looks at them anew only about once a
    // second: a disabled item means nothing before that. On a busy computer one look can take most of a second: so many looks,
    // not only so much time.
    let began = CACurrentMediaTime()
    var looks = 0
    var over: Bool { let t = CACurrentMediaTime() - began; return t > 1.4 && looks >= 12 || t > 3 }
    while true {
        looks += 1
        do {
            guard let item = try find() else { return false }
            if (attr(item, kAXEnabledAttribute) as? Bool) != false { return perform(item, kAXPressAction) }
            if over { return false }
        } catch { if error is NeedsYes || over { throw error } }
        Thread.sleep(forTimeInterval: 0.04)
    }
}

/// The app's own menu item for a shortcut (cmd+s -> File > Save), found by walking its menu bar.
func menuItemFor(_ combo: String, _ pid: pid_t) -> AXUIElement? {
    let (flags, key) = parseCombo(combo)
    guard flags.contains(.maskCommand) || flags.contains(.maskControl), key.count == 1 else { return nil }
    return menuItems(for: combo, pid, first: true).first
}

/// The signs menus draw for keys without a letter, for the apps that name such a key in no other way.
private let glyphs = ["return": [0x0B, 0x0C, 0x0D, 0x04], "enter": [0x0B, 0x0C, 0x0D, 0x04], "tab": [0x02, 0x03], "space": [0x09], "escape": [0x1B], "esc": [0x1B],
                      "delete": [0x17], "backspace": [0x17], "forwarddelete": [0x0A], "left": [0x64], "right": [0x65], "up": [0x68], "down": [0x6A]]

/// Every menu command this shortcut can give, whatever key it uses: cmd+return, F5, plain delete.
func menuItems(for combo: String, _ pid: pid_t, first: Bool = false) -> [AXUIElement] {
    let (flags, key) = parseCombo(combo)
    let code = keyCodes[key].map(Int.init), signs = glyphs[key] ?? [], written = namedCharacters[key]
    func uses(_ item: AXUIElement) -> Bool {
        if let c = attrString(item, "AXMenuItemCmdChar"), !c.isEmpty, isLetter(c) || key.count == 1 || c == written || c == "\u{3}" { return key.count == 1 ? c.lowercased() == key : c == written || c == "\u{3}" && written == "\r" }
        guard key.count > 1 else { return false }
        if let v = (attr(item, "AXMenuItemCmdVirtualKey") as? NSNumber)?.intValue, v != 0, v == code { return true }
        return (attr(item, "AXMenuItemCmdGlyph") as? NSNumber).map { signs.contains($0.intValue) } ?? false
    }
    var want = flags.contains(.maskCommand) ? 0 : 8
    if flags.contains(.maskShift) { want |= 1 }
    if flags.contains(.maskAlternate) { want |= 2 }
    if flags.contains(.maskControl) { want |= 4 }
    let app = AXUIElementCreateApplication(pid)
    guard let bar = attr(app, kAXMenuBarAttribute) else { return [] }
    var found: [AXUIElement] = []
    func scan(_ node: AXUIElement, _ depth: Int) {
        if depth > 4 { return }
        for item in menuChildren(node) {
            if first, !found.isEmpty { return }
            if uses(item), ((attr(item, "AXMenuItemCmdModifiers") as? Int) ?? 0) == want { found.append(item) }
            scan(item, depth + 1)
        }
    }
    scan(bar as! AXUIElement, 0)
    return found
}

func quitItem(_ pid: pid_t) throws -> AXUIElement {
    let app = AXUIElementCreateApplication(pid)
    guard let bar = attr(app, kAXMenuBarAttribute) else { throw CUError("app has no menu bar") }
    let top = menuChildren(bar as! AXUIElement)
    guard top.count > 1 else { throw CUError("app menu not found") }
    // Index 0 is the Apple menu, 1 is the app's own menu.
    let items = menuChildren(top[1])
    // By its shortcut, which is the same in every language, and by its English name for an app that has given it none.
    guard let item = items.first(where: { attr($0, "AXMenuItemCmdChar") as? String == "Q" && (attr($0, "AXMenuItemCmdModifiers") as? Int ?? 0) == 0 })
            ?? items.first(where: { ((attr($0, kAXTitleAttribute) as? String) ?? "").hasPrefix("Quit") }) else { throw CUError("no Quit item") }
    return item
}
