// Above: how long do windows of one app lie over the window of another? Looks about once a millisecond, and prints every such time in ms.
//   above USER_PID APP_PID        until it gets a line on stdin; then "took N looks, longest gap G ms"
import AppKit
setvbuf(stdout, nil, _IOLBF, 0)
let user = pid_t(CommandLine.arguments[1])!, app = pid_t(CommandLine.arguments[2])!
var on = true
Thread.detachNewThread { _ = readLine(); on = false }
var since: Double?, looks = 0, gap = 0.0, last = CACurrentMediaTime()
print("ready")
while on {
    let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    let now = CACurrentMediaTime(); looks += 1; gap = max(gap, now - last); last = now
    let order = list.filter { $0[kCGWindowLayer as String] as? Int == 0 }.compactMap { $0[kCGWindowOwnerPID as String] as? pid_t }
    let over = order.first { $0 == user || $0 == app } == app
    if over, since == nil { since = now }
    if !over, let s = since { print(String(format: "%.1f", (now - s) * 1000)); since = nil }
    usleep(500)
}
if let s = since { print(String(format: "%.1f", (CACurrentMediaTime() - s) * 1000)) }
print(String(format: "looks %d gap %.1f", looks, gap * 1000))
