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
print("launch stickies:", tool("launch_app", {"bundle_id":"com.apple.Stickies","wait_seconds":10}))
print("activate:", tool("activate_app", {"app":"com.apple.Stickies"})[0])
print("cmd+n:", tool("press_key", {"key":"cmd+n","app":"com.apple.Stickies"})[0])
time.sleep(0.6)
e, st = tool("get_app_state", {"app":"com.apple.Stickies","full":True,"max_elements":200})
els = st.get("elements",[]) if isinstance(st,dict) else []
print("stickies windows:", [(w.get("title"), w.get("frame")) for w in st.get("windows",[])] if isinstance(st,dict) else st)
print("close buttons:", [(x["id"], x["role"], x.get("subrole")) for x in els if x.get("subrole")][:6])
print("close_window:", tool("close_window", {"app":"com.apple.Stickies","window_index":0}))
time.sleep(0.5)
e, st2 = tool("get_app_state", {"app":"com.apple.Stickies","max_elements":50})
print("after close windows:", st2.get("windows") if isinstance(st2,dict) else st2)
print("quit stickies:", tool("press_key", {"key":"cmd+q","app":"com.apple.Stickies","confirm":True})[0])
print("launch calc:", tool("launch_app", {"bundle_id":"com.apple.calculator","wait_seconds":10})[0])
print("close calc window:", tool("close_window", {"app":"com.apple.calculator"}))
time.sleep(0.4)
print("calc still running state:", tool("get_app_state", {"app":"com.apple.calculator","max_elements":20})[1])
p.stdin.close(); p.wait(timeout=10); print("exit:", p.returncode)
