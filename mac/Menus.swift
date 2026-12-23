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
    return s + char.lowercased()
}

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
        let titles = items.map { ((attr($0, kAXTitleAttribute) as? String) ?? "").lowercased() }
        guard let i = titles.firstIndex(of: part) ?? titles.firstIndex(where: { $0.hasPrefix(part) }) ?? titles.firstIndex(where: { $0.contains(part) }) else {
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
    let stop = CACurrentMediaTime() + 0.8
    while true {
        do {
            guard let item = try find() else { return false }
            if (attr(item, kAXEnabledAttribute) as? Bool) != false { return perform(item, kAXPressAction) }
            if CACurrentMediaTime() > stop { return false }
        } catch { if error is NeedsYes || CACurrentMediaTime() > stop { throw error } }
        Thread.sleep(forTimeInterval: 0.04)
    }
}

/// The app's own menu item for a shortcut (cmd+s -> File > Save), found by walking its menu bar.
func menuItemFor(_ combo: String, _ pid: pid_t) -> AXUIElement? {
    let (flags, key) = parseCombo(combo)
    guard flags.contains(.maskCommand) || flags.contains(.maskControl), key.count == 1 else { return nil }
    var want = flags.contains(.maskCommand) ? 0 : 8
    if flags.contains(.maskShift) { want |= 1 }
    if flags.contains(.maskAlternate) { want |= 2 }
    if flags.contains(.maskControl) { want |= 4 }
    let app = AXUIElementCreateApplication(pid)
    guard let bar = attr(app, kAXMenuBarAttribute) else { return nil }
    var found: AXUIElement?
    func scan(_ node: AXUIElement, _ depth: Int) {
        if found != nil || depth > 4 { return }
        for item in menuChildren(node) {
            if let ch = attr(item, "AXMenuItemCmdChar") as? String, ch.lowercased() == key,
               ((attr(item, "AXMenuItemCmdModifiers") as? Int) ?? 0) == want {
                found = item; return
            }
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
    guard let item = menuChildren(top[1]).first(where: { ((attr($0, kAXTitleAttribute) as? String) ?? "").hasPrefix("Quit") }) else {
        throw CUError("no Quit item")
    }
    return item
}
