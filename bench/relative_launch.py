#!/usr/bin/env python3
"""Relative launch timing: coreuse vs agent-desktop, alternating reps, same conditions.
3 reps x 3 apps x 2 servers. Cold launch each rep (pkill before). Records launch ms + first-state ms."""
import os
import json, statistics, subprocess, threading, queue, time

def front():
    try: return subprocess.run(["osascript", "-e", 'tell application "System Events" to get name of first application process whose frontmost is true'], capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception: return "?"

class MCP:
    def __init__(self, argv):
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.q = queue.Queue()
        threading.Thread(target=lambda: [self.q.put(l) for l in self.p.stdout], daemon=True).start()
        self.call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "rel", "version": "1"}}})
    def call(self, obj, timeout=60):
        self.p.stdin.write(json.dumps(obj) + "\n"); self.p.stdin.flush(); return json.loads(self.q.get(timeout=timeout))
    def tool(self, name, args=None, timeout=60):
        t0 = time.monotonic()
        r = self.call({"jsonrpc": "2.0", "id": name, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}, timeout)
        dt = (time.monotonic() - t0) * 1000
        res = r.get("result", {})
        texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
        parsed = None
        if texts:
            try: parsed = json.loads(texts[0])
            except Exception: parsed = texts[0]
        return dt, res.get("isError", False), parsed
    def stop(self):
        try: self.p.stdin.close(); self.p.wait(timeout=5)
        except Exception: self.p.kill()

APPS = [("Calculator", "com.apple.calculator", "Calculator"),
        ("Notes", "com.apple.Notes", "Notes"),
        ("Safari", "com.apple.Safari", "Safari")]
results = {"coreuse": {}, "agent-desktop": {}}
core = MCP([os.path.expanduser("~/.local/bin/coreuse")])
agent = MCP([os.path.expanduser("~/.local/node-v22.18.0-darwin-arm64/bin/agent-desktop"), "mcp"])

for rep in range(3):
    for app_name, bundle, proc_name in APPS:
        # coreuse cold launch
        subprocess.run(["pkill", "-x", proc_name], capture_output=True); time.sleep(0.8)
        dt, err, r = core.tool("launch_app", {"bundle_id": bundle, "wait_seconds": 10})
        dt_state, err2, _ = core.tool("get_app_state", {"app": bundle, "max_elements": 30})
        results["coreuse"].setdefault(app_name, []).append((round(dt), round(dt_state), err))
        print(f"rep{rep} coreuse   {app_name:11} launch={dt:7.0f}ms state={dt_state:6.0f}ms err={err}", flush=True)
        core.tool("press_key", {"key": "cmd+q", "app": bundle, "confirm": True})
        time.sleep(0.5)
        # agent-desktop cold launch (alternating immediately after, same conditions)
        subprocess.run(["pkill", "-x", proc_name], capture_output=True); time.sleep(0.8)
        dt, err, r = agent.tool("desktop_launch", {"app": bundle})
        dt_state, err2, _ = agent.tool("desktop_snapshot", {"app": app_name, "interactive_only": True, "timeout_ms": 15000})
        results["agent-desktop"].setdefault(app_name, []).append((round(dt), round(dt_state), err))
        print(f"rep{rep} agent     {app_name:11} launch={dt:7.0f}ms state={dt_state:6.0f}ms err={err}", flush=True)
        agent.tool("desktop_close_app", {"app": app_name})
        time.sleep(0.5)

core.stop(); agent.stop()
print("\n== MEDIANS (3 reps) ==")
for srv in results:
    for app, reps in results[srv].items():
        launches = sorted(x[0] for x in reps); states = sorted(x[1] for x in reps)
        print(f"{srv:14} {app:11} launch med={statistics.median(launches):7.0f}ms reps={launches} | state med={statistics.median(states):6.0f}ms reps={states}")
allc = [x[0] for v in results["coreuse"].values() for x in v]
alla = [x[0] for v in results["agent-desktop"].values() for x in v]
print(f"\nOVERALL launch median: coreuse={statistics.median(allc):.0f}ms agent-desktop={statistics.median(alla):.0f}ms")
json.dump(results, open(os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/cu-core/bench/relative-launch-results.json"), "w"), indent=1)
print("frontmost end:", front())
