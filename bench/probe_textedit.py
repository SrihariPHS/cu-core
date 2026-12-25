import os
import json, subprocess, threading, queue, time, sys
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
print("launch:", tool("launch_app", {"bundle_id":"com.apple.TextEdit","wait_seconds":10}))
print("wait:", tool("wait", {"seconds":0.8}))
e, st = tool("get_app_state", {"app":"com.apple.TextEdit","full":True,"max_elements":300})
els = st.get("elements",[]) if isinstance(st,dict) else []
print("full state count:", st.get("element_count") if isinstance(st,dict) else st, "returned:", st.get("returned_count") if isinstance(st,dict) else "")
for x in els:
    if "Text" in x["role"] or x.get("value"): print(" ", x["id"], x["role"], "title=", x.get("title"), "desc=", x.get("description"), "value=", repr(x.get("value"))[:80])
ta = next((x for x in els if "TextArea" in x["role"] or "TextField" in x["role"]), None)
print("textarea:", ta and ta["id"])
if ta:
    print("set:", tool("set_value", {"element_id":ta["id"],"value":"coreuse-bench-42"}))
    print("wait:", tool("wait", {"seconds":0.3}))
    e, st2 = tool("get_app_state", {"app":"com.apple.TextEdit","query":"coreuse-bench-42","max_elements":100})
    els2 = st2.get("elements",[]) if isinstance(st2,dict) else []
    print("query state returned:", st2.get("returned_count") if isinstance(st2,dict) else st2, [(x["id"],x["role"],repr(x.get("value"))[:60]) for x in els2])
    e, st3 = tool("get_app_state", {"app":"com.apple.TextEdit","full":True,"max_elements":300})
    els3 = st3.get("elements",[]) if isinstance(st3,dict) else []
    print("full after:", [(x["id"],x["role"],repr(x.get("value"))[:60]) for x in els3 if "Text" in x["role"]])
print("quit:", tool("press_key", {"key":"cmd+q","app":"com.apple.TextEdit","confirm":True}))
time.sleep(0.6)
e, st4 = tool("get_app_state", {"app":"com.apple.TextEdit","query":"Save","max_elements":50})
els4 = st4.get("elements",[]) if isinstance(st4,dict) else []
print("save dialog elems:", [(x["id"],x["role"],x.get("title"),x.get("description")) for x in els4])
ds = next((x for x in els4 if (x.get("title") or x.get("description") or "")=="Don't Save"), None)
if ds: print("dontsave click:", tool("click", {"element_id":ds["id"]}))
p.stdin.close(); p.wait(timeout=10); print("exit:", p.returncode)
