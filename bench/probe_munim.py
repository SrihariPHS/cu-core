import os
import json, subprocess, threading, queue, time, sys
p = subprocess.Popen([os.path.expanduser("~/.local/bin/munim-computer-use")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
q = queue.Queue()
threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
threading.Thread(target=lambda: [print("ERR:", l.rstrip(), file=sys.stderr) for l in p.stderr], daemon=True).start()
def call(obj, timeout=60):
    p.stdin.write(json.dumps(obj)+"\n"); p.stdin.flush(); return json.loads(q.get(timeout=timeout))
def tool(name, args=None, timeout=60):
    t0=time.monotonic()
    r = call({"jsonrpc":"2.0","id":name,"method":"tools/call","params":{"name":name,"arguments":args or {}}}, timeout)
    dt=(time.monotonic()-t0)*1000
    res=r.get("result",{})
    texts=[c.get("text","") for c in res.get("content",[]) if c.get("type")=="text"]
    print(f"== {name} ({dt:.0f}ms) err={res.get('isError')} ==\n{texts[0][:2500] if texts else res}")
    return texts[0] if texts else ""
call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
tool("launch_app", {"app":"com.apple.calculator"})
tool("get_app_state", {"app":"com.apple.calculator","query":"7"})
tool("press_key", {"key":"q","modifiers":["cmd"]})
p.stdin.close(); p.wait(timeout=10)
