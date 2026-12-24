"""One agent: a `cu mcp` process, spoken to the way an AI client does."""
import json, os, subprocess, sys, time

sys.stdout.reconfigure(encoding="utf-8") # what an app shows may not fit the console's own letters

CU = os.environ.get("CU", "cu")

class Agent:
    def __init__(self):
        self.p = subprocess.Popen([CU, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1, env={**os.environ, "CU_TRACE": os.environ.get("CU_TRACE", "")} if "CU_TRACE" in os.environ else None)
        self.n = 0; self.ask("initialize", protocolVersion="2025-06-18", clientInfo={"name": "test"})
    def send(self, method, **params):
        self.n += 1; self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n"); self.p.stdin.flush()
    def ask(self, method, **params): self.send(method, **params); return json.loads(self.p.stdout.readline())["result"]
    def tool(self, name, **args):
        t = time.perf_counter(); r = self.ask("tools/call", name=name, arguments=args)
        return r["content"][0]["text"], r.get("isError", False), (time.perf_counter() - t) * 1000
    def act(self, app, *steps, **k): return self.tool("act", app=app, steps=list(steps), **k)
    def close(self): self.p.stdin.close(); self.p.wait(5)

failed = 0
def check(ok, what, detail=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "\n     " + str(detail)[:2500]), flush=True); failed += not ok
def done(): print("all passed" if not failed else f"{failed} failed"); raise SystemExit(failed > 0)
