import os
import json, subprocess, threading, queue, time
def front():
    return subprocess.run(["osascript","-e",'tell application "System Events" to get name of first application process whose frontmost is true'],capture_output=True,text=True,timeout=10).stdout.strip()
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
call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
subprocess.run(["pkill","-x","Terminal"]); time.sleep(0.5)
print("front:", front())
print("launch Terminal:", tool("launch_app", {"bundle_id":"com.apple.Terminal","wait_seconds":10})[0], "front:", front())
e, r = tool("press_key", {"key":"cmd+n","app":"com.apple.Terminal"})
print("cmd+n err=", e, "via=", r.get("via") if isinstance(r,dict) else r, "front immediate:", front())
for d in [0.1, 0.2, 0.4, 0.8]:
    time.sleep(d); print(f" front after +{d}:", front())
print("quit:", tool("press_key", {"key":"cmd+q","app":"com.apple.Terminal","confirm":True})[0], "front:", front())
time.sleep(0.5); print("front final:", front())
p.stdin.close(); p.wait(timeout=10)
