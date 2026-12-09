import AppKit
import CoreGraphics
import Foundation
import ImageIO
import ScreenCaptureKit

/// ScreenCaptureKit-only screenshots (CGWindowListCreateImage is obsolete since macOS 15).
enum Screenshotter {
    static func hasPermission() -> Bool { CGPreflightScreenCaptureAccess() }
    static func requestPermission() -> Bool { CGRequestScreenCaptureAccess() }

    private static var cachedContent: SCShareableContent? = nil
    private static var cachedAt = Date.distantPast

    private static func shareableContent(timeout: Double = 15) throws -> SCShareableContent {
        if let c = cachedContent, Date().timeIntervalSince(cachedAt) < 2.0 { return c }
        var content: SCShareableContent? = nil
        var error: Error? = nil
        let sem = DispatchSemaphore(value: 0)
        Task {
            do { content = try await SCShareableContent.current }
            catch let caught { error = caught }
            sem.signal()
        }
        if sem.wait(timeout: .now() + timeout) == .timedOut {
            throw ToolFailure("TIMEOUT", "Timed out fetching shareable content for screenshot.")
        }
        if let error {
            throw ToolFailure("SCREENSHOT_FAILED", "ScreenCaptureKit: \(error.localizedDescription)")
        }
        guard let content else {
            throw ToolFailure("SCREENSHOT_FAILED", "ScreenCaptureKit returned no content (Screen Recording permission?).")
        }
        cachedContent = content; cachedAt = Date()
        return content
    }

    private static func captureImage(filter: SCContentFilter, config: SCStreamConfiguration,
                                     timeout: Double = 15) throws -> CGImage {
        var image: CGImage? = nil
        var error: Error? = nil
        let sem = DispatchSemaphore(value: 0)
        SCScreenshotManager.captureImage(contentFilter: filter, configuration: config) { img, err in
            image = img; error = err; sem.signal()
        }
        if sem.wait(timeout: .now() + timeout) == .timedOut {
            throw ToolFailure("TIMEOUT", "Timed out capturing screenshot.")
        }
        if let error {
            throw ToolFailure("SCREENSHOT_FAILED", "ScreenCaptureKit capture: \(error.localizedDescription)")
        }
        guard let image else { throw ToolFailure("SCREENSHOT_FAILED", "Capture returned no image.") }
        return image
    }

    static func encodePNG(_ img: CGImage) -> Data? {
        NSBitmapImageRep(cgImage: img).representation(using: .png, properties: [:])
    }
    static func encodeJPEG(_ img: CGImage, quality: CGFloat = 0.8) -> Data? {
        NSBitmapImageRep(cgImage: img).representation(using: .jpeg, properties: [.compressionFactor: quality])
    }

    static func downscale(_ img: CGImage, maxWidth: Int) -> CGImage? {
        guard let png = encodePNG(img),
              let src = CGImageSourceCreateWithData(png as CFData, nil) else { return img }
        let opts: [CFString: Any] = [
            kCGImageSourceThumbnailMaxPixelSize: maxWidth,
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
        ]
        return CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) ?? img
    }

    private static func scaledSize(w: Int, h: Int, maxDimension: Int) -> (Int, Int) {
        let m = max(w, h)
        guard m > maxDimension, m > 0 else { return (max(w, 1), max(h, 1)) }
        let s = Double(maxDimension) / Double(m)
        return (max(1, Int(Double(w) * s)), max(1, Int(Double(h) * s)))
    }

    private static func ourWindows(_ content: SCShareableContent) -> [SCWindow] {
        let me = ProcessInfo.processInfo.processIdentifier
        return content.windows.filter { $0.owningApplication?.processID != me }
    }

    /// Capture a display (0-based). Returns image + meta (pixel size, target).
    static func captureDisplay(index: Int, maxDimension: Int) throws -> (CGImage, [String: Any]) {
        let content = try shareableContent()
        guard content.displays.indices.contains(index) else {
            throw ToolFailure("DISPLAY_NOT_FOUND", "Display index \(index) out of range (have \(content.displays.count)). Use list_displays.")
        }
        let disp = content.displays[index]
        let filter = SCContentFilter(display: disp, excludingWindows: ourWindows(content))
        let (w, h) = scaledSize(w: Int(disp.width), h: Int(disp.height), maxDimension: maxDimension)
        let config = SCStreamConfiguration(); config.width = w; config.height = h
        config.showsCursor = false
        let img = try captureImage(filter: filter, config: config)
        return (img, ["target": "display", "display_index": index])
    }

    static func captureWindow(windowID: UInt32, maxDimension: Int) throws -> (CGImage, [String: Any]) {
        let content = try shareableContent()
        guard let win = content.windows.first(where: { $0.windowID == windowID }) else {
            throw ToolFailure("WINDOW_NOT_FOUND", "No on-screen window with id \(windowID).")
        }
        return try capture(scWindow: win, maxDimension: maxDimension)
    }

    static func captureAppWindow(pid: pid_t, maxDimension: Int) throws -> (CGImage, [String: Any]) {
        let content = try shareableContent()
        let candidates = content.windows.filter { $0.owningApplication?.processID == pid }
        guard let win = candidates.max(by: {
            ($0.frame.width * $0.frame.height) < ($1.frame.width * $1.frame.height)
        }) else {
            throw ToolFailure("WINDOW_NOT_FOUND", "No on-screen window for pid \(pid).")
        }
        return try capture(scWindow: win, maxDimension: maxDimension)
    }

    private static func capture(scWindow win: SCWindow, maxDimension: Int) throws -> (CGImage, [String: Any]) {
        let filter = SCContentFilter(desktopIndependentWindow: win)
        // SCWindow.frame is in points; capture at 2x then cap to maxDimension.
        let (w, h) = scaledSize(w: Int(win.frame.width * 2), h: Int(win.frame.height * 2),
                                maxDimension: maxDimension)
        let config = SCStreamConfiguration(); config.width = w; config.height = h
        config.showsCursor = false
        let img = try captureImage(filter: filter, config: config)
        var meta: [String: Any] = ["target": "window", "window_id": Int(win.windowID),
                                    "window_frame": ["x": win.frame.origin.x, "y": win.frame.origin.y, "w": win.frame.width, "h": win.frame.height]]
        if let t = win.title { meta["window_title"] = t }
        return (img, meta)
    }

    /// Region capture (points, top-left screen space). macOS 15.2+ API; host is newer.
    static func captureRect(_ rect: CGRect) throws -> CGImage {
        if #available(macOS 15.2, *) {
            var image: CGImage? = nil
            var error: Error? = nil
            let sem = DispatchSemaphore(value: 0)
            SCScreenshotManager.captureImage(in: rect) { img, err in
                image = img; error = err; sem.signal()
            }
            if sem.wait(timeout: .now() + 15) == .timedOut {
                throw ToolFailure("TIMEOUT", "Timed out capturing region.")
            }
            if let error {
                throw ToolFailure("SCREENSHOT_FAILED", "Region capture: \(error.localizedDescription)")
            }
            guard let image else { throw ToolFailure("SCREENSHOT_FAILED", "Region capture returned no image.") }
            return image
        }
        throw ToolFailure("SCREENSHOT_FAILED", "Region capture needs macOS 15.2+.")
    }
}
