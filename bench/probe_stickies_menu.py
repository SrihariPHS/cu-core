import os
import json, subprocess, threading, queue, time
subprocess.run(["osascript","-e",'tell application "Finder" to activate'],capture_output=True); time.sleep(0.5)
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
def front():
    return subprocess.run(["osascript","-e",'tell application "System Events" to get name of first application process whose frontmost is true'],capture_output=True,text=True,timeout=10).stdout.strip()
call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
print("front:", front())
print("launch:", tool("launch_app", {"bundle_id":"com.apple.Stickies","wait_seconds":10})[0])
time.sleep(0.5)
e, st = tool("get_app_state", {"app":"com.apple.Stickies","max_elements":10})
n0 = len(st.get("windows",[])) if isinstance(st,dict) else -1
print("windows before:", n0, "front:", front())
for i in range(3):
    e, r = tool("press_key", {"key":"cmd+w","app":"com.apple.Stickies"})
    time.sleep(0.5)
    e2, st2 = tool("get_app_state", {"app":"com.apple.Stickies","max_elements":10})
    n1 = len(st2.get("windows",[])) if isinstance(st2,dict) else -1
    print(f"cmd+w #{i}: err={e} via={r.get('via') if isinstance(r,dict) else r} windows {n0}->{n1} front={front()}")
    n0 = n1
    if n1 < 0: break
print("quit:", tool("press_key", {"key":"cmd+q","app":"com.apple.Stickies","confirm":True})[0], "front:", front())
p.stdin.close(); p.wait(timeout=10)
