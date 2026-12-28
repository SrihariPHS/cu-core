#!/usr/bin/env python3
"""Transport-only browser regression checks.

Run from a built checkout with the macOS daemon available:
    python3 tests/browser_transport.py

The fake endpoint never opens a real browser. It verifies that target discovery is
bounded, oversized responses are rejected, and a target cannot redirect CDP to a
non-loopback WebSocket endpoint.
"""
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CU = ROOT / "build" / "cu"
DAEMON = ROOT / "build" / "cu-core"
if not CU.exists() or not DAEMON.exists():
    raise SystemExit("build/cu and build/cu-core are required")

state = {"mode": "normal"}
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/json/list":
            self.send_error(404)
            return
        mode = state["mode"]
        if mode == "delay":
            time.sleep(4)
        if mode == "oversize":
            body = b"[" + b" " * (1024 * 1024 + 1) + b"]"
        else:
            port = self.server.server_address[1]
            body = json.dumps([{
                "id": "tab-1", "title": "transport fixture", "url": "http://fixture.invalid/",
                "type": "page", "webSocketDebuggerUrl": f"ws://example.com:{port}/devtools/page/tab-1",
            }]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *_):
        pass

server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
port = server.server_address[1]

def run(*args):
    return subprocess.run([str(CU), *map(str, args)], env=env, text=True,
                          capture_output=True, timeout=8)

def mcp_call(name, arguments):
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": name, "arguments": arguments}}
    result = subprocess.run([str(CU), "--text-only", "mcp"], env=env,
                            input=json.dumps(request) + "\n", text=True,
                            capture_output=True, timeout=8)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.splitlines()[-1])["result"]

with tempfile.TemporaryDirectory(prefix="cu-browser-transport-") as temp:
    sock = Path(temp) / "core.sock"
    env = {**os.environ, "CU_SOCK": str(sock)}
    daemon = subprocess.Popen([str(DAEMON)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        while not sock.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        if not sock.exists():
            raise AssertionError(f"daemon did not create socket: {daemon.stderr.read()}")

        state["mode"] = "normal"
        result = mcp_call("browser_prepare", {"port": port})
        assert not result["isError"] and "transport fixture" in result["content"][0]["text"], result
        print("ok   target discovery accepts a bounded local HTTP response")

        result = mcp_call("browser_cdp", {"method": "Runtime.evaluate", "target_id": "tab-1", "port": port})
        assert result["isError"] and "non-local" in result["content"][0]["text"], result
        print("ok   CDP rejects a non-loopback WebSocket endpoint before connecting")

        state["mode"] = "oversize"
        result = mcp_call("browser_prepare", {"port": port})
        assert result["isError"] and "larger than 1 MiB" in result["content"][0]["text"], result
        print("ok   oversized target lists are rejected")

        state["mode"] = "delay"
        began = time.monotonic()
        result = mcp_call("browser_prepare", {"port": port})
        elapsed = time.monotonic() - began
        assert result["isError"] and elapsed < 3.8, (elapsed, result)
        print(f"ok   target discovery timeout is bounded ({elapsed:.2f}s)")
    finally:
        daemon.terminate()
        try:
            daemon.wait(timeout=3)
        except subprocess.TimeoutExpired:
            daemon.kill()
            daemon.wait()
        server.shutdown()
        server.server_close()
