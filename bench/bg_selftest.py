#!/usr/bin/env python3
"""Background self-test: Finder stays frontmost while coreuse drives other apps behind it.
Asserts frontmost app name unchanged after EVERY tool call."""
import os
import json, subprocess, threading, queue, time, sys

def frontmost():
    try:
        r = subprocess.run(["osascript", "-e", 'tell application "System Events" to get name of first application process whose frontmost is true'],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip()
    except Exception as e:
        return f"<probe failed {e}>"

p = subprocess.Popen([os.path.expanduser("~/.local/bin/coreuse")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
q = queue.Queue()
threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
checks = []
def call(obj, timeout=60):
    p.stdin.write(json.dumps(obj) + "\n"); p.stdin.flush(); return json.loads(q.get(timeout=timeout))
def tool(name, args=None, label=""):
    before = frontmost()
    r = call({"jsonrpc": "2.0", "id": name, "method": "tools/call", "params": {"name": name, "arguments": args or {}}})
    after = frontmost()
    ok_bg = (before == after)
    checks.append(ok_bg)
    res = r.get("result", {})
    texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
    parsed = None
    if texts:
        try: parsed = json.loads(texts[0])
        except Exception: parsed = texts[0]
    print(f"  {name} {label} err={res.get('isError')} front {before!r}->{after!r} {'BG-OK' if ok_bg else 'STOLEN!'}")
    if res.get('isError'): print("    ERROR:", str(parsed)[:300])
    return res.get("isError", False), parsed

for _a in ["Calculator", "TextEdit", "Stickies", "Terminal"]:
    subprocess.run(["pkill", "-x", _a], capture_output=True)
time.sleep(0.8)
subprocess.run(["osascript", "-e", 'tell application "Finder" to activate'], capture_output=True)
time.sleep(0.6)
print("frontmost at start:", frontmost())
call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "bgtest", "version": "0"}}})

print("== Calculator (background compute 7+8=15)")
tool("launch_app", {"bundle_id": "com.apple.calculator", "wait_seconds": 10}, "launch")
for lbl in ["7", "Add", "8"]:
    tool("click", {"app": "com.apple.calculator", "match": {"query": lbl, "role": "Button"}}, f"click {lbl}")
e, r = tool("click", {"app": "com.apple.calculator", "match": {"query": "Equals", "role": "Button"}, "return_state": True, "state_query": "15"}, "click Equals+state")
hit = False
if isinstance(r, dict):
    for x in (r.get("state", {}) or {}).get("elements", []):
        if x.get("role") == "AXStaticText" and "15" in (x.get("value") or ""): hit = True
print("  display 15:", hit)
tool("press_key", {"key": "cmd+q", "app": "com.apple.calculator", "confirm": True}, "quit via menu?")

print("== TextEdit (background type marker)")
tool("launch_app", {"bundle_id": "com.apple.TextEdit", "wait_seconds": 10}, "launch")
tool("wait", {"seconds": 0.8})
tool("press_key", {"key": "cmd+n", "app": "com.apple.TextEdit"}, "new doc")
tool("wait", {"seconds": 0.5})
e, st = tool("get_app_state", {"app": "com.apple.TextEdit", "full": True, "max_elements": 400}, "state full")
els = st.get("elements", []) if isinstance(st, dict) else []
ta = next((x for x in els if "TextArea" in x["role"]), None)
print("  textarea:", ta and ta["id"])
if ta:
    e, r = tool("type_text", {"text": "bg-marker-777", "element_id": ta["id"]}, "type marker")
    print("  type result:", r if isinstance(r, str) else {k: r.get(k) for k in ("typed", "via", "error")})
    e, st2 = tool("get_app_state", {"app": "com.apple.TextEdit", "query": "bg-marker-777"}, "verify marker")
    print("  marker visible:", "bg-marker-777" in json.dumps(st2))
tool("press_key", {"key": "cmd+q", "app": "com.apple.TextEdit", "confirm": True}, "quit")

print("== Stickies (background close_window)")
tool("launch_app", {"bundle_id": "com.apple.Stickies", "wait_seconds": 10}, "launch")
e, st = tool("get_app_state", {"app": "com.apple.Stickies", "max_elements": 20}, "state")
n0 = len(st.get("windows", [])) if isinstance(st, dict) else -1
print("  windows before:", n0)
e, r = tool("close_window", {"app": "com.apple.Stickies", "window_index": 0}, "close_window")
print("  close result:", r if isinstance(r, str) else {k: r.get(k) for k in ("closed", "via", "error")})
e, st = tool("get_app_state", {"app": "com.apple.Stickies", "max_elements": 20}, "state after")
n1 = len(st.get("windows", [])) if isinstance(st, dict) else -1
print("  windows after:", n1, "closed_verified:", n1 < n0 if e is False else "?")
tool("press_key", {"key": "cmd+q", "app": "com.apple.Stickies", "confirm": True}, "quit")

print("== Terminal (background typing)")
tool("launch_app", {"bundle_id": "com.apple.Terminal", "wait_seconds": 10}, "launch")
tool("wait", {"seconds": 0.8})
tool("type_text", {"text": "echo bg-terminal-marker", "app": "com.apple.Terminal"}, "type echo")
tool("press_key", {"key": "Return", "app": "com.apple.Terminal"}, "return")
tool("wait", {"seconds": 0.6})
tool("press_key", {"key": "cmd+q", "app": "com.apple.Terminal", "confirm": True}, "quit")

print(f"\nfrontmost checks: {sum(checks)}/{len(checks)} BG-OK; final frontmost: {frontmost()!r}")
p.stdin.close(); p.wait(timeout=10)
print("ALL-BACKGROUND" if all(checks) else "SOME FOREGROUND STEAL DETECTED")
