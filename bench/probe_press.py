import json, subprocess, threading, queue, time, os
env = dict(os.environ); env["COREUSE_TIMING"]="1"
p = subprocess.Popen([os.path.expanduser("~/.local/bin/coreuse")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1, env=env)
q = queue.Queue()
threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
threading.Thread(target=lambda: [print("SRVERR:", l.rstrip()) for l in p.stderr], daemon=True).start()
def call(obj, timeout=45):
    p.stdin.write(json.dumps(obj)+"\n"); p.stdin.flush(); return json.loads(q.get(timeout=timeout))
def tool(name, args=None, timeout=45):
    t0=time.monotonic(); r=call({"jsonrpc":"2.0","id":name,"method":"tools/call","params":{"name":name,"arguments":args or {}}}, timeout)
    dt=(time.monotonic()-t0)*1000; res=r.get("result",{})
    texts=[c.get("text","") for c in res.get("content",[]) if c.get("type")=="text"]
    print(f"{name} {args} {dt:.0f}ms err={res.get('isError')} {texts[0][:120] if texts else ''}")
    return dt
call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
subprocess.run(["pkill","-x","Calculator"]); time.sleep(0.6)
subprocess.run(["osascript","-e",'tell application "Finder" to activate'],capture_output=True); time.sleep(0.4)
tool("launch_app", {"bundle_id":"com.apple.calculator","wait_seconds":10})
tool("get_app_state", {"app":"com.apple.calculator","max_elements":10})
tool("press_key", {"key":"Return","app":"com.apple.calculator"})
tool("press_key", {"key":"cmd+q","app":"com.apple.calculator","confirm":True})
time.sleep(0.5)
print("calc alive?", subprocess.run(["pgrep","-x","Calculator"],capture_output=True,text=True).stdout.strip() or "NO")
tool("launch_app", {"bundle_id":"com.apple.calculator","wait_seconds":10})
tool("press_key", {"key":"cmd+q","app":"com.apple.calculator","confirm":True})
time.sleep(0.5)
print("calc alive2?", subprocess.run(["pgrep","-x","Calculator"],capture_output=True,text=True).stdout.strip() or "NO")
p.stdin.close(); p.wait(timeout=10)
