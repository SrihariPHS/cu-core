#!/usr/bin/env python3
"""The `cu mcp` client against a fake daemon: a restart in mid-call must be answered, then work must go on.

    python3 tests/client.py
"""
import json, os, shutil, socket, subprocess, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
path = os.path.join(tempfile.mkdtemp(prefix="cu", dir="/tmp"), "s")

def listen():
    if os.path.exists(path): os.remove(path)
    s = socket.socket(socket.AF_UNIX); s.bind(path); s.listen(1); return s

server = listen()
p = subprocess.Popen([ROOT + "/build/cu", "mcp"], env={**os.environ, "CU_SOCK": path}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
conn = server.accept()[0]; f = conn.makefile("rw")
def ask(i, text="x"): p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"id": 99, "t": text}}) + "\n"); p.stdin.flush()
def answer(f): m = json.loads(f.readline()); f.write(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": len(m["params"]["t"])}) + "\n"); f.flush()

ask(1); answer(f); assert json.loads(p.stdout.readline()) == {"jsonrpc": "2.0", "id": 1, "result": 1}; print("ok   normal call")
threading.Thread(target=ask, args=(2, "é" * 300000)).start(); answer(f); assert json.loads(p.stdout.readline())["result"] == 300000; print("ok   600 KB call")
ask("abc"); f.readline(); server.close(); server = listen(); f.close(); conn.close()
r = json.loads(p.stdout.readline()); assert r["id"] == "abc" and r["result"]["isError"]; print("ok   daemon restart in mid-call is reported")
conn = server.accept()[0]; f = conn.makefile("rw"); ask(3); answer(f)
assert json.loads(p.stdout.readline())["id"] == 3; print("ok   next call goes to the new daemon")
# The daemon goes while a long call is still being sent, with another right behind it: that one must not be lost.
def both(): p.stdin.write("".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"t": t}}) + "\n" for i, t in ((4, "x" * 600000), (5, "xy")))); p.stdin.flush()
threading.Thread(target=both).start(); time.sleep(0.4); server.close(); server = listen(); f.close(); conn.close()
r = json.loads(p.stdout.readline()); assert r["id"] == 4 and r["result"]["isError"], r
conn = server.accept()[0]; conn.settimeout(3); f = conn.makefile("rw"); answer(f)
assert json.loads(p.stdout.readline()) == {"jsonrpc": "2.0", "id": 5, "result": 2}; print("ok   a call behind the one that failed goes to the new daemon")
# Many calls at once, with ids written in awkward ways: each one is answered exactly once.
ids = [i if i % 3 else f'a "quoted" id/é {i} ' + "x" * (i * 7) for i in range(100, 190)]
for i in ids: ask(i, "xx")
for _ in ids: f.readline()
m = [json.loads(json.dumps(i)) for i in ids[:10]]
for i in m: f.write('{"jsonrpc":"2.0","id":' + json.dumps(i, ensure_ascii=False).replace("/", "\\/") + ',"result":2}\n')  # the same ids, escaped another way
f.flush(); first = [json.loads(p.stdout.readline()) for _ in m]; assert [r["id"] for r in first] == m
server.close(); server = listen(); f.close(); conn.close()
rest = [json.loads(p.stdout.readline()) for _ in ids[10:]]
assert sorted(map(str, (r["id"] for r in rest))) == sorted(map(str, ids[10:])) and all(r["result"]["isError"] for r in rest); print("ok   90 open calls with awkward ids are each answered once")
conn = server.accept()[0]; f = conn.makefile("rw"); ask("last"); answer(f); assert json.loads(p.stdout.readline())["id"] == "last"
p.stdin.close(); assert p.wait(3) == 0; print("ok   exits when the client leaves")
# A client that pipes its calls in and closes its end still gets the answers; one that is gone altogether is not waited for.
def piped(out): return subprocess.Popen([ROOT + "/build/cu", "mcp"], env={**os.environ, "CU_SOCK": path}, stdin=subprocess.PIPE, stdout=out, text=True)
q = piped(subprocess.PIPE); c = server.accept()[0]; f = c.makefile("rw")
q.stdin.write('{"id":1,"params":{"t":"a"}}\n{"id":2,"params":{"t":"ab"}}'); q.stdin.close(); got = [json.loads(f.readline())["id"] for _ in range(2)]; time.sleep(0.7)
for i in got: f.write(json.dumps({"id": i, "result": i}) + "\n")
f.flush(); assert [json.loads(l)["result"] for l in q.stdout] == [1, 2] and q.wait(3) == 0; print("ok   answers still come after the input has ended")
q = piped(subprocess.PIPE); c = server.accept()[0]; f = c.makefile("rw"); q.stdin.write('{"id":1,"params":{"t":"a"}}\n'); q.stdin.flush(); f.readline(); q.stdin.close(); q.stdout.close()
assert q.wait(3) == 0; print("ok   a client that is gone is not waited for")
r = subprocess.run([ROOT + "/build/cu", "--help"], capture_output=True, text=True, timeout=3); assert r.returncode == 0 and "cu act" in r.stdout; print("ok   --help")

