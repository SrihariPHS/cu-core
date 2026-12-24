import os
import json, subprocess, threading, queue, time, sys
def run(binary, name):
    p = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    q = queue.Queue()
    threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
    def call(obj, timeout=90):
        p.stdin.write(json.dumps(obj)+"\n"); p.stdin.flush(); return json.loads(q.get(timeout=timeout))
    def tool(n, a=None, timeout=90):
        t0=time.monotonic(); r=call({"jsonrpc":"2.0","id":n,"method":"tools/call","params":{"name":n,"arguments":a or {}}}, timeout)
        dt=(time.monotonic()-t0)*1000; res=r.get("result",{})
        texts=[c.get("text","") for c in res.get("content",[]) if c.get("type")=="text"]
        t = texts[0] if texts else ""
        print(f"[{name}] {n} {dt:8.0f}ms err={res.get('isError')} len={len(t)} {t[:80]!r}")
        return dt, t
    call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
    if name=="aside":
        tool("list_apps")
        tool("launch_app", {"app":"com.apple.clock","wait_seconds":10})
        tool("get_app_state", {"app":"com.apple.clock"})
        tool("get_app_state", {"app":"com.apple.clock"})
        tool("get_app_state", {"app":"com.apple.clock","query":"World"})
        tool("press_key", {"key":"q","modifiers":["cmd"]})
    else:
        tool("list_apps")
        tool("launch_app", {"bundle_id":"com.apple.clock","wait_seconds":10})
        tool("get_app_state", {"app":"com.apple.clock"})
        tool("get_app_state", {"app":"com.apple.clock"})
        tool("get_app_state", {"app":"com.apple.clock","query":"World"})
        tool("press_key", {"key":"cmd+q","app":"com.apple.clock","confirm":True})
    p.stdin.close(); p.wait(timeout=10)
subprocess.run(["pkill","-x","Clock"]); time.sleep(0.8)
print("=== ASIDE cold (fresh process) ==="); run(os.path.expanduser("~/.local/bin/munim-computer-use"),"aside")
time.sleep(0.8)
print("=== COREUSE cold ==="); run(os.path.expanduser("~/.local/bin/coreuse"),"coreuse")
