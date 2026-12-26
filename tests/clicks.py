#!/usr/bin/env python3
"""Things that were said to be done and were not, each on a page of its own in a Chrome behind Finder. Judged by what the page heard.

    CU_SOCK=~/.cu/dev.sock python3 tests/clicks.py
"""
import http.server, json, os, shutil, signal, socket, subprocess, sys, tempfile, threading, time

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); failed = 0
if not os.path.exists(CHROME): print("skipped: no Chrome"); sys.exit()
PAGE = """<!doctype html><meta charset=utf-8><title>Clicks</title><div id=all></div><p><label>Volume <input id=v type=range min=0 max=1000 step=10 value=20></label>
<p><label>Note <textarea id=n>red one and red two</textarea></label>
<script>const s={choice:'',box:'',tick:false,presses:0};const say=()=>fetch('/say',{method:'POST',body:JSON.stringify({...s,volume:v.value,note:n.value})});
function draw(){all.innerHTML=`<ul role=listbox aria-label=Answer>${['Yes','No','Not sure'].map(o=>`<li role=option tabindex=-1 aria-selected=${s.choice===o}>${o}</li>`).join('')}</ul>
<input placeholder=River><p><label><input type=checkbox ${s.tick?'checked':''}> Tick</label><p><button>Count</button>`;
all.querySelectorAll('li').forEach(l=>l.onclick=()=>{s.choice=l.textContent;draw();say()});const b=all.querySelector('input');b.value=s.box;b.oninput=()=>{s.box=b.value;say()};
all.querySelector('[type=checkbox]').onchange=e=>{s.tick=e.target.checked;draw();say()};all.querySelector('button').onclick=()=>{s.presses++;draw();say()}}
draw();say();v.onchange=n.oninput=say</script>"""
heard = {}
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self): b = PAGE.encode(); self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self): heard.update(json.loads(self.rfile.read(int(self.headers["Content-Length"])))); self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
    def log_message(self, *a): pass
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler); server.daemon_threads = True; threading.Thread(target=server.serve_forever, daemon=True).start()
s = socket.socket(socket.AF_UNIX); s.connect(os.path.expanduser(os.environ.get("CU_SOCK", "~/.cu/dev.sock"))); f = s.makefile("rw"); n = 0
def tool(name, **args):
    global n; n += 1
    f.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n"); f.flush()
    t = time.perf_counter(); r = json.loads(f.readline())["result"]; ms = (time.perf_counter() - t) * 1000; time.sleep(0.15); return r["content"][0]["text"], r["isError"], ms
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:900]), flush=True); failed += not ok

D = tempfile.mkdtemp(prefix="cu-clicks-"); p = subprocess.Popen([CHROME, f"--user-data-dir={D}/p", "--no-first-run", "--no-default-browser-check", f"http://127.0.0.1:{server.server_address[1]}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
fixture = None
try:
    stop = time.time() + 20
    while not heard and time.time() < stop: time.sleep(0.1)
    time.sleep(1); act = lambda *steps: tool("act", app=str(p.pid), steps=list(steps)); tool("state", app=str(p.pid)); subprocess.run(["open", "-a", "Finder"]); time.sleep(1)
    o = act({"click": "Not sure"}); check(heard["choice"] == "Not sure" and heard["box"] == "", "the last choice of a list is no name for the box after it", (o, heard))
    lost = 0
    for i in range(12):
        was = heard["presses"]; o = act({"set": "Tick", "value": i % 2 == 0}, {"click": "Count"}); lost += heard["presses"] != was + 1 or heard["tick"] != (i % 2 == 0)
    check(not lost, f"a click right after a tick, on a page that draws itself anew ({lost} of 12 lost)", (o, heard))
    took = []
    for want in (500, 510, 990, 0, 370, 380):
        o = act({"set": "Volume", "value": want}); took.append(o[2])
        if heard["volume"] != str(want) or o[1]: break
    check(heard["volume"] == str(want) and "closest" not in o[0], f"a slider goes exactly where it is told to ({max(took):.0f} ms at most)", (want, o, heard))
    o = act({"replace": "Note", "find": "red", "with": "blue"}); check(heard["note"] == "blue one and red two" and not o[1], f"replace in a text on a page ({o[2]:.0f} ms)", (o, heard))

    exe = ROOT + "/build/CuFixture.app"; there = lambda: set(subprocess.run(["pgrep", "-x", "CuFixture"], capture_output=True, text=True).stdout.split()); before = there()
    subprocess.run(["open", "-g", "-n", "--env", f"CU_FIXTURE_LOG={D}/log.json", exe], check=True); time.sleep(2); fixture = int((there() - before).pop())
    tool("act", app=str(fixture), steps=[{"set": "Full name", "value": "a"}]); os.kill(fixture, signal.SIGSTOP); o = tool("act", app=str(fixture), steps=[{"click": "Load Data"}])
    check(o[1] and "not answering" in o[0] and o[2] < 12000, f"an app that is frozen is said to be ({o[2] / 1000:.1f} s)", o)
    os.kill(fixture, signal.SIGCONT); time.sleep(0.5); o = tool("act", app=str(fixture), steps=[{"set": "Full name", "value": "back"}]); check(not o[1] and "back" in o[0], "and works again once it is back", o)
finally:
    p.kill(); fixture and os.kill(fixture, signal.SIGKILL); time.sleep(0.5); shutil.rmtree(D, ignore_errors=True)
print("all passed" if not failed else f"{failed} failed"); sys.exit(bool(failed))
