import os
import json, subprocess, threading, queue, time
def gui_count():
    r = subprocess.run(["osascript","-e",'tell application "System Events" to tell process "Stickies" to get name of every window'],capture_output=True,text=True,timeout=15)
    parts = [x for x in r.stdout.strip().split(",")] if r.stdout.strip() else []
    return len(parts), r.stdout.strip()[:150]
subprocess.run(["osascript","-e",'tell application "Stickies" to activate'],capture_output=True); time.sleep(0.6)
print("before:", gui_count())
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
print("coord click (276,44):", tool("click", {"x":276,"y":44,"pid":40724})[0])
time.sleep(0.6)
print("after coord click:", gui_count())
print("cmd+w via menu:", tool("press_key", {"key":"cmd+w","app":"com.apple.Stickies"})[0])
time.sleep(0.6)
print("after cmd+w:", gui_count())
p.stdin.close(); p.wait(timeout=10)
