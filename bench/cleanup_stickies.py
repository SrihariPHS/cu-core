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
call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"cleanup","version":"0"}}})
tool("launch_app", {"bundle_id":"com.apple.Stickies","wait_seconds":10})
print("activate (cleanup only):", tool("activate_app", {"app":"com.apple.Stickies"})[0])
time.sleep(0.5)
for i in range(15):
    e, st = tool("get_app_state", {"app":"com.apple.Stickies","max_elements":20})
    wins = st.get("windows",[]) if isinstance(st,dict) else []
    if not wins: print("all stickies windows closed"); break
    e2, r = tool("close_window", {"app":"com.apple.Stickies","window_index":0})
    print(i, len(wins), "->", "ERR" if e2 else r.get("via"))
    if e2:
        print("fallback cmd+w:", tool("press_key", {"key":"cmd+w","app":"com.apple.Stickies"})[0])
    time.sleep(0.35)
print("quit:", tool("press_key", {"key":"cmd+q","app":"com.apple.Stickies","confirm":True})[0])
p.stdin.close(); p.wait(timeout=10)
