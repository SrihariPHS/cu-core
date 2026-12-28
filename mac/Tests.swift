// `cu test flow.json`: UI tests for any app, run in the background while you keep working.
//
//   {"app": "MyApp", "tests": [
//     {"name": "saves a name", "steps": [{"set": "Name", "value": "Ada"}, {"click": "Save"}, {"expect": "Saved"}]}]}
//
// Optional: "setup" and "teardown" steps around every test, and "app" or "open" (a file or url) per test.
import Foundation
import QuartzCore

func runTests(_ file: String) throws -> Reply {
    let path = (file as NSString).expandingTildeInPath
    guard let data = FileManager.default.contents(atPath: path) else { throw CUError("no test file at \(path)") }
    guard let root = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], let tests = root["tests"] as? [[String: Any]], !tests.isEmpty else {
        throw CUError("\(path) must be JSON like {\"app\":\"Name\",\"tests\":[{\"name\":\"...\",\"steps\":[...]}]}")
    }
    // Read the whole file before touching any app, so a typo in the last test is not found after running the others.
    let setup = root["setup"] as? [[String: Any]] ?? [], teardown = root["teardown"] as? [[String: Any]] ?? []
    for list in [setup, teardown] + tests.map({ $0["steps"] as? [[String: Any]] ?? [] }) where !list.isEmpty { _ = try Step.parse(list) }
    var lines: [String] = [], failures = 0, executed = 0
    var cancelled = false
    let start = CACurrentMediaTime()
    for (i, test) in tests.enumerated() {
        executed += 1
        let name = test["name"] as? String ?? "test \(i + 1)", app = test["app"] as? String ?? root["app"] as? String ?? ""
        let began = CACurrentMediaTime()
        func run(_ steps: [[String: Any]]) throws { if !steps.isEmpty { _ = try act(["app": app, "steps": steps]) } }
        var problem: String?
        do {
            guard !(test["steps"] as? [[String: Any]] ?? []).isEmpty else { throw CUError("no steps") }
            if let open = test["open"] as? String { _ = try openApp(["app": app, "file": open]) }
            try run(setup)
            try run(test["steps"] as? [[String: Any]] ?? [])
        } catch { problem = "\(error)" }
        do { try run(teardown) } catch { if problem == nil { problem = "teardown: \(error)" } }
        lines.append("\(problem == nil ? "ok  " : "FAIL") \(name) (\(Int((CACurrentMediaTime() - began) * 1000)) ms)")
        if let problem {
            failures += 1
            lines += problem.split(separator: "\n").prefix(12).map { "       " + $0 }
            if let app = runningApp(app), let shot = try? picture(app.processIdentifier) {
                let out = NSTemporaryDirectory() + "cu-test-\(i + 1).jpg"
                if (try? shot.jpeg.write(to: URL(fileURLWithPath: out))) != nil { lines.append("       picture: \(out)") }
            }
        }
        if Session.current.isCancelled { cancelled = true; break }
    }
    lines.append("\(executed - failures) of \(executed) executed in \(String(format: "%.1f", CACurrentMediaTime() - start)) s")
    if cancelled {
        lines.append("cancelled before all tests completed (\(executed) of \(tests.count) executed)")
        throw CUError(lines.joined(separator: "\n"))
    }
    if failures > 0 { throw CUError(lines.joined(separator: "\n")) }
    return Reply(text: lines.joined(separator: "\n"))
}
