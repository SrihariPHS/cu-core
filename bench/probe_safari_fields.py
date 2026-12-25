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
tool("launch_app", {"bundle_id":"com.apple.Safari","wait_seconds":10})
time.sleep(1.2)
e, st = tool("get_app_state", {"app":"com.apple.Safari","full":True,"detailed":True,"max_elements":500})
els = st.get("elements",[]) if isinstance(st,dict) else []
print("count:", st.get("element_count") if isinstance(st,dict) else st)
for x in els:
    if any(k in x["role"] for k in ("TextField","ComboBox","SearchField")) or "ddress" in str(x.get("description") or "") or "earch" in str(x.get("description") or ""):
        print(x["id"], x["role"], "title=", x.get("title"), "desc=", x.get("description"), "value=", repr(x.get("value"))[:60], "help=", x.get("help"), "actions=", x.get("actions")[:4] if x.get("actions") else None)
print("quit:", tool("press_key", {"key":"cmd+q","app":"com.apple.Safari","confirm":True})[0])
p.stdin.close(); p.wait(timeout=10)
