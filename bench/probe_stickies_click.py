import os
import json, subprocess, threading, queue, time
def front():
    return subprocess.run(["osascript","-e",'tell application "System Events" to get name of first application process whose frontmost is true'],capture_output=True,text=True,timeout=10).stdout.strip()
def gui_windows():
    r = subprocess.run(["osascript","-e",'tell application "System Events" to tell process "Stickies" to get name of every window'],capture_output=True,text=True,timeout=15)
    return r.stdout.strip()[:300]
subprocess.run(["osascript","-e",'tell application "Stickies" to activate'],capture_output=True); time.sleep(0.8)
print("front:", front(), "| gui windows:", gui_windows())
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
e, st = tool("get_app_state", {"app":"com.apple.Stickies","full":True,"detailed":True,"max_elements":2000})
els = st.get("elements",[]) if isinstance(st,dict) else []
wins = st.get("windows",[]) if isinstance(st,dict) else []
print("ax windows:", len(wins))
closes = [x for x in els if x["role"]=="AXButton" and (x.get("description")=="close")]
print("close buttons:", [(x["id"], x.get("frame")) for x in closes[:4]])
if closes:
    c = closes[0]; f = c["frame"]; cx, cy = f["x"]+f["w"]/2, f["y"]+f["h"]/2
    print("click(id) close btn:", tool("click", {"element_id":c["id"]}))
    time.sleep(0.6)
    print("after click(id) gui windows:", gui_windows(), "front:", front())
p.stdin.close(); p.wait(timeout=10)
