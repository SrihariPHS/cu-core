import os
import json, subprocess, threading, queue, time, sys
mode = sys.argv[1] if len(sys.argv)>1 else "finder"
if mode=="finder":
    subprocess.run(["osascript","-e",'tell application "Finder" to activate'],capture_output=True); time.sleep(0.6)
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
print(mode, "launch:", e, r if isinstance(r,str) else r.get("pid"))
pid = r.get("pid") if isinstance(r,dict) else None
for i in range(8):
    time.sleep(0.4)
    alive = subprocess.run(["pgrep","-x","Calculator"],capture_output=True,text=True).stdout.strip()
    e2, apps = tool("list_apps", {})
    found = any(a.get("pid")==pid for a in apps.get("apps",[])) if isinstance(apps,dict) else "?"
    e3, st = tool("get_app_state", {"app":"com.apple.calculator","max_elements":5})
    print(f" t+{(i+1)*0.4:.1f}s ps={alive or 'DEAD'} list_apps_found={found} state_err={e3}")
    if not alive: break
p.stdin.close(); p.wait(timeout=10)