# One call from a shell whose daemon goes away without an answer is not a success.
q = subprocess.Popen([ROOT + "/build/cu", "state", "X"], env={**os.environ, "CU_SOCK": path}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
c = server.accept()[0]; c.recv(100); c.close(); assert q.wait(3) == 1 and "before it answered" in q.stderr.read(); print("ok   no answer is an error")
far = "/tmp/" + "x" * 200; r = subprocess.run([ROOT + "/build/cu", "ping"], env={**os.environ, "CU_SOCK": far}, capture_output=True, text=True, timeout=5); assert r.returncode and "too long" in r.stderr; print("ok   a path that is too long is refused, not cut short")
# Text-only is negotiated per MCP connection, including after a daemon restart.
q = subprocess.Popen([ROOT + "/build/cu", "--text-only", "mcp"], env={**os.environ, "CU_SOCK": path}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
c = server.accept()[0]; f = c.makefile("rw")
assert json.loads(f.readline()) == {"jsonrpc": "2.0", "method": "cu/options", "params": {"text_only": True}}
q.stdin.write('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{}}\n'); q.stdin.flush(); assert f.readline()
f.close(); c.close(); r = json.loads(q.stdout.readline()); assert r["id"] == 1 and r["result"]["isError"]; print("ok   text-only preface reports an interrupted call")
c = server.accept()[0]; f = c.makefile("rw"); assert json.loads(f.readline()) == {"jsonrpc": "2.0", "method": "cu/options", "params": {"text_only": True}}
q.stdin.write('{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{}}\n'); q.stdin.flush(); m = json.loads(f.readline()); f.write(json.dumps({"jsonrpc":"2.0","id":m["id"],"result":{"content":[{"type":"text","text":"ok"}]}}) + "\n"); f.flush()
assert json.loads(q.stdout.readline())["id"] == 2; q.stdin.close(); assert q.wait(3) == 0; print("ok   text-only preface is repeated after reconnect")
q = subprocess.Popen([ROOT + "/build/cu", "mcp", "--text-only"], env={**os.environ, "CU_SOCK": path}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
c = server.accept()[0]; f = c.makefile("r")
assert json.loads(f.readline())["params"]["text_only"] is True; q.stdin.close(); f.close(); c.close(); assert q.wait(3) == 0; print("ok   suffix text-only syntax negotiates the same mode")
server.close(); os.remove(path)

# The daemon and what is at its socket's place.
core, d = ROOT + "/build/cu-core", os.path.dirname(path)
def start(at): return subprocess.run([core], env={**os.environ, "CU_SOCK": at}, capture_output=True, text=True, timeout=5)
open(d + "/mine", "w").write("precious"); r = start(d + "/mine"); assert r.returncode and open(d + "/mine").read() == "precious"; print("ok   a file in the way is left alone")
assert "too long" in start(far).stderr and not [x for x in os.listdir("/tmp") if x.startswith("xxxx")]; print("ok   the daemon refuses a path that is too long")
s = socket.socket(socket.AF_UNIX); s.bind(path); s.close()  # left over: nobody listens
one = subprocess.Popen([core], env={**os.environ, "CU_SOCK": path}, stderr=subprocess.DEVNULL)
for _ in range(100):
    if subprocess.run([ROOT + "/build/cu", "ping"], env={**os.environ, "CU_SOCK": path}, capture_output=True, text=True).stdout.strip() == "pong": break
    time.sleep(0.05)
else: raise SystemExit("the daemon did not start over a socket that was left over")
assert os.stat(path).st_mode & 0o777 == 0o600; r = start(path); assert r.returncode and "already running" in r.stderr
assert subprocess.run([ROOT + "/build/cu", "ping"], env={**os.environ, "CU_SOCK": path}, capture_output=True, text=True).stdout.strip() == "pong"; one.kill(); one.wait(); print("ok   it takes over a socket that was left over, for its owner only, and never one that is in use")
shutil.rmtree(d)
