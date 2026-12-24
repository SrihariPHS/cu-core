import os
import json, subprocess, threading, queue, time
def run(label, first_query):
    subprocess.run(["pkill","-x","Clock"]); time.sleep(0.6)
    p = subprocess.Popen([os.path.expanduser("~/.local/bin/munim-computer-use")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    q = queue.Queue()
    threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
    def call(obj, timeout=120):
        p.stdin.write(json.dumps(obj)+"\n"); p.stdin.flush(); return json.loads(q.get(timeout=timeout))
    def tool(n, a=None, timeout=120):
        t0=time.monotonic(); r=call({"jsonrpc":"2.0","id":n,"method":"tools/call","params":{"name":n,"arguments":a or {}}}, timeout)
        dt=(time.monotonic()-t0)*1000; res=r.get("result",{})
        texts=[c.get("text","") for c in res.get("content",[]) if c.get("type")=="text"]
        print(f"[{label}] {n} {str(a)[:60]} {dt:8.0f}ms err={res.get('isError')} len={len(texts[0]) if texts else 0}")
        return dt
    call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
    tool("launch_app", {"app":"com.apple.clock","wait_seconds":10})
    if first_query:
        tool("get_app_state", {"app":"com.apple.clock","query":"World"})
        tool("get_app_state", {"app":"com.apple.clock","query":"World"})
    else:
        tool("get_app_state", {"app":"com.apple.clock"})
    tool("press_key", {"key":"q","modifiers":["cmd"]})
    p.stdin.close(); p.wait(timeout=10)
print("=== aside FIRST state = query World ==="); run("first-query", True)
print("=== aside FIRST state = full ==="); run("first-full", False)
