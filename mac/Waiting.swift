// How cu waits: exactly as long as asked, and no longer than it takes the app to answer.
import ApplicationServices
import Foundation
import QuartzCore

private let ticksPerSecond: Double = { var t = mach_timebase_info_data_t(); mach_timebase_info(&t); return 1e9 * Double(t.denom) / Double(t.numer) }()
/// macOS lets an ordinary sleep of a background process run over by a fifth and more, and an act is made of many short ones.
func nap(_ seconds: Double) {
    guard seconds > 0 else { return }
    mach_wait_until(mach_absolute_time() + UInt64(seconds * ticksPerSecond))
}

/// Signalled with every change an app reports.
let changeSignal = NSCondition()
nonisolated(unsafe) var changeCount: [pid_t: Int] = [:]
func changes(_ pid: pid_t) -> Int { changeSignal.lock(); defer { changeSignal.unlock() }; return changeCount[pid] ?? 0 }
/// Until the app reports a change after the `seen` ones, or for `limit`.
func awaitChange(_ pid: pid_t, after seen: Int, atMost limit: Double) {
    let stop = Date(timeIntervalSinceNow: limit)
    changeSignal.lock(); defer { changeSignal.unlock() }
    while (changeCount[pid] ?? 0) == seen, changeSignal.wait(until: stop) {}
}
