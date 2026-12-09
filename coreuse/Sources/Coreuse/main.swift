import Darwin
import Foundation

logErr("coreuse \(CoreuseVersion.value) starting (stdio MCP, \(toolSpecs.count) tools)")

// Capped line reader: stdlib readLine() has no length limit (multi-MB lines
// would OOM / block the loop). Lines over 16 MB are dropped to their newline
// and answered with a parse error.
private func readChunk() -> Data {
    var buf = [UInt8](repeating: 0, count: 65536)
    let n = buf.withUnsafeMutableBufferPointer { Darwin.read(0, $0.baseAddress, $0.count) }
    if n <= 0 { return Data() }
    return Data(buf[..<n])
}

private var pending = Data()
private let oversizeSentinel = "\u{1}OVERSIZE"
private func nextLine() -> String? {
    while true {
        if let nl = pending.firstIndex(of: 0x0A) {
            let lineData = pending[..<nl]
            pending.removeSubrange(pending.startIndex...nl)
            return String(decoding: lineData, as: UTF8.self)
        }
        if pending.count > 16 * 1024 * 1024 {
            pending.removeAll()
            while true {
                let c = readChunk()
                if c.isEmpty || c.contains(0x0A) { break }
            }
            return oversizeSentinel
        }
        let chunk = readChunk()
        if chunk.isEmpty {
            if pending.isEmpty { return nil }
            let s = String(decoding: pending, as: UTF8.self)
            pending.removeAll()
            return s
        }
        pending.append(chunk)
    }
}

while let line = nextLine() {
    if line == oversizeSentinel {
        let err = MCPServer.error(id: nil, code: -32700, message: "Parse error: line exceeds 16 MB limit.")
        FileHandle.standardOutput.write(Data(jsonText(err).utf8))
        FileHandle.standardOutput.write(Data("\n".utf8))
        continue
    }
    guard let response = MCPServer.handle(line: line) else { continue }
    let data = Data(jsonText(response).utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
}

logErr("coreuse stdin EOF, exiting")
