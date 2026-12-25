#!/usr/bin/env python3
"""coreuse vs munim-computer-use benchmark: same 10 apps, same objectives, per-server adapters.
Usage: python3 bench/bench.py --server munim|coreuse [--apps calc,textedit] [--label baseline]
Prints per-app + total scoreboard; writes bench/results-<server>-<label>.json"""
import argparse, json, os, re, statistics, subprocess, sys, threading, time, queue

BENCH_APPS_QUIT = ["Calculator", "TextEdit", "Safari", "Terminal", "Calendar", "Clock", "Dictionary", "Reminders"]

def quit_apps():
    for a in BENCH_APPS_QUIT:
        subprocess.run(["pkill", "-x", a], capture_output=True)
    time.sleep(0.8)

class Server:
    def __init__(self, name, binary):
        self.name = name; self.binary = binary
        self.calls = 0; self.lat = {}   # tool -> [ms]
        self.start()
    def start(self):
        self.p = subprocess.Popen([self.binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.q = queue.Queue()
        threading.Thread(target=lambda: [self.q.put(l) for l in self.p.stdout], daemon=True).start()
        self._call_raw({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                                   "clientInfo": {"name": "bench", "version": "1"}}}, timeout=30)
    def restart(self):
        try: self.p.kill()
        except Exception: pass
        self.start()
    def _send(self, obj):
        self.p.stdin.write(json.dumps(obj) + "\n"); self.p.stdin.flush()
    def _call_raw(self, obj, timeout=45):
        self._send(obj)
        line = self.q.get(timeout=timeout)
        return json.loads(line)
    def tool(self, name, args=None, timeout=45):
        t0 = time.monotonic()
        try:
            r = self._call_raw({"jsonrpc": "2.0", "id": name, "method": "tools/call",
                                "params": {"name": name, "arguments": args or {}}}, timeout)
        except queue.Empty:
            raise TimeoutError(f"{self.name} tool {name} timed out after {timeout}s")
        dt = (time.monotonic() - t0) * 1000
        self.calls += 1
        self.lat.setdefault(name, []).append(dt)
        res = r.get("result", {})
        texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
        text = texts[0] if texts else ""
        return res.get("isError", False), text, dt
    def stop(self):
        try:
            self.p.stdin.close(); self.p.wait(timeout=5)
        except Exception:
            self.p.kill()

# ---------- adapters (equivalent direct-call usage for both servers in baseline mode) ----------

class Munim:
    """munim: text outline states, [eXX] ids, modifiers-array press_key."""
    def __init__(self, srv): self.s = srv
    def launch(self, bundle, name=None):
        e, t, _ = self.s.tool("launch_app", {"app": bundle, "wait_seconds": 10})
        return not e, t
    def activate(self, bundle):
        e, t, _ = self.s.tool("activate_app", {"app": bundle}); return not e, t
    def state(self, bundle, query=None):
        args = {"app": bundle}
        if query: args["query"] = query
        e, t, _ = self.s.tool("get_app_state", args)
        elems = []
        for line in t.splitlines():
            m = re.search(r'\[e(\d+)\]\s+(\S+)(?:\s+"([^"]*)")?', line)
            if m: elems.append({"id": f"e{m.group(1)}", "role": m.group(2), "label": m.group(3) or "", "value": ""})
        wins = 0
        m = re.search(r"windows=(\d+)", t)
        if m: wins = int(m.group(1))
        return {"ok": not e, "raw": t, "elements": elems, "windows": wins}
    def click_id(self, eid, return_state=False):
        a = {"element_id": eid}
        if return_state: a["return_state"] = True
        e, t, _ = self.s.tool("click", a); return not e, t
    def set_value_id(self, eid, value):
        e, t, _ = self.s.tool("set_value", {"element_id": eid, "value": value}); return not e, t
    def type_text(self, text, eid=None):
        a = {"text": text}
        if eid: a["element_id"] = eid
        e, t, _ = self.s.tool("type_text", a); return not e, t
    def press(self, chord):
        parts = [p.strip() for p in chord.split("+")]
        mods = [p for p in parts[:-1] if p in ("cmd", "ctrl", "alt", "shift")]
        a = {"key": parts[-1]}
        if mods: a["modifiers"] = mods
        e, t, _ = self.s.tool("press_key", a); return not e, t
    def hover_id(self, eid):
        e, t, _ = self.s.tool("hover", {"element_id": eid}); return not e, t
    def wait(self, sec):
        e, t, _ = self.s.tool("wait", {"seconds": sec}); return not e, t
    def quit(self, bundle):
        try: return self.press("cmd+q")
        except Exception: return False, ""
    def display_has(self, st, needle):
        return any("StaticText" in ln and needle in ln for ln in st["raw"].splitlines())

class Coreuse:
    """coreuse baseline: JSON states, element ids, chord press_key. (opt mode extra paths added later)"""
    def __init__(self, srv, opt=False): self.s = srv; self.opt = opt
    def launch(self, bundle, name=None):
        e, t, _ = self.s.tool("launch_app", {"bundle_id": bundle, "wait_seconds": 10})
        return not e, t
    def activate(self, bundle):
        e, t, _ = self.s.tool("activate_app", {"app": bundle}); return not e, t
    def state(self, bundle, query=None):
        a = {"app": bundle}
        if query: a["query"] = query
        e, t, _ = self.s.tool("get_app_state", a)
        try: d = json.loads(t)
        except Exception: return {"ok": False, "raw": t, "elements": [], "windows": 0}
        elems = [{"id": x["id"], "role": x["role"], "label": x.get("title") or x.get("description") or "",
                  "value": x.get("value") or ""} for x in d.get("elements", [])]
        return {"ok": not e and "error" not in d, "raw": t, "elements": elems,
                "windows": len(d.get("windows", [])), "json": d}
    def click_id(self, eid, return_state=False):
        a = {"element_id": eid}
        if return_state: a["return_state"] = True
        e, t, _ = self.s.tool("click", a); return not e, t
    def set_value_id(self, eid, value):
        e, t, _ = self.s.tool("set_value", {"element_id": eid, "value": value}); return not e, t
    def type_text(self, text, eid=None):
        a = {"text": text}
        if eid: a["element_id"] = eid
        e, t, _ = self.s.tool("type_text", a); return not e, t
    def press(self, chord):
        e, t, _ = self.s.tool("press_key", {"key": chord, "confirm": True}); return not e, t
    def hover_id(self, eid):
        e, t, _ = self.s.tool("hover", {"element_id": eid}); return not e, t
    def wait(self, sec):
        e, t, _ = self.s.tool("wait", {"seconds": sec}); return not e, t
    def quit(self, bundle):
        try: return self.press("cmd+q")
        except Exception: return False, ""
    def display_has(self, st, needle):
        return any(x["role"] == "AXStaticText" and needle in x["value"] for x in st["elements"])
    # --- opt-mode server-side match targeting (1 call per find+act) ---
    def click_match(self, bundle, label, role=None, return_state=False, state_query=None):
        m = {"query": label}
        if role: m["role"] = role
        a = {"app": bundle, "match": m}
        if return_state:
            a["return_state"] = True
            if state_query: a["state_query"] = state_query
        e, t, _ = self.s.tool("click", a)
        try: parsed = json.loads(t)
        except Exception: parsed = {"raw": t}
        return not e, parsed
    def set_match(self, bundle, label, value, role=None, submit=False):
        m = {"query": label}
        if role: m["role"] = role
        return self._set_match(bundle, m, value, submit)
    def set_match_role(self, bundle, role, value, submit=False):
        return self._set_match(bundle, {"role": role}, value, submit)
    def _set_match(self, bundle, m, value, submit=False):
        a = {"app": bundle, "match": m, "value": value}
        if submit: a["submit"] = True
        e, t, _ = self.s.tool("set_value", a)
        return not e, t
    def display_has_in_state(self, state_obj, needle):
        if not isinstance(state_obj, dict): return False
        for x in state_obj.get("elements", []):
            if x.get("role") == "AXStaticText" and needle in (x.get("value") or ""): return True
        return False

def find_label(elems, label, role_sub=None):
    for x in elems:
        if x["label"] == label and (role_sub is None or role_sub.lower() in x["role"].lower()): return x
    for x in elems:
        if label.lower() in x["label"].lower() and (role_sub is None or role_sub.lower() in x["role"].lower()): return x
    return None

def find_role(elems, *subs):
    for x in elems:
        if any(s.lower() in x["role"].lower() for s in subs): return x
    return None

# ---------- tasks: each returns (passed, detail) using adapter A ----------

def task_calc(A):
    ok, _ = A.launch("com.apple.calculator"); assert ok, "launch failed"
    if getattr(A, "opt", False):
        for lbl in ["7", "Add", "8"]:
            ok, r = A.click_match("com.apple.calculator", lbl, role="Button")
            assert ok, f"match click {lbl}: {str(r)[:180]}"
        ok, r = A.click_match("com.apple.calculator", "Equals", role="Button", return_state=True, state_query="15")
        assert ok, f"match click Equals: {str(r)[:180]}"
        hit = A.display_has_in_state(r.get("state"), "15")
        return hit, "display shows 15 (via return_state)" if hit else "no 15 in returned state" 
    for lbl in ["7", "Add", "8", "Equals"]:
        st = A.state("com.apple.calculator", query=lbl)
        el = find_label(st["elements"], lbl, "Button") or find_label(st["elements"], lbl)
        assert el, f"button {lbl} not found"
        ok, t = A.click_id(el["id"]); assert ok, f"click {lbl}: {t[:150]}"
    A.wait(0.5)
    st = A.state("com.apple.calculator", query="15")
    return A.display_has(st, "15"), "display shows 15" if A.display_has(st, "15") else f"display missing 15; elems={[ (x['role'],x.get('value','')) for x in st['elements'] if 'StaticText' in x['role']]}"

def task_textedit(A):
    ok, _ = A.launch("com.apple.TextEdit"); assert ok, "launch failed"
    A.wait(0.8)
    A.press("cmd+n")  # deterministic: new document even if TextEdit opened its Open panel
    A.wait(0.5)
    st = A.state("com.apple.TextEdit")
    el = find_role(st["elements"], "TextArea") or find_role(st["elements"], "TextField") or find_label(st["elements"], "")
    assert el, f"no text area; elems={[(x['id'],x['role'],x['label'][:20]) for x in st['elements'][:15]]}"
    ok, t = A.set_value_id(el["id"], "coreuse-bench-42"); assert ok, f"set_value: {t[:150]}"
    A.wait(0.3)
    st2 = A.state("com.apple.TextEdit", query="coreuse-bench-42")
    hit = any("coreuse-bench-42" in (x["value"] + x["label"]) for x in st2["elements"]) or "coreuse-bench-42" in st2["raw"]
    return hit, "marker read back" if hit else "marker not found after set"

def task_finder(A):
    ok, _ = A.activate("com.apple.finder"); assert ok, "activate failed"
    st = A.state("com.apple.finder")
    assert st["ok"] and st["windows"] >= 1, f"windows={st['windows']}"
    el = find_role(st["elements"], "Button")
    if el: A.hover_id(el["id"])
    return True, f"windows={st['windows']} hover={'yes' if el else 'no-button'}"

def task_safari(A):
    ok, _ = A.launch("com.apple.Safari"); assert ok, "launch failed"
    A.wait(1.2)
    if getattr(A, "opt", False):
        ok, t = A.set_match_role("com.apple.Safari", "TextField", "https://example.com", submit=True)
        if not ok:
            ok, t = A.set_match("com.apple.Safari", "smart search", "https://example.com", submit=True)
        if ok:
            A.wait(2.0)
            st2 = A.state("com.apple.Safari", query="Example")
            hit = "Example" in st2["raw"]
            return hit, "example.com loaded (match+submit)" if hit else "Example not found after match+submit" 
    st = A.state("com.apple.Safari", query="Address")
    el = find_label(st["elements"], "Address") or find_role(st["elements"], "TextField", "SearchField")
    if el:
        ok, t = A.set_value_id(el["id"], "https://example.com"); assert ok, f"set url: {t[:150]}"
        A.press("Return")
    else:
        A.press("cmd+l"); A.type_text("https://example.com"); A.press("Return")
    A.wait(2.0)
    st2 = A.state("com.apple.Safari", query="Example")
    hit = "Example" in st2["raw"]
    return hit, "example.com loaded" if hit else "Example title/text not found"

def task_terminal(A):
    ok, _ = A.launch("com.apple.Terminal"); assert ok, "launch failed"
    A.activate("com.apple.Terminal")
    A.wait(0.8)
    A.state("com.apple.Terminal")
    A.press("ctrl+c")
    ok, t = A.type_text("echo coreuse-bench-marker"); assert ok, f"type: {t[:120]}"
    A.press("Return")
    A.wait(0.8)
    st = A.state("com.apple.Terminal")
    return st["ok"] and st["windows"] >= 1, f"windows={st['windows']} (output not AX-verifiable; protocol-level pass)"

def task_calendar(A):
    ok, _ = A.launch("com.apple.iCal"); assert ok, "launch failed"
    A.wait(1.0)
    st = A.state("com.apple.iCal", query="Today")
    el = find_label(st["elements"], "Today", "Button") or find_label(st["elements"], "Today")
    assert el, f"Today button not found; elems={[(x['role'],x['label'][:25]) for x in st['elements'][:15]]}"
    ok, t = A.click_id(el["id"]); assert ok, f"click Today: {t[:150]}"
    return True, "Today clicked"

def task_clock(A):
    ok, _ = A.launch("com.apple.clock"); assert ok, "launch failed"
    A.wait(1.0)
    st = A.state("com.apple.clock", query="World")
    el = find_label(st["elements"], "World Clock") or find_role(st["elements"], "Button")
    assert el, f"World Clock control not found; elems={[(x['role'],x['label'][:25]) for x in st['elements'][:15]]}"
    ok, t = A.click_id(el["id"]); assert ok, f"click: {t[:150]}"
    return True, "World Clock activated"

def task_dictionary(A):
    ok, _ = A.launch("com.apple.Dictionary"); assert ok, "launch failed"
    A.wait(1.0)
    if getattr(A, "opt", False):
        ok, t = A.set_match("com.apple.Dictionary", "Search", "apple", role="SearchField", submit=True)
        if not ok:
            ok, t = A.set_match("com.apple.Dictionary", "Search", "apple", submit=True)
        if ok:
            A.wait(0.8)
            st2 = A.state("com.apple.Dictionary", query="apple")
            hit = "apple" in st2["raw"].lower()
            return hit, "apple entry visible (match+submit)" if hit else "no apple content" 
    st = A.state("com.apple.Dictionary")
    el = find_role(st["elements"], "TextField", "SearchField") or find_label(st["elements"], "Search")
    assert el, f"search field not found; elems={[(x['role'],x['label'][:25]) for x in st['elements'][:15]]}"
    ok, t = A.set_value_id(el["id"], "apple"); assert ok, f"set apple: {t[:150]}"
    A.press("Return")
    A.wait(0.8)
    st2 = A.state("com.apple.Dictionary", query="apple")
    return "apple" in st2["raw"].lower(), "apple entry visible" if "apple" in st2["raw"].lower() else "no apple content"

def task_settings(A):
    ok, _ = A.launch("com.apple.systempreferences"); assert ok, "launch failed"
    A.wait(1.0)
    st = A.state("com.apple.systempreferences")
    return st["ok"] and st["windows"] >= 1, f"windows={st['windows']} (read-only task)"

def task_reminders(A):
    ok, _ = A.launch("com.apple.reminders"); assert ok, "launch failed"
    A.wait(1.0)
    st = A.state("com.apple.reminders", query="Today")
    assert st["ok"], "state failed"
    el = find_label(st["elements"], "Today")
    detail = "state ok"
    if el:
        ok, t = A.click_id(el["id"]); assert ok, f"click Today: {t[:120]}"; detail = "Today clicked"
    return st["windows"] >= 1 or st["ok"], detail + f" windows={st['windows']}"

TASKS = {
    "calc": (task_calc, "com.apple.calculator"),
    "textedit": (task_textedit, "com.apple.TextEdit"),
    "finder": (task_finder, "com.apple.finder"),
    "safari": (task_safari, "com.apple.Safari"),
    "terminal": (task_terminal, "com.apple.Terminal"),
    "calendar": (task_calendar, "com.apple.iCal"),
    "clock": (task_clock, "com.apple.clock"),
    "dictionary": (task_dictionary, "com.apple.Dictionary"),
    "settings": (task_settings, "com.apple.systempreferences"),
    "reminders": (task_reminders, "com.apple.reminders"),
}

def cleanup_textedit_dialog(A):
    # After cmd+q a Save dialog may appear; dismiss via Don't Save if present.
    try:
        A.wait(0.6)
        st = A.state("com.apple.TextEdit", query="Save")
        el = find_label(st["elements"], "Don't Save") or find_label(st["elements"], "Delete")
        if el: A.click_id(el["id"])
    except Exception:
        pass

def run(server_name, binary, mode, only):
    quit_apps()
    srv = Server(server_name, binary)
    if server_name == "munim": A = Munim(srv)
    else: A = Coreuse(srv, opt=(mode == "opt"))
    results = {}
    for name, (fn, bundle) in TASKS.items():
        if only and name not in only: continue
        c0, t0 = srv.calls, time.monotonic()
        lat0 = {k: len(v) for k, v in srv.lat.items()}
        passed, detail = False, ""
        try:
            passed, detail = fn(A)
        except Exception as e:
            detail = f"FAIL {type(e).__name__}: {e}"
            if isinstance(e, TimeoutError):
                srv.restart()
                if server_name == "munim": A = Munim(srv)
                else: A = Coreuse(srv, opt=(mode == "opt"))
        wall = (time.monotonic() - t0) * 1000
        # cleanup
        try:
            if bundle not in ("com.apple.finder", "com.apple.systempreferences"):
                A.quit(bundle)
                if name == "textedit": cleanup_textedit_dialog(A)
                A.wait(0.4)
        except Exception:
            pass
        calls = srv.calls - c0
        results[name] = {"passed": bool(passed), "detail": str(detail)[:220], "wall_ms": round(wall),
                         "calls": calls}
        print(f"[{server_name}] {name:11s} {'PASS' if passed else 'FAIL'} wall={wall:7.0f}ms calls={calls}  {str(detail)[:110]}", flush=True)
    srv.stop()
    total_wall = sum(r["wall_ms"] for r in results.values())
    total_calls = sum(r["calls"] for r in results.values())
    npass = sum(r["passed"] for r in results.values())
    all_lat = [x for v in srv.lat.values() for x in v]
    state_lat = srv.lat.get("get_app_state", [])
    action_lat = [x for k, v in srv.lat.items() if k not in ("get_app_state", "screenshot", "zoom") for x in v]
    score = {
        "server": server_name, "mode": mode, "passed": f"{npass}/{len(results)}",
        "total_wall_ms": total_wall, "total_calls": total_calls,
        "median_state_ms": round(statistics.median(state_lat)) if state_lat else None,
        "median_action_ms": round(statistics.median(action_lat)) if action_lat else None,
        "median_call_ms": round(statistics.median(all_lat)) if all_lat else None,
        "per_tool_median_ms": {k: round(statistics.median(v)) for k, v in srv.lat.items()},
        "per_tool_calls": {k: len(v) for k, v in srv.lat.items()},
        "apps": results,
    }
    print(f"== {server_name} ({mode}): PASS {score['passed']}  wall={total_wall}ms  calls={total_calls}  "
          f"median_state={score['median_state_ms']}ms median_action={score['median_action_ms']}ms", flush=True)
    return score

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True, choices=["munim", "coreuse", "both"])
    ap.add_argument("--mode", default="baseline", choices=["baseline", "opt"])
    ap.add_argument("--apps", default="")
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    only = set(args.apps.split(",")) if args.apps else None
    servers = []
    if args.server in ("munim", "both"):
        servers.append(run("munim", os.path.expanduser("~/.local/bin/munim-computer-use"), "baseline", only))
    if args.server in ("coreuse", "both"):
        servers.append(run("coreuse", os.path.expanduser("~/.local/bin/coreuse"), args.mode, only))
    out = f"bench/results-{args.server}-{args.mode}{args.label}.json"
    json.dump(servers, open(out, "w"), indent=1)
    print("wrote", out)
