// cu-core: fast computer use for agents on macOS.
//
// One long-lived daemon keeps the Accessibility channel warm and answers on a
// Unix socket. It speaks MCP (JSON-RPC) directly, so `cu mcp` is a ~1 ms pipe,
// plus a tab-separated line protocol for the `cu` CLI. See DESIGN.md.
import AppKit
import ApplicationServices
import Darwin
import Foundation

signal(SIGPIPE, SIG_IGN)
let loopReady = DispatchSemaphore(value: 0)
Thread.detachNewThread {
    observerLoop = CFRunLoopGetCurrent()
    loopReady.signal()
    // Keep the loop alive with a port even before any observer is added.
    CFRunLoopAddSource(CFRunLoopGetCurrent(), CFMachPortCreateRunLoopSource(nil, CFMachPortCreate(nil, nil, nil, nil), 0), .defaultMode)
    CFRunLoopRun()
}
loopReady.wait()
let sockPath = ProcessInfo.processInfo.environment["CU_SOCK"] ?? NSHomeDirectory() + "/.cu/core.sock"
try? FileManager.default.createDirectory(atPath: (sockPath as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
unlink(sockPath)
let server = socket(AF_UNIX, SOCK_STREAM, 0)
var addr = sockaddr_un()
addr.sun_family = sa_family_t(AF_UNIX)
_ = withUnsafeMutableBytes(of: &addr.sun_path) { strlcpy($0.baseAddress!.assumingMemoryBound(to: CChar.self), sockPath, $0.count) }
let bound = withUnsafePointer(to: &addr) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(server, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
guard bound == 0, listen(server, 32) == 0 else { FileHandle.standardError.write(Data("cu-core: cannot bind \(sockPath)\n".utf8)); exit(1) }
chmod(sockPath, 0o600)

// Ask once (shows the system prompt naming CuCore when launched as the app).
// Every AX call anywhere gives up after 0.5 s instead of macOS's default 6 s.
AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.5)
_ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": true] as CFDictionary)
if !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }  // or CuCore is not even in that list

Thread.detachNewThread {
    var number = 0
    while true {
        let client = accept(server, nil, nil)
        if client < 0 { continue }
        number += 1
        let n = number
        Thread.detachNewThread { serve(client, n) }
    }
}

// A real (invisible) app event loop: NSWorkspace only refreshes its running-app
// list, and AppleScript only works, when the main loop is an NSApplication's.
NSApplication.shared.setActivationPolicy(.prohibited)
NSApplication.shared.run()
