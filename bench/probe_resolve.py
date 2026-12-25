import os
import json, subprocess, threading, queue, time
p = subprocess.Popen([os.path.expanduser("~/.local/bin/coreuse")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
q = queue.Queue()
threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
def call(obj, timeout=45):
    p.stdin.write(json.dumps(obj)+"\n"); p.stdin.flush(); return json.loads(q.get(timeout=timeout))
def tool(name, args=None, timeout=45):
    r = call({"jsonrpc":"2.0","id":name,"method":"tools/call","params":{"name":name,"arguments":args or {}}}, timeout)
    res=r.get("result",{}); texts=[c.get("text","") for c in res.get("content",[]) if c.get("type")=="text"]
    try: return res.get("isError",False), (json.loads(texts[0]) if texts else res)
    except Exception: return res.get("isError",False), (texts[0] if texts else res)
call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
subprocess.run(["pkill","-x","Calculator"]); time.sleep(0.5)
e, r = tool("launch_app", {"bundle_id":"com.apple.calculator","wait_seconds":10})
print("launch:", e, r)
pid = r.get("pid") if isinstance(r,dict) else None
for label, args in [("by bundle str", {"app":"com.apple.calculator","max_elements":5}),
                    ("by name", {"app":"Calculator","max_elements":5}),
                    ("by pid int", {"pid":pid,"max_elements":5}),
                    ("by bundle_id param", {"bundle_id":"com.apple.calculator","max_elements":5})]:
    e2, r2 = tool("get_app_state", args)
    print(label, "err=", e2, str(r2)[:160])
print("ps:", subprocess.run(["pgrep","-x","Calculator"],capture_output=True,text=True).stdout.strip() or "NOT RUNNING")
time.sleep(1.0)
e2, r2 = tool("get_app_state", {"app":"com.apple.calculator","max_elements":5})
print("by bundle after 1s err=", e2, str(r2)[:120])
print("ps2:", subprocess.run(["pgrep","-x","Calculator"],capture_output=True,text=True).stdout.strip() or "NOT RUNNING")
p.stdin.close(); p.wait(timeout=10)
