import os
import json, subprocess, threading, queue, time, sys
def run(binary, name, state_args):
    p = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    q = queue.Queue()
    threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()
    def call(obj, timeout=60):
        p.stdin.write(json.dumps(obj)+"\n"); p.stdin.flush(); return json.loads(q.get(timeout=timeout))
    def tool(n, a=None, timeout=60):
        t0=time.monotonic(); r=call({"jsonrpc":"2.0","id":n,"method":"tools/call","params":{"name":n,"arguments":a or {}}}, timeout)
        dt=(time.monotonic()-t0)*1000; res=r.get("result",{})
        texts=[c.get("text","") for c in res.get("content",[]) if c.get("type")=="text"]
        return dt, (texts[0] if texts else "")
    call({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}})
    if name=="munim":
        print(name, "launch", tool("launch_app", {"app":"com.apple.Safari"})[0])
        for args in [{"app":"com.apple.Safari"}, {"app":"com.apple.Safari","query":"Example"}, {"app":"com.apple.Safari","query":"Address"}]:
            dt,t = tool("get_app_state", args); print(f" munim state {args.get('query','full')} {dt:.0f}ms len={len(t)} first={t[:120]!r}")
        print(name, "quit", tool("press_key", {"key":"q","modifiers":["cmd"]})[0])
    else:
        print(name, "launch", tool("launch_app", {"bundle_id":"com.apple.Safari","wait_seconds":10})[0])
        time.sleep(1.0)
        for args in [{"app":"com.apple.Safari","full":True,"max_elements":5000}, {"app":"com.apple.Safari","query":"Example"}, {"app":"com.apple.Safari","query":"Address"}]:
            dt,t = tool("get_app_state", args)
            try: d=json.loads(t); cnt=(d.get("element_count"), d.get("matched_count"), d.get("returned_count"))
            except Exception: cnt=t[:100]
            print(f" coreuse state {args.get('query','full')} {dt:.0f}ms len={len(t)} counts={cnt}")
        print(name, "quit", tool("press_key", {"key":"cmd+q","app":"com.apple.Safari","confirm":True})[0])
    p.stdin.close(); p.wait(timeout=10)
subprocess.run(["pkill","-x","Safari"]); time.sleep(0.8)
run(os.path.expanduser("~/.local/bin/coreuse"),"coreuse",None)
time.sleep(0.8)
run(os.path.expanduser("~/.local/bin/munim-computer-use"),"munim",None)
