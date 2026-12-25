// Pixels: window pictures, and text recognition for apps that expose no accessibility tree.
import AppKit
import ApplicationServices
import Foundation
import QuartzCore
import Vision

typealias AppWindow = (id: CGWindowID, bounds: CGRect, parked: Bool)

/// The app's windows that are on screen, front to back. Positions come from the app itself: Stage Manager parks
/// background windows as small thumbnails, and the window server then reports the thumbnail's place, not the window's.
func appWindows(_ pid: pid_t) -> [AppWindow] {
    var list = (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]) ?? []
    var frames: [CGWindowID: CGRect] = [:]
    for w in windowList(appElement(pid)) {
        var id: UInt32 = 0
        if axGetWindow?(w, &id) == 0, let f = frame(w) { frames[id] = f }
    }
    // On another desktop none of them is on screen, and they can be read, pictured and worked all the same.
    func ours(_ w: [String: Any]) -> Bool { (w[kCGWindowOwnerPID as String] as? pid_t) == pid }
    if !frames.isEmpty, !list.contains(where: { ours($0) && ($0[kCGWindowLayer as String] as? Int) == 0 }) {
        let all = (CGWindowListCopyWindowInfo([.optionAll, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]) ?? []
        list = all.filter { ours($0) && ($0[kCGWindowNumber as String] as? CGWindowID).map { frames[$0] != nil } == true }
    }
    // A dialog that hangs on a window is a window of its own on screen, but not in that list.
    if list.contains(where: { ($0[kCGWindowOwnerPID as String] as? pid_t) == pid && ($0[kCGWindowNumber as String] as? CGWindowID).map { frames[$0] == nil } == true }) {
        for w in windowList(appElement(pid)) {
            for sheet in attrList(w, kAXChildrenAttribute) where roleOf(sheet) == "Sheet" {
                var id: UInt32 = 0
                if axGetWindow?(sheet, &id) == 0, let f = frame(sheet) { frames[id] = f }
            }
        }
    }
    return list.compactMap { w in
        guard (w[kCGWindowOwnerPID as String] as? pid_t) == pid, let id = w[kCGWindowNumber as String] as? CGWindowID else { return nil }
        let b = w[kCGWindowBounds as String] as? [String: CGFloat] ?? [:]
        let shown = CGRect(x: b["X"] ?? 0, y: b["Y"] ?? 0, width: b["Width"] ?? 0, height: b["Height"] ?? 0)
        guard let real = frames[id] else { return (id, shown, false) }
        return (id, real, shown.width < real.width * 0.8)
    }
}

/// The window number of this agent's window in the app (or of the sheet on it that has the focus).
func workingWindowID(_ pid: pid_t) -> UInt32 {
    let focused = attrElement(appElement(pid), kAXFocusedWindowAttribute)
    guard let own = memory(pid).window, !same(topWindow(focused), own) else { return focusedWindowID(pid) }
    let id = windowID(own)
    return id == 0 ? focusedWindowID(pid) : id
}

/// The app's working window: this agent's, else its frontmost real one.
func windowInfo(_ pid: pid_t) -> AppWindow? {
    if let own = memory(pid).window, isBehindTab(own, pid) { return nil }  // not on screen, and the tab in front of it is not ours
    let mine = appWindows(pid), focused = workingWindowID(pid)
    return mine.first { $0.id == focused } ?? mine.first { $0.bounds.height > 40 } ?? mine.first
}

typealias CreateImageFn = @convention(c) (CGRect, UInt32, UInt32, UInt32) -> Unmanaged<CGImage>?
/// In-process capture (~10 ms). Hidden from recent SDKs but still exported; `screencapture` is the fallback.
let createImage: CreateImageFn? = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "CGWindowListCreateImage").map { unsafeBitCast($0, to: CreateImageFn.self) }

/// macOS keeps one connection for pictures per program file. Two daemons run from the same file take it from each other for as long
/// as both run: every picture then takes 30 s, and both use the processor all the time. So one that comes second goes the other way.
private nonisolated(unsafe) var connected = false, directAgain = CFTimeInterval(0)
private func hasTwin() -> Bool {
    func path(_ pid: pid_t) -> String { var b = [CChar](repeating: 0, count: 4096); return proc_pidpath(pid, &b, 4096) > 0 ? String(cString: b) : "" }
    var pids = [pid_t](repeating: 0, count: 4096)
    let n = proc_listallpids(&pids, Int32(pids.count * MemoryLayout<pid_t>.size)), me = getpid(), own = path(me)
    return pids.prefix(max(0, Int(n))).contains { $0 > 0 && $0 != me && path($0) == own }
}

