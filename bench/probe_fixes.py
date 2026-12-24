import os
import json, subprocess, threading, queue, time
p = subprocess.Popen([os.path.expanduser("~/.local/bin/coreuse")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
q = queue.Queue()
threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
def call(obj, timeout=60):
    p.stdin.write(json.dumps(obj) + "\n"); p.stdin.flush(); return json.loads(q.get(timeout=timeout))
def tool(name, args=None, timeout=60):
    t0 = time.monotonic()
    r = call({"jsonrpc": "2.0", "id": name, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}, timeout)
    dt = (time.monotonic() - t0) * 1000
    res = r.get("result", {})
    texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
    parsed = None
    if texts:
        try: parsed = json.loads(texts[0])
        except Exception: parsed = texts[0]
    print(f"{name} {dt:.0f}ms err={res.get('isError')} {str(parsed)[:160]}", flush=True)
    return res.get("isError", False), parsed
call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "probe", "version": "0"}}})
tool("launch_app", {"bundle_id": "com.apple.calculator", "wait_seconds": 10})
e, st1 = tool("get_app_state", {"app": "com.apple.calculator", "max_elements": 40})
old_id = next((x["id"] for x in st1.get("elements", []) if x.get("description") == "7"), None)
print("old 7 id:", old_id)
tool("get_app_state", {"app": "com.apple.calculator", "max_elements": 40, "force_fresh": True})
print("click stale id (expect ELEMENT_STALE):", tool("click", {"element_id": old_id})[0])
print("hover denied app (expect SAFETY_DENIED_APP):", tool("hover", {"app": "com.apple.systempreferences", "match": {"query": "General", "role": "Button"}})[0])
print("press cmd+q denied app (expect SAFETY_DENIED_APP):", tool("press_key", {"key": "cmd+q", "app": "com.apple.systempreferences", "confirm": True})[0])
print("close_window bad index (expect WINDOW_NOT_FOUND):", tool("close_window", {"app": "com.apple.calculator", "window_index": 9})[0])
print("quit calc:", tool("press_key", {"key": "cmd+q", "app": "com.apple.calculator", "confirm": True})[0])
p.stdin.close(); p.wait(timeout=10); print("exit", p.returncode)
