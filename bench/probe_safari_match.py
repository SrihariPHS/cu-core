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
print("launch:", tool("launch_app", {"bundle_id":"com.apple.Safari","wait_seconds":10})[0])
print("wait:", tool("wait", {"seconds":1.2})[0])
e, st = tool("get_app_state", {"app":"com.apple.Safari","query":"Address","max_elements":50})
els = st.get("elements",[]) if isinstance(st,dict) else []
print("query Address returned:", st.get("returned_count") if isinstance(st,dict) else st)
for x in els: print(" ", x["id"], x["role"], "title=", x.get("title"), "desc=", x.get("description"), "value=", repr(x.get("value"))[:50])
e, r = tool("set_value", {"app":"com.apple.Safari","match":{"query":"Address","role":"TextField"},"value":"https://example.com","submit":True})
print("set_match(TextField):", e, str(r)[:300])
e, r = tool("set_value", {"app":"com.apple.Safari","match":{"query":"Address"},"value":"https://example.com","submit":True})
print("set_match(any):", e, str(r)[:300])
print("quit:", tool("press_key", {"key":"cmd+q","app":"com.apple.Safari","confirm":True})[0])
p.stdin.close(); p.wait(timeout=10)
