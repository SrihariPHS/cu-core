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
func stop(_ why: String) -> Never { FileHandle.standardError.write(Data("cu-core: \(why)\n".utf8)); exit(1) }
try? FileManager.default.createDirectory(atPath: (sockPath as NSString).deletingLastPathComponent, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
var addr = sockaddr_un()
addr.sun_family = sa_family_t(AF_UNIX)
// Cut short it would be another path, and anybody could be there.
guard sockPath.utf8.count < MemoryLayout.size(ofValue: addr.sun_path) else { stop("the socket path is too long: \(sockPath)") }
_ = withUnsafeMutableBytes(of: &addr.sun_path) { strlcpy($0.baseAddress!.assumingMemoryBound(to: CChar.self), sockPath, $0.count) }
func atSocket(_ call: (Int32, UnsafePointer<sockaddr>, socklen_t) -> Int32, _ fd: Int32) -> Int32 {
    withUnsafePointer(to: &addr) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { call(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
}
let server = socket(AF_UNIX, SOCK_STREAM, 0)
var there = stat()
if lstat(sockPath, &there) == 0 {
    // Only a socket of ours that nobody answers on is left over from before.
    guard there.st_mode & S_IFMT == S_IFSOCK, there.st_uid == getuid() else { stop("\(sockPath) is there already and is not a socket of mine") }
    let probe = socket(AF_UNIX, SOCK_STREAM, 0)
    guard atSocket(connect, probe) != 0 else { stop("already running at \(sockPath)") }
    close(probe)
    unlink(sockPath)
}
let mask = umask(0o177)  // nobody else's from the start
let bound = atSocket(bind, server)
umask(mask)
guard bound == 0, listen(server, 32) == 0 else { stop("cannot bind \(sockPath)") }

// Ask once (shows the system prompt naming CuCore when launched as the app).
// Every AX call anywhere gives up after 0.5 s instead of macOS's default 6 s.
AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.5)
// CU_ASK=0: started by another app, whose name these questions would then carry, and which asks for itself.
let mayAsk = ProcessInfo.processInfo.environment["CU_ASK"] != "0"
_ = AXIsProcessTrustedWithOptions(["AXTrustedCheckOptionPrompt": mayAsk] as CFDictionary)
if mayAsk, !CGPreflightScreenCaptureAccess() { _ = CGRequestScreenCaptureAccess() }  // or CuCore is not even in that list

Thread.detachNewThread {
    var number = 0
    while true {
        let client = accept(server, nil, nil)
        if client < 0 { usleep(10000); continue }
        number += 1
        let n = number
        Thread.detachNewThread { serve(client, n) }
    }
}

// A real (invisible) app event loop: NSWorkspace only refreshes its running-app
// list, and AppleScript only works, when the main loop is an NSApplication's.
NSApplication.shared.setActivationPolicy(.prohibited)
let quits = NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didTerminateApplicationNotification, object: nil, queue: nil) { note in
    if let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication { forget(app.processIdentifier) }
}
NSApplication.shared.run()
