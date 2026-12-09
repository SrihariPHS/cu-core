import Foundation

logErr("coreuse \(CoreuseVersion.value) starting (stdio MCP, \(toolSpecs.count) tools)")

while let line = readLine() {
    guard let response = MCPServer.handle(line: line) else { continue }
    let data = Data(jsonText(response).utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
}

logErr("coreuse stdin EOF, exiting")