/// Nil if macOS gives none within 2 s; it is not asked again for a minute then.
private func directImage(_ windowID: CGWindowID?) -> CGImage? {
    guard let createImage, sharedLock.withLock({
        guard CACurrentMediaTime() > directAgain else { return false }
        if !connected { connected = !hasTwin() }
        return connected
    }) else { return nil }
    final class Shot: @unchecked Sendable { var image: CGImage? }
    let shot = Shot(), done = DispatchSemaphore(value: 0)
    // One window without its shadow, or everything on screen.
    Thread.detachNewThread { shot.image = (windowID.map { createImage(.null, 8, $0, 1) } ?? createImage(.infinite, 1, 0, 0))?.takeRetainedValue(); done.signal() }
    guard done.wait(timeout: .now() + 2) == .success else { sharedLock.withLock { directAgain = CACurrentMediaTime() + 60 }; return nil }
    return shot.image.flatMap { $0.width > 1 ? $0 : nil }
}

func captureImage(_ windowID: CGWindowID?) throws -> CGImage {
    guard CGPreflightScreenCaptureAccess() else { throw CUError("screen capture needs Screen Recording permission for CuCore (System Settings > Privacy & Security)") }
    if let image = directImage(windowID) { return image }
    let path = NSTemporaryDirectory() + "cu-\(UInt32.random(in: 0...UInt32.max)).png"
    defer { try? FileManager.default.removeItem(atPath: path) }
    // posix_spawn + waitpid: Foundation's Process.waitUntilExit hangs on a GCD thread with no run loop.
    let args = ["screencapture"] + (windowID.map { ["-x", "-o", "-l", "\($0)", path] } ?? ["-x", path])
    var cargs = args.map { strdup($0) } + [nil]
    defer { cargs.forEach { free($0) } }
    var child: pid_t = 0
    guard posix_spawn(&child, "/usr/sbin/screencapture", nil, nil, &cargs, environ) == 0 else { throw CUError("cannot run screencapture") }
    var status: Int32 = 0
    waitpid(child, &status, 0)
    guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil), let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        throw CUError("screen capture failed")
    }
    return image
}

/// The window to take a picture of. macOS keeps only a thumbnail of a window parked by Stage Manager.
func visibleWindow(_ pid: pid_t) throws -> AppWindow {
    if let own = memory(pid).window, isBehindTab(own, pid) { _ = showTab(own, pid) }
    guard let win = windowInfo(pid) else { throw CUError("no on-screen window") }
    guard !win.parked else {
        throw CUError("Stage Manager has parked this window as a thumbnail, so its picture is unreadable. state and act still work on it; if you need the picture, act [{\"focus\":true}] first")
    }
    return win
}

struct Picture {
    let jpeg: Data
    let width: Int, height: Int
}

/// A picture sized for a model: at most `longest` pixels on its long side, JPEG. Remembers how its pixels
/// map to the screen, so {click:[x,y]} can take coordinates read straight off the picture.
func picture(_ pid: pid_t?, longest: CGFloat = 1280) throws -> Picture {
    var origin = CGPoint.zero, points = CGSize.zero, id: CGWindowID?
    if let pid {
        let win = try visibleWindow(pid)
        id = win.id; origin = win.bounds.origin; points = win.bounds.size
    } else {
        points = CGDisplayBounds(CGMainDisplayID()).size
    }
    let image = try captureImage(id)
    let scale = pictureScale(points, longest)
    let w = Int(points.width * scale), h = Int(points.height * scale)
    guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                              bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { throw CUError("cannot scale picture") }
    ctx.interpolationQuality = .high
    ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
    guard let scaled = ctx.makeImage(),
          let data = NSBitmapImageRep(cgImage: scaled).representation(using: .jpeg, properties: [.compressionFactor: 0.75]) else { throw CUError("cannot encode picture") }
    if let pid { memory(pid).shotScale = (id ?? 0, origin, 1 / scale) }
    Session.current.screenPixel = pid == nil ? 1 / scale : nil
    return Picture(jpeg: data, width: w, height: h)
}
private func pictureScale(_ points: CGSize, _ longest: CGFloat = 1280) -> CGFloat { min(1, longest / max(points.width, points.height, 1)) }

/// Places on screen as pixels of the window's picture, whether or not one was taken yet: the same [x,y] that act takes.
func pixels(_ pid: pid_t) -> ((CGRect) -> CGRect)? {
    let mem = memory(pid)
    guard let win = windowInfo(pid), !win.parked else { return nil }
    if mem.shotScale?.window != win.id || mem.shotScale?.origin != win.bounds.origin { mem.shotScale = (win.id, win.bounds.origin, 1 / pictureScale(win.bounds.size)) }
    guard let s = mem.shotScale else { return nil }
    return { CGRect(x: ($0.minX - s.origin.x) / s.perPixel, y: ($0.minY - s.origin.y) / s.perPixel, width: $0.width / s.perPixel, height: $0.height / s.perPixel) }
}

