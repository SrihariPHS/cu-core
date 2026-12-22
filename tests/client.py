#!/usr/bin/env python3
"""The `cu mcp` client against a fake daemon: a restart in mid-call must be answered, then work must go on.

    python3 tests/client.py
"""
import json, os, socket, subprocess, tempfile, threading, time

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
p.stdin.close(); assert p.wait(3) == 0; print("ok   exits when the client leaves")
