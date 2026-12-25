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
    return dt, res.get("isError", False), parsed
call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "probe", "version": "0"}}})
for rep in range(3):
    subprocess.run(["pkill", "-x", "Calculator"], capture_output=True); time.sleep(0.7)
    dt, e, r = tool("launch_app", {"bundle_id": "com.apple.calculator", "wait_seconds": 10})
    pid = r.get("pid") if isinstance(r, dict) else None
    at, ae, ar = tool("activate_app", {"app": "com.apple.calculator"})
    pd_, pe, pr = tool("press_key", {"key": "cmd+q", "app": "com.apple.calculator", "confirm": True})
    time.sleep(0.8)
    alive = subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True, text=True).stdout.strip()
    print(f"rep{rep}: launch={dt:.0f}ms activate={at:.0f}ms press_cmd+q={pd_:.0f}ms err={pe} via={pr.get('via') if isinstance(pr,dict) else pr} pid={pid} alive_after={alive or 'DEAD'}")
p.stdin.close(); p.wait(timeout=10); print("exit", p.returncode)