/// A small grey copy of the window, to notice changes in apps whose UI tree says nothing.
func thumbnail(_ pid: pid_t) -> [UInt8]? {
    guard CGPreflightScreenCaptureAccess(), createImage != nil, let win = windowInfo(pid), !win.parked, let image = try? captureImage(win.id),
          let ctx = CGContext(data: nil, width: 160, height: 120, bitsPerComponent: 8, bytesPerRow: 160, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0) else { return nil }
    ctx.draw(image, in: CGRect(x: 0, y: 0, width: 160, height: 120))
    return ctx.data.map { Array(UnsafeRawBufferPointer(start: $0, count: 160 * 120)) }
}

/// Is something drawn (a canvas, a game, a map) in a sizeable part of the window that no element covers?
func hasDrawing(_ pid: pid_t, _ snap: Snapshot) -> Bool {
    guard let win = windowInfo(pid), win.bounds.width > 200, win.bounds.height > 150 else { return false }
    let elements = snap.entries.filter { !layoutRoles.contains($0.role) && $0.role != "WebArea" }.prefix(300).compactMap { e -> AXUIElement? in if case .element(let x)? = e.target { return x }; return nil }
    var frames = [CGRect](repeating: .null, count: elements.count)
    frames.withUnsafeMutableBufferPointer { out in
        let out = UncheckedBuffer(out)
        DispatchQueue.concurrentPerform(iterations: elements.count) { out.base[$0] = frame(elements[$0]) ?? .null }
    }
    let (columns, rows) = (24, 16), cell = CGSize(width: win.bounds.width / 24, height: win.bounds.height / 16)
    var covered = [Bool](repeating: false, count: columns * rows)
    for f in frames where !f.isNull {
        let r = f.offsetBy(dx: -win.bounds.minX, dy: -win.bounds.minY)
        for y in 0..<rows where CGFloat(y + 1) * cell.height > r.minY && CGFloat(y) * cell.height < r.maxY {
            for x in 0..<columns where CGFloat(x + 1) * cell.width > r.minX && CGFloat(x) * cell.width < r.maxX { covered[y * columns + x] = true }
        }
    }
    // The largest empty rectangle, row by row.
    var heights = [Int](repeating: 0, count: columns), best = (area: 0, x: 0, y: 0, w: 0, h: 0)
    for y in 0..<rows {
        for x in 0..<columns { heights[x] = covered[y * columns + x] ? 0 : heights[x] + 1 }
        for x in 0..<columns { var h = heights[x]; for end in x..<columns { h = min(h, heights[end]); if h == 0 { break }; let area = h * (end - x + 1); if area > best.area { best = (area, x, y - h + 1, end - x + 1, h) } } }
    }
    guard best.area >= columns * rows / 6, best.w >= 4, best.h >= 2, CGPreflightScreenCaptureAccess(), createImage != nil, let image = try? captureImage(win.id),
          let ctx = CGContext(data: nil, width: 240, height: 160, bitsPerComponent: 8, bytesPerRow: 240, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0) else { return false }
    ctx.draw(image, in: CGRect(x: 0, y: 0, width: 240, height: 160))
    guard let data = ctx.data else { return false }
    var tones = [Int](repeating: 0, count: 32), n = 0
    for y in (best.y * 10 + 3)..<((best.y + best.h) * 10 - 3) { for x in (best.x * 10 + 3)..<((best.x + best.w) * 10 - 3) { tones[Int(data.load(fromByteOffset: y * 240 + x, as: UInt8.self)) / 8] += 1; n += 1 } }
    // Empty background is one tone, or two where a line runs through.
    return n - tones.sorted().suffix(2).reduce(0, +) > n / 50
}

/// More than a blinking caret changed.
func looksDifferent(_ a: [UInt8], _ b: [UInt8]) -> Bool {
    zip(a, b).reduce(0) { $0 + (abs(Int($1.0) - Int($1.1)) > 12 ? 1 : 0) } > 8
}

/// Recognize text in the app's window. Spots get ids t1, t2... that click at that place.
func ocr(_ pid: pid_t) throws -> [Entry] {
    let win = try visibleWindow(pid)
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: try captureImage(win.id)).perform([request])
    var out: [Entry] = []
    for obs in request.results ?? [] {
        guard let s = obs.topCandidates(1).first?.string else { continue }
        let b = obs.boundingBox  // normalized, origin bottom-left
        let point = CGPoint(x: win.bounds.minX + b.midX * win.bounds.width, y: win.bounds.minY + (1 - b.midY) * win.bounds.height)
        out.append(Entry(id: "t\(out.count + 1)", text: "Text \"\(clip(s))\"", role: "Text", label: s, target: .point(point),
                         place: CGRect(x: win.bounds.minX + b.minX * win.bounds.width, y: win.bounds.minY + (1 - b.maxY) * win.bounds.height, width: b.width * win.bounds.width, height: b.height * win.bounds.height)))
    }
    let mem = memory(pid)
    mem.targets = mem.targets.filter { !$0.key.hasPrefix("t") }
    for e in out { mem.targets[e.id!] = e }
    return out
}
