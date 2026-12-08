#!/usr/bin/env python3
"""End-to-end check of a running cu-core over MCP (stdlib only).

    CU_SOCK=/tmp/cu-dev.sock python3 tests/smoke.py

Drives Calculator and TextEdit, prints timings, exits non-zero on failure.
"""
import json, os, re, socket, statistics, subprocess, sys, time

SOCK = os.environ.get("CU_SOCK", os.path.expanduser("~/.cu/core.sock"))
s = socket.socket(socket.AF_UNIX); s.connect(SOCK); f = s.makefile("rw")
seq = 0

def rpc(method, params=None):
    global seq; seq += 1
    f.write(json.dumps({"jsonrpc": "2.0", "id": seq, "method": method, "params": params or {}}) + "\n"); f.flush()
    return json.loads(f.readline())

def tool(name, **args):
    t = time.perf_counter()
    r = rpc("tools/call", {"name": name, "arguments": args})["result"]
    return r["content"][0]["text"], r["isError"], (time.perf_counter() - t) * 1000

def ident(state, label):
    m = re.search(r'^(e\d+) Button "' + re.escape(label) + '"', state, re.M)
    return m and m.group(1)

def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond: sys.exit(1)

assert rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]["serverInfo"]["name"] == "cu-core"
tools = rpc("tools/list")["result"]["tools"]
check({t["name"] for t in tools} >= {"apps", "state", "act"}, f"tools/list ({len(json.dumps(tools))} bytes)")

subprocess.run(["open", "-a", "Calculator"]); time.sleep(1.2)
st, err, _ = tool("state", app="Calculator")
check(not err and '= "' in st, "state shows display value")
times = [tool("state", app="Calculator")[2] for _ in range(7)]
print(f"     state: {statistics.median(times):.1f} ms median, {len(st)} bytes")

clear = ident(st, "All Clear") or ident(st, "Clear")
tool("act", app="Calculator", steps=[{"click": clear}, {"click": ident(st, "7")}])  # start from a known display
st = tool("state", app="Calculator")[0]
keys = [ident(st, "All Clear") or ident(st, "Clear")] + [ident(st, k) for k in "12345"] + [ident(st, "Multiply")] + [ident(st, k) for k in "6789"] + [ident(st, "Equals")]
out, err, ms = tool("act", app="Calculator", steps=[{"click": k} for k in keys])
check(not err and "83,810,205" in out, f"12345x6789 in one act: {ms:.0f} ms, diff:\n" + "\n".join("       " + l for l in out.splitlines()))

out, err, _ = tool("act", app="Calculator", steps=[{"click": "e9999"}])
check(err and "call state again" in out, "unknown id -> clean error")

out, err, _ = tool("state", app="Calculator", menu="View")
check(not err and "Scientific" in out, "menu listing")

moves = [{"move": [200, 150] if i % 2 else [600, 120]} for i in range(20)]
out, err, ms = tool("act", app="Calculator", steps=moves + [{"click": ident(tool("state", app="Calculator")[0], "4")}])
bounds = subprocess.run(["osascript", "-e", 'tell application "System Events" to get position of front window of process "Calculator"'],
                        capture_output=True, text=True).stdout.strip()
check(not err and "4" in out, f"window shake x20 then click: {ms:.0f} ms (position now {bounds or 'n/a'})")

out, err, ms = tool("state", app="Calculator", ocr=True)
check(not err and "text recognized" in out, f"ocr fallback: {ms:.0f} ms")
subprocess.run(["osascript", "-e", 'quit app "Calculator"'])

path = "/tmp/cu-smoke.txt"
open(path, "w").write("The quick brown fox jumps over the lazy dog.\n")
subprocess.run(["open", "-a", "TextEdit", path]); time.sleep(1.5)
st, err, _ = tool("state", app="TextEdit")
area = re.search(r"^(e\d+) TextArea", st, re.M).group(1)
out, err, ms = tool("act", app="TextEdit", steps=[{"replace": area, "find": "lazy", "with": "sleepy"}])
check(not err and "sleepy dog" in out, f"replace word in place: {ms:.0f} ms")
tool("act", app="TextEdit", steps=[{"key": "cmd+z"}], return_state=False)
subprocess.run(["osascript", "-e", 'tell application "TextEdit" to close every document saving no'])
subprocess.run(["osascript", "-e", 'quit app "TextEdit"'])
print("all passed")
