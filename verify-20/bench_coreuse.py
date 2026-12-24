#!/usr/bin/env python3
"""Independent verification bench: COREUSE only, 20 macOS apps.
Spawns ONE coreuse server via subprocess stdio (JSON-RPC newline-delimited),
records monotonic wall time per tools/call, counts every tools/call.
Writes coreuse-results.json + coreuse-log.txt incrementally next to this file.
Test-only driver: does not edit/rebuild/reinstall/tune the server or its config.

Adaptations vs munim/aside surface (from coreuse tools/list + probes, logged):
- get_app_state returns JSON {elements:[{id,role,title,description,value}],
  windows:[...], snapshot_id,...}; roles are AX-prefixed (AXButton etc);
  label = title or description or value.
- Default snapshot is interactive-only (excludes AXStaticText display/text),
  so verification snapshots pass full=true and force_fresh=true.
- click server-side match needs app/pid (click schema omits app but server
  accepts it): click {app:bundle, match:{query, role, index?}}.
- press_key uses chord strings: "cmd+q" (confirm:true), "cmd+n", "ctrl+c",
  "return", "delete", "forwarddelete", "escape"; app-targeted via app field.
- windows count = len(state.windows).
- quit = activate_app + press_key cmd+q confirm:true.
"""
import json, os, random, re, statistics, string, subprocess, sys, threading, time, queue
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.expanduser("~/.local/bin/coreuse")
RESULTS = os.path.join(HERE, "coreuse-results.json")
LOGF = os.path.join(HERE, "coreuse-log.txt")
CALL_TIMEOUT = 45

_logf = open(LOGF, "a", buffering=1)
def log(msg):
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {msg}"
    print(line, flush=True)
    _logf.write(line + "\n")

def strip_marks(s):
    return re.sub(r"[\u200e\u200f\u2068\u2069\u202a-\u202e\ufeff]", "", s or "")

class ServerTimeout(Exception):
    pass

class Server:
    def __init__(self):
        self.calls_log = []
        self._next_id = 100
        self.start()
    def start(self):
        self.p = subprocess.Popen([SERVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self._pending = {}
        self._lock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()
        self._raw({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                              "clientInfo": {"name": "verify20-coreuse", "version": "1"}}}, timeout=30)
        try:
            self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) + "\n")
            self.p.stdin.flush()
        except Exception:
            pass
    def _reader(self):
        for line in self.p.stdout:
            try:
                obj = json.loads(line)
            except Exception:
                continue
            with self._lock:
                q = self._pending.get(obj.get("id"))
            if q is not None:
                q.put(obj)
    def restart(self):
        try: self.p.kill()
        except Exception: pass
        time.sleep(0.5)
        self.start()
    def _raw(self, obj, timeout=45):
        q = queue.Queue()
        with self._lock:
            self._pending[obj["id"]] = q
        try:
            self.p.stdin.write(json.dumps(obj) + "\n"); self.p.stdin.flush()
        except Exception as e:
            raise ServerTimeout(f"write failed: {e}")
        try:
            return q.get(timeout=timeout)
        except queue.Empty:
            raise ServerTimeout(f"no response id={obj.get('id')} method={obj.get('method')} within {timeout}s")
        finally:
            with self._lock:
                self._pending.pop(obj["id"], None)
    def tool(self, name, args=None, timeout=CALL_TIMEOUT):
        self._next_id += 1
        rid = self._next_id
        t0 = time.monotonic()
        try:
            r = self._raw({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                           "params": {"name": name, "arguments": args or {}}}, timeout)
        except ServerTimeout as e:
            self.calls_log.append({"tool": name, "ms": round((time.monotonic()-t0)*1000), "ok": False, "error": str(e)[:200]})
            raise
        dt = (time.monotonic() - t0) * 1000
        res = r.get("result", {}) or {}
        texts = [c.get("text", "") for c in res.get("content", []) if isinstance(c, dict) and c.get("type") == "text"]
        text = texts[0] if texts else ""
        is_err = bool(res.get("isError", False))
        if "error" in r and not texts:
            is_err = True
            text = str(r.get("error"))[:300]
        rec = {"tool": name, "ms": round(dt), "ok": not is_err}
        if is_err:
            rec["error"] = text[:200].replace("\n", " ")
        self.calls_log.append(rec)
        return is_err, text, dt
    def stop(self):
        try:
            self.p.stdin.close(); self.p.wait(timeout=5)
        except Exception:
            try: self.p.kill()
            except Exception: pass

# ---------------- coreuse adapter ----------------
class Core:
    def __init__(self, srv): self.s = srv
    def launch(self, bundle):
        e, t, _ = self.s.tool("launch_app", {"bundle_id": bundle})
        return not e, t
    def activate(self, bundle):
        e, t, _ = self.s.tool("activate_app", {"app": bundle}); return not e, t
    def state(self, bundle, query=None, full=False, force_fresh=False):
        args = {"app": bundle}
        if query: args["query"] = query
        if full: args["full"] = True
        if force_fresh: args["force_fresh"] = True
        e, t, _ = self.s.tool("get_app_state", args)
        elems, wins, data = [], 0, None
        raw_clean = strip_marks(t)
        try:
            data = json.loads(t)
            wins = len(data.get("windows", []) or [])
            for el in data.get("elements", []) or []:
                label = el.get("title") or el.get("description") or el.get("value") or ""
                elems.append({"id": el.get("id", ""), "role": el.get("role", ""),
                              "label": str(label), "title": str(el.get("title") or ""),
                              "description": str(el.get("description") or ""),
                              "value": str(el.get("value") or ""),
                              "focused": bool(el.get("focused"))})
        except Exception:
            pass
        return {"ok": not e, "err": e, "raw": t, "raw_clean": raw_clean,
                "elements": elems, "windows": wins, "data": data}
    def click_el(self, eid, confirm=False):
        a = {"element_id": eid}
        if confirm: a["confirm"] = True
        e, t, _ = self.s.tool("click", a); return not e, t
    def click_match(self, bundle, query, role=None, index=None, confirm=False):
        m = {"query": query}
        if role: m["role"] = role
        if index is not None: m["index"] = index
        a = {"app": bundle, "match": m}
        if confirm: a["confirm"] = True
        e, t, _ = self.s.tool("click", a); return not e, t
    def hover_el(self, eid):
        e, t, _ = self.s.tool("hover", {"element_id": eid}); return not e, t
    def set_value(self, eid, value, submit=False):
        a = {"element_id": eid, "value": value}
        if submit: a["submit"] = True
        e, t, _ = self.s.tool("set_value", a); return not e, t
    def type_text(self, text, eid=None, app=None, submit=False):
        a = {"text": text}
        if eid: a["element_id"] = eid
        if app: a["app"] = app
        if submit: a["submit"] = True
        e, t, _ = self.s.tool("type_text", a); return not e, t
    def press(self, key, app=None, confirm=False):
        a = {"key": key}
        if app: a["app"] = app
        if confirm: a["confirm"] = True
        e, t, _ = self.s.tool("press_key", a); return not e, t
    def wait(self, sec):
        e, t, _ = self.s.tool("wait", {"seconds": sec}); return not e, t

def norm_role(r):
    r = (r or "")
    return r[2:] if r.startswith("AX") else r

def find_exact(elems, label, role_sub=None):
    for x in elems:
        if x["label"] == label and (role_sub is None or role_sub.lower() in norm_role(x["role"]).lower()):
            return x
    return None

def find_contains(elems, needle, role_sub=None):
    n = needle.lower()
    for x in elems:
        if n in x["label"].lower() and (role_sub is None or role_sub.lower() in norm_role(x["role"]).lower()):
            return x
    return None

def find_role(elems, *subs):
    for x in elems:
        if any(s.lower() in norm_role(x["role"]).lower() for s in subs):
            return x
    return None

def dump(elems, n=12):
    return "; ".join(f'{x["id"]} {x["role"]} {x["label"][:28]!r}' for x in elems[:n])

def pkill(name):
    try: subprocess.run(["pkill", "-x", name], capture_output=True)
    except Exception: pass

def quit_via(A, bundle, discard=None):
    try: A.activate(bundle)
    except Exception: pass
    try: A.press("cmd+q", app=bundle, confirm=True)
    except Exception: pass
    try: A.wait(0.4)
    except Exception: pass
    if discard:
        try: discard(A)
        except Exception: pass

def marker4():
    return "verify-20-" + "".join(random.choices(string.ascii_lowercase + string.digits, k=4))

# ---------------- tasks ----------------

def task_calculator(A, ctx):
    bid = "com.apple.calculator"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.5)
    # server-side match clicks (coreuse feature; probed working)
    okc, tc = A.click_match(bid, "All Clear", role="Button"); assert okc, f"click All Clear(match): {tc[:150]}"
    for lbl in ["7", "Add", "8", "Equals"]:
        okc, tc = A.click_match(bid, lbl, role="Button")
        assert okc, f"click {lbl} (match): {tc[:150]}"
    A.wait(0.4)
    st = A.state(bid, full=True, force_fresh=True)
    assert st["ok"], f"state failed: {st['raw'][:150]}"
    disp = [strip_marks(x["value"]).strip() for x in st["elements"] if norm_role(x["role"]) == "StaticText"]
    hit = any(d == "15" for d in disp)
    if not hit:
        ctx["retries"] += 1
        A.wait(0.5)
        st = A.state(bid, full=True, force_fresh=True)
        disp = [strip_marks(x["value"]).strip() for x in st["elements"] if norm_role(x["role"]) == "StaticText"]
        hit = any(d == "15" for d in disp)
    quit_via(A, bid)
    ev = f"display StaticText values={disp} windows={st['windows']}"
    return hit, ("display shows 15" if hit else "display missing 15") + " | " + ev

def task_textedit(A, ctx):
    bid = "com.apple.TextEdit"
    marker = marker4()
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.6)
    st = A.state(bid)
    tries = 0
    while st["windows"] == 0 and tries < 3:
        ctx["retries"] += 1; tries += 1
        A.wait(1.0); st = A.state(bid)
    okp, tp = A.press("cmd+n", app=bid); assert okp, f"cmd+n failed: {tp[:120]}"
    A.wait(0.5)
    st = A.state(bid, full=True)
    el = find_role(st["elements"], "TextArea") or find_role(st["elements"], "TextField")
    if not el:
        el2 = find_contains(st["elements"], "New Document")
        if el2:
            A.click_el(el2["id"]); A.wait(0.5); st = A.state(bid, full=True)
            el = find_role(st["elements"], "TextArea") or find_role(st["elements"], "TextField")
    assert el, f"no text area; windows={st['windows']} elems={dump(st['elements'])}"
    okset, tset = A.set_value(el["id"], marker)
    if not okset:
        okt, tt = A.type_text(marker, eid=el["id"])
        assert okt, f"set_value and type_text both failed: {tset[:100]} / {tt[:100]}"
    A.wait(0.4)
    st2 = A.state(bid, full=True, force_fresh=True)
    hit = marker in st2["raw_clean"]
    if not hit:
        ctx["retries"] += 1
        A.wait(0.5)
        st2 = A.state(bid, full=True, force_fresh=True)
        hit = marker in st2["raw_clean"]
    def discard(A2):
        st3 = A2.state(bid, query="Save", full=True)
        el3 = find_exact(st3["elements"], "Don't Save") or find_contains(st3["elements"], "Don't Save") or find_exact(st3["elements"], "Delete")
        if el3:
            A2.click_el(el3["id"], confirm=True)
        A2.wait(0.4)
    quit_via(A, bid, discard=discard)
    return hit, (f"marker {marker!r} read back from fresh full snapshot" if hit else f"marker {marker!r} NOT read back") + f" | windows={st2['windows']}"

def task_finder(A, ctx):
    bid = "com.apple.finder"
    ok, t = A.activate(bid); assert ok, f"activate failed: {t[:150]}"
    st = A.state(bid)
    assert st["ok"] and st["windows"] >= 1, f"windows={st['windows']} ok={st['ok']} raw={st['raw'][:120]}"
    # toolbar button: first button inside an AXToolbar if identifiable, else first labelled button
    el = None
    for x in st["elements"]:
        if norm_role(x["role"]) == "Button" and x["label"].strip():
            el = x; break
    if el is None:
        el = find_role(st["elements"], "Button")
    hov = "no-button"
    if el:
        okh, th = A.hover_el(el["id"]); hov = f"{el['id']} {el['role']} {el['label'][:24]!r} ok={okh}"
    A.wait(0.3)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1
    if not passed:
        ctx["retries"] += 1
        st2 = A.state(bid); passed = st2["ok"] and st2["windows"] >= 1
    return passed, f"windows={st['windows']}->{st2['windows']} hover_target={hov} (Finder left running; coreuse hover exists)"

def task_safari(A, ctx):
    bid = "com.apple.Safari"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid, query="Address", full=True)
    el = find_contains(st["elements"], "Address") or find_role(st["elements"], "TextField", "SearchField", "ComboBox")
    method = "?"
    if el:
        oks, ts = A.set_value(el["id"], "https://example.com")
        assert oks, f"set url: {ts[:150]}"
        A.press("return", app=bid); method = f"set_value {el['id']} + Return"
    else:
        A.press("cmd+l", app=bid); A.type_text("https://example.com", app=bid); A.press("return", app=bid); method = "cmd+l+type+Return"
    A.wait(2.0)
    st2 = A.state(bid, full=True, force_fresh=True)
    hit = "Example" in st2["raw_clean"]
    if not hit:
        ctx["retries"] += 1
        A.wait(1.0)
        st2 = A.state(bid, full=True, force_fresh=True)
        hit = "Example" in st2["raw_clean"]
    quit_via(A, bid)
    return hit, (f"page contains 'Example' after navigating to https://example.com ({method})" if hit else "Example title/text not found") + f" | win={st2['windows']}"

def task_terminal(A, ctx):
    bid = "com.apple.Terminal"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.6)
    st = A.state(bid, full=True)
    A.activate(bid)
    okc, tc = A.press("ctrl+c", app=bid)
    A.wait(0.3)
    ta = find_role(st["elements"], "TextArea")
    okt, tt = A.type_text("echo verify-20-marker", eid=ta["id"] if ta else None, app=None if ta else bid)
    if not okt:
        ctx["retries"] += 1
        okt, tt = A.type_text("echo verify-20-marker", app=bid)
    A.press("return", app=bid)
    A.wait(0.8)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1 and okc and okt
    quit_via(A, bid)
    ev = f"ctrl+c ok={okc} ({tc[:80]}) type ok={okt} ({tt[:80]}) windows={st2['windows']} shell_seen={'verify-20-marker' in st2['raw_clean']}"
    return passed, ("protocol-level pass: AX cannot read terminal output; press/type/return all ok + snapshot windows>=1" if passed else "protocol step failed (see detail)") + " | " + ev

def task_calendar(A, ctx):
    bid = "com.apple.iCal"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid, query="Today", full=True)
    el = find_exact(st["elements"], "Today", "Button") or find_contains(st["elements"], "Today", "Button")
    if el:
        okc, tc = A.click_el(el["id"]); detail = f"Today {el['id']} clicked ok={okc}"
        assert okc, f"click Today: {tc[:150]}"
    else:
        okc, tc = A.click_match(bid, "Today", role="Button")
        detail = f"Today via match-click ok={okc}"
        assert okc, f"Today button not found in snapshot and match-click failed: {tc[:150]}; elems={dump(st['elements'])}"
    A.wait(0.4)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"{detail}; post-click snapshot ok={passed} windows={st2['windows']}"

def task_clock(A, ctx):
    bid = "com.apple.clock"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid, query="World", full=True)
    el = (find_exact(st["elements"], "World Clock")
          or find_contains(st["elements"], "World Clock", "RadioButton")
          or find_contains(st["elements"], "World Clock", "Button")
          or find_contains(st["elements"], "World", "RadioButton")
          or find_role(st["elements"], "RadioButton", "Button"))
    assert el, f"World Clock control not found; elems={dump(st['elements'])}"
    okc, tc = A.click_el(el["id"]); assert okc, f"click World Clock: {tc[:150]}"
    A.wait(0.4)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"clicked {el['id']} {el['role']} {el['label'][:40]!r}; post-click snapshot ok={passed}"

def task_dictionary(A, ctx):
    bid = "com.apple.Dictionary"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid, full=True)
    el = find_role(st["elements"], "SearchField", "TextField") or find_contains(st["elements"], "Search")
    assert el, f"search field not found; elems={dump(st['elements'])}"
    oks, ts = A.set_value(el["id"], "apple"); assert oks, f"set apple: {ts[:150]}"
    A.press("return", app=bid)
    A.wait(0.8)
    st2 = A.state(bid, full=True, force_fresh=True)
    def apple_hit(sx):
        # hit only if a non-search-field element shows apple content
        return any("apple" in (x["label"] + " " + x["value"]).lower() and norm_role(x["role"]) not in ("TextField", "SearchField")
                   for x in sx["elements"])
    hit = apple_hit(st2)
    if not hit:
        ctx["retries"] += 1; A.wait(0.6); st2 = A.state(bid, full=True, force_fresh=True); hit = apple_hit(st2)
    quit_via(A, bid)
    lines = [f'{x["role"]} label={x["label"][:40]!r} value={x["value"][:60]!r}' for x in st2["elements"] if "apple" in (x["label"]+x["value"]).lower()][:3]
    return hit, (f"apple content in non-search-field elements; e.g. {lines}" if hit else "no apple content outside search field in snapshot") + f" | win={st2['windows']}"

def task_settings(A, ctx):
    bid = "com.apple.systempreferences"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid)
    A.wait(0.4)
    stq = A.state(bid, query="Wi-Fi", full=True)
    st2 = A.state(bid)
    passed = st["ok"] and st["windows"] >= 1 and st2["ok"]
    wi = stq["elements"][:4]
    # read-only: no clicks/settings changes; leave running
    return passed, (f"read-only: windows={st['windows']} snapshot ok; query Wi-Fi elems={dump(wi,4)}; left running"
                    if passed else f"snapshot failed windows={st['windows']} ok={st['ok']} raw={st['raw'][:120]}")

def task_reminders(A, ctx):
    bid = "com.apple.reminders"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid, full=True)
    cont = find_exact(st["elements"], "Continue", "Button")
    if cont:
        okc0, tc0 = A.click_el(cont["id"]); assert okc0, f"click Continue (welcome): {tc0[:120]}"
        A.wait(0.8); st = A.state(bid, full=True)
    st = A.state(bid, query="Today", full=True)
    assert st["ok"], "state failed"
    el = find_contains(st["elements"], "Today", "Button") or find_contains(st["elements"], "Today")
    detail = "Today control absent (recorded); snapshot-ok verify"
    clicked = False
    if el and norm_role(el["role"]) in ("Button", "Row", "RadioButton", "Tab"):
        okc, tc = A.click_el(el["id"]); assert okc, f"click Today: {tc[:150]}"
        clicked = True; detail = f"Today {el['id']} {el['role']} clicked"
    elif el:
        detail = f"Today present as {el['role']} {el['label'][:30]!r} (non-clickable role); not clicked"
    A.wait(0.4)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_notes(A, ctx):
    bid = "com.apple.Notes"
    title = "verify-20-note"
    marker = marker4() + "-marker"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid, full=True)
    pre_title = title.lower() in st["raw_clean"].lower()
    # Welcome sheet handling (aside-method): escape, then Continue if present
    roles_raw = st["raw"]
    if ("AXSheet" in roles_raw) or ("Welcome to Notes" in st["raw_clean"]):
        A.press("escape", app=bid)
        A.wait(0.4)
        st = A.state(bid, full=True)
        el = find_exact(st["elements"], "Continue", "Button") or find_contains(st["elements"], "Continue") or find_exact(st["elements"], "Get Started")
        if el:
            okc, tc = A.click_el(el["id"]); assert okc, f"click Continue: {tc[:150]}"
            A.wait(0.8); st = A.state(bid, full=True)
        else:
            ctx["retries"] += 1
            A.press("escape", app=bid); A.wait(0.4); st = A.state(bid, full=True)
            el = find_contains(st["elements"], "Continue")
            if el:
                A.click_el(el["id"]); A.wait(0.8); st = A.state(bid, full=True)
    has_sheet = any(norm_role(x["role"]) == "Sheet" for x in st["elements"])
    assert not has_sheet, f"welcome sheet still blocking; elems={dump(st['elements'])}"
    okp, tp = A.press("cmd+n", app=bid); assert okp, f"cmd+n: {tp[:120]}"
    A.wait(0.8)
    stn = A.state(bid, full=True)
    tas = [x for x in stn["elements"] if norm_role(x["role"]) == "TextArea"]
    ed = tas[-1] if tas else None
    okt, tt = A.type_text(title, eid=ed["id"] if ed else None, app=None if ed else bid)
    assert okt, f"type title: {tt[:150]}"
    A.wait(0.3)
    A.press("return", app=bid)
    okt2, tt2 = A.type_text(marker, app=bid)
    assert okt2, f"type marker: {tt2[:150]}"
    A.wait(0.6)
    st2 = A.state(bid, full=True, force_fresh=True)
    low = st2["raw_clean"].lower()
    hit = title.lower() in low and marker.lower() in low
    if not hit:
        ctx["retries"] += 1; A.wait(0.5); st2 = A.state(bid, full=True, force_fresh=True)
        low = st2["raw_clean"].lower(); hit = title.lower() in low and marker.lower() in low
    created = hit
    deleted = False; deldetail = "not attempted"
    if created:
        A.activate(bid); A.wait(0.4)
        stb = A.state(bid, query=title, full=True)
        # prefer row containing our unique marker (disambiguates subagent-A leftover with same title)
        row = None
        for x in stb["elements"]:
            if norm_role(x["role"]) == "Row" and marker.lower() in (x["label"] + x["value"]).lower():
                row = x; break
        if row is None:
            for x in stb["elements"]:
                if norm_role(x["role"]) == "Row" and title.lower() in x["label"].lower():
                    row = x; break
        if row is None:
            row = find_contains(stb["elements"], title, "Row") or find_contains(stb["elements"], title)
        clickok = None
        if row:
            clickok, tc = A.click_el(row["id"]); A.wait(0.5)
        okd, td = A.press("forwarddelete", app=bid); A.wait(0.8)
        st3 = A.state(bid, full=True, force_fresh=True)
        marker_gone = marker.lower() not in st3["raw_clean"].lower()
        title_gone = title.lower() not in st3["raw_clean"].lower()
        deleted = marker_gone and title_gone
        deldetail = f"row={row['id'] if row else None} clickok={clickok} forwarddelete ok={okd} marker_gone={marker_gone} title_gone={title_gone}"
        if not deleted:
            ctx["retries"] += 1
            # one retry of delete step: re-select row by marker/title then Delete key
            stb2 = A.state(bid, query=title, full=True)
            row2 = None
            for x in stb2["elements"]:
                if norm_role(x["role"]) == "Row" and (marker.lower() in (x["label"]+x["value"]).lower() or title.lower() in x["label"].lower()):
                    row2 = x; break
            if row2:
                A.click_el(row2["id"]); A.wait(0.4)
            okd2, td2 = A.press("delete", app=bid); A.wait(0.8)
            st3 = A.state(bid, full=True, force_fresh=True)
            marker_gone = marker.lower() not in st3["raw_clean"].lower()
            title_gone = title.lower() not in st3["raw_clean"].lower()
            deleted = marker_gone and title_gone
            deldetail += f"; retry row={row2['id'] if row2 else None} delete ok={okd2} marker_gone={marker_gone} title_gone={title_gone}"
    quit_via(A, bid)
    passed = created and deleted
    ev = f"title={title!r} marker={marker!r} preexisting_title_from_prior_bench={pre_title} created+verified={created} deleted={deleted} ({deldetail})"
    return passed, (("create+verify+delete ok " if passed else "create/verify/delete incomplete ") + ev)

def task_stickies(A, ctx):
    bid = "com.apple.Stickies"
    marker = marker4()
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.6)
    st0 = A.state(bid, full=True)
    wins0 = st0["windows"]
    okp, tp = A.press("cmd+n", app=bid)
    A.wait(0.6)
    st = A.state(bid, full=True)
    ta = find_role(st["elements"], "TextArea")
    okt, tt = A.type_text(marker, eid=ta["id"] if ta else None, app=None if ta else bid)
    assert okt, f"type marker: {tt[:150]}"
    A.wait(0.5)
    st2 = A.state(bid, full=True, force_fresh=True)
    hit = marker in st2["raw_clean"]
    if not hit:
        ctx["retries"] += 1; A.wait(0.5); st2 = A.state(bid, full=True, force_fresh=True); hit = marker in st2["raw_clean"]
    # empty the new sticky: select-all + delete focused, else set_value ""
    def ta_with_marker(sx):
        for x in sx["elements"]:
            if norm_role(x["role"]) == "TextArea" and marker[:14] in (x["value"] + x["label"]):
                return x
        return None
    ta2 = ta_with_marker(st2)
    if ta2:
        A.click_el(ta2["id"])
    A.press("cmd+a", app=bid)
    A.press("delete", app=bid)
    A.wait(0.4)
    st3 = A.state(bid, full=True, force_fresh=True)
    ta_left = ta_with_marker(st3)
    gone = ta_left is None
    emptymethod = "cmd+a+delete"
    if not gone:
        ctx["retries"] += 1
        target = ta_left or ta2
        if target:
            oks, ts = A.set_value(target["id"], "")
            A.wait(0.4); st3 = A.state(bid, full=True, force_fresh=True)
            gone = ta_with_marker(st3) is None
            emptymethod = f"cmd+a+delete left text; set_value '' on {target['id']} ok={oks}"
    # close the sticky window
    wins_pre = st3["windows"]
    A.activate(bid); A.wait(0.4)
    st3b = A.state(bid)
    wins_pre = st3b["windows"]
    A.press("cmd+w", app=bid)
    A.wait(0.5)
    st4 = A.state(bid)
    closed = st4["windows"] < wins_pre
    closemethod = "activate+cmd+w"
    if not closed:
        ctx["retries"] += 1
        st4f = A.state(bid, full=True)
        cb = find_exact(st4f["elements"], "close", "Button") or find_contains(st4f["elements"], "close", "Button")
        if cb:
            okc3, tc3 = A.click_el(cb["id"]); A.wait(0.5)
            st4 = A.state(bid)
            closed = st4["windows"] < wins_pre
            closemethod = f"activate+cmd+w then close-button {cb['id']} ok={okc3} ({tc3[:70]})"
    quit_via(A, bid)
    passed = hit and gone and closed
    ev = (f"marker={marker!r} typed+verified={hit} emptied={gone} via {emptymethod} "
          f"window closed={closed} via {closemethod} windows {wins0}->{wins_pre}->{st4['windows']}")
    return passed, (("create+verify+empty+close ok " if passed else "sticky flow incomplete ") + ev)

def task_weather(A, ctx):
    bid = "com.apple.weather"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.2)
    st = A.state(bid, full=True)
    assert st["ok"], "state failed"
    el = None
    for x in st["elements"]:
        if norm_role(x["role"]) == "Button" and ("°" in x["label"] or "Forecast" in x["label"]):
            el = x; break
    detail = "no city/hourly control present (recorded); snapshot-only verify"
    if el:
        okc, tc = A.click_el(el["id"]); assert okc, f"click hourly/city: {tc[:150]}"
        detail = f"clicked {el['id']} {el['label'][:50]!r}"
    A.wait(0.5)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_stocks(A, ctx):
    bid = "com.apple.stocks"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.5)
    st = A.state(bid, full=True)
    A.wait(0.8)
    st = A.state(bid, full=True)
    assert st["ok"], "state failed"
    el = None
    for x in st["elements"]:
        lab = x["label"] + " " + x["value"]
        if norm_role(x["role"]) in ("Row", "Button", "StaticText") and re.search(r"(ASX|AAPL|MSFT|watchlist|\$|%|S&P|NASDAQ)", lab, re.I):
            el = x; break
    detail = f"no watchlist row/control present (recorded; elems={dump(st['elements'],6)}); snapshot-only verify"
    if el:
        okc, tc = A.click_el(el["id"])
        if not okc:
            ctx["retries"] += 1
            okc, tc = A.click_match(bid, el["label"][:30] or "Stocks", role="Button")
        detail = f"clicked {el['id']} {el['role']} {el['label'][:50]!r} ok={okc}"
        assert okc, f"click watchlist: {tc[:150]}"
    A.wait(0.5)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_maps(A, ctx):
    bid = "com.apple.Maps"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid, full=True)
    nn = find_exact(st["elements"], "Not Now", "Button")
    if nn:
        A.click_el(nn["id"]); A.wait(0.8); st = A.state(bid, full=True)
    def sydney_outside_field(sx):
        return any("sydney" in (x["label"] + " " + x["value"]).lower() and norm_role(x["role"]) not in ("TextField", "SearchField")
                   for x in sx["elements"])
    pre = sydney_outside_field(st)
    tf = find_role(st["elements"], "TextField", "SearchField")
    method = "?"
    if tf:
        oks, ts = A.set_value(tf["id"], "Sydney")
        assert oks, f"set Sydney: {ts[:150]}"
        A.press("return", app=bid); method = f"set_value {tf['id']} + Return"
    else:
        A.press("cmd+l", app=bid); A.type_text("Sydney", app=bid); A.press("return", app=bid); method = "cmd+l+type+Return"
    A.wait(1.8)
    st2 = A.state(bid, full=True, force_fresh=True)
    hit = sydney_outside_field(st2)
    if not hit:
        ctx["retries"] += 1; A.wait(0.8); st2 = A.state(bid, full=True, force_fresh=True); hit = sydney_outside_field(st2)
    quit_via(A, bid)
    slines = [f'{x["role"]} {x["label"][:50]!r}' for x in st2["elements"] if "sydney" in (x["label"]+x["value"]).lower()][:3]
    return hit, (f"searched Sydney via {method}; Sydney outside search field: {slines}" if hit else "Sydney only/absent outside search field in post-search snapshot") + f" | pre_search_sydney_outside_field={pre} windows={st2['windows']}"

def task_mail(A, ctx):
    bid = "com.apple.mail"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.2)
    st = A.state(bid, full=True)
    assert st["ok"] and st["windows"] >= 1, f"windows={st['windows']} ok={st['ok']}"
    row = None
    for x in st["elements"]:
        if norm_role(x["role"]) == "Row" and re.search(r"20\d\d", x["label"] + x["value"]):
            row = x; break
    if row is None:
        for x in st["elements"]:
            if norm_role(x["role"]) == "Row" and x["label"].strip():
                row = x; break
    detail = "no message row found; snapshot-only"
    if row:
        A.activate(bid); A.wait(0.3)
        A.hover_el(row["id"])
        okc, tc = A.click_el(row["id"])
        detail = f"selected first message row {row['id']} ok={okc} ({tc[:60]})"
    A.wait(0.5)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"read-only; windows={st['windows']}->{st2['windows']}; {detail}; nothing opened/sent"

def task_contacts(A, ctx):
    bid = "com.apple.AddressBook"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid, full=True)
    assert st["ok"], "state failed"
    row = None
    for x in st["elements"]:
        if norm_role(x["role"]) == "Row" and x["label"].strip():
            row = x; break
    detail = "no contact row present (recorded); snapshot-only verify"
    if row:
        A.activate(bid); A.wait(0.4)
        okc, tc = A.click_el(row["id"]); assert okc, f"click contact row: {tc[:150]}"
        detail = f"clicked contact row {row['id']} {row['label'][:40]!r} (read-only select)"
    A.wait(0.4)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_preview(A, ctx):
    bid = "com.apple.Preview"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid)
    passed = st["ok"]
    stq = A.state(bid, query="Open", full=True)
    A.wait(0.4)
    st2 = A.state(bid)
    if not (st["ok"] or stq["ok"] or st2["ok"]):
        ctx["retries"] += 1
        A.wait(0.6); st = A.state(bid); passed = st["ok"]
    else:
        passed = st["ok"] or stq["ok"] or st2["ok"]
    quit_via(A, bid)
    return bool(passed), f"state call succeeded (objective criterion); windows={st['windows']} elems={len(st['elements'])}"

def task_fontbook(A, ctx):
    bid = "com.apple.FontBook"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid, full=True)
    assert st["ok"], "state failed"
    el = None
    for x in st["elements"]:
        if x["label"].startswith("Show "):
            el = x; break
    if el is None:
        stq = A.state(bid, query="Show", full=True)
        for x in stq["elements"]:
            if x["label"].startswith("Show "):
                el = x; break
        if el is None and stq["elements"]:
            detail_q = dump(stq["elements"], 4)
    if el is None:
        el = find_role(st["elements"], "Row")
    detail = "no font family row present (recorded); snapshot-only verify"
    if el:
        okc, tc = A.click_el(el["id"])
        if not okc:
            alt = None
            for x in st["elements"]:
                if norm_role(x["role"]) == "StaticText" and x["label"] and x["label"] not in ("Aa",):
                    alt = x; break
            if alt:
                okc, tc = A.click_el(alt["id"])
                detail = f"clicked {el['id']} failed ({tc[:80]}); fallback StaticText {alt['id']} {alt['label'][:30]!r} ok={okc}"
            else:
                detail = f"clicked {el['id']} {el['role']} {el['label'][:40]!r} ok={okc} ({tc[:80]})"
        else:
            detail = f"clicked font family control {el['id']} {el['role']} {el['label'][:50]!r}"
        assert okc, f"click font family failed: {tc[:150]}"
    A.wait(0.4)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_imagecapture(A, ctx):
    bid = "com.apple.ImageCapture"
    ok, t = A.launch(bid)
    used = bid
    if not ok:
        # adaptation: real bundle id variant
        bid2 = "com.apple.Image_Capture"
        ok, t = A.launch(bid2)
        used = bid2
        assert ok, f"launch failed both {bid} and {bid2}: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid, full=True)
    detail = "no permission dialog present"
    cancel = find_exact(st["elements"], "Cancel", "Button") or find_contains(st["elements"], "Cancel", "Button")
    low = st["raw_clean"].lower()
    if cancel and ("permission" in low or "allow" in low or "access" in low):
        okc, tc = A.click_el(cancel["id"])
        detail = f"permission dialog present; clicked Cancel {cancel['id']} ok={okc}"
        A.wait(0.5); st = A.state(bid)
    A.wait(0.3)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid)
    return passed, f"read-only snapshot ok={passed} windows={st2['windows']}; {detail}; bundle_used={used}"

TASKS = [
    ("Calculator",     task_calculator,    "Calculator"),
    ("TextEdit",       task_textedit,      "TextEdit"),
    ("Finder",         task_finder,        None),
    ("Safari",         task_safari,        "Safari"),
    ("Terminal",       task_terminal,      "Terminal"),
    ("Calendar",       task_calendar,      "Calendar"),
    ("Clock",          task_clock,         "Clock"),
    ("Dictionary",     task_dictionary,    "Dictionary"),
    ("System Settings",task_settings,      None),
    ("Reminders",      task_reminders,     "Reminders"),
    ("Notes",          task_notes,         "Notes"),
    ("Stickies",       task_stickies,      "Stickies"),
    ("Weather",        task_weather,       "Weather"),
    ("Stocks",         task_stocks,        "Stocks"),
    ("Maps",           task_maps,          "Maps"),
    ("Mail",           task_mail,          "Mail"),
    ("Contacts",       task_contacts,      "Contacts"),
    ("Preview",        task_preview,       "Preview"),
    ("Font Book",      task_fontbook,      "Font Book"),
    ("Image Capture",  task_imagecapture,  "Image Capture"),
]

def main():
    only = None
    if len(sys.argv) > 1 and sys.argv[1]:
        only = {s.strip().lower() for s in sys.argv[1].split(",")}
    started = datetime.now(timezone.utc).isoformat()
    log(f"START coreuse-only verify-20 driver (subagent B) server={SERVER} only={only or 'all'}")
    log("ADAPTATIONS: JSON elements AX-roles label=title|description|value; full=true+force_fresh for verify snapshots (default interactive-only excludes StaticText); click match needs app field; press_key chords cmd+q confirm; windows=len(windows); ImageCapture bundle fallback com.apple.Image_Capture if com.apple.ImageCapture fails.")
    log("NOTE: prior subagent-A leftovers possible (Notes 'verify-20-note', blank Stickies); recorded in evidence, not silently passed.")
    for proc in ["Calculator","TextEdit","Safari","Terminal","Calendar","Clock","Dictionary",
                 "Reminders","Notes","Stickies","Weather","Stocks","Maps","Mail","Contacts",
                 "Preview","Font Book","Image Capture"]:
        pkill(proc)
    time.sleep(1.0)
    srv = Server()
    A = Core(srv)
    results = []
    def flush(ended=None):
        apps = results
        total_calls = sum(r["tool_calls"] for r in apps)
        total_wall = sum(r["wall_ms"] for r in apps)
        npass = sum(1 for r in apps if r["pass"])
        allcalls = [c for r in apps for c in r["calls"]]
        def med(toolname):
            vals = [c["ms"] for c in allcalls if c["tool"] == toolname]
            return round(statistics.median(vals)) if vals else None
        per_tool = {}
        for c in allcalls:
            per_tool.setdefault(c["tool"], []).append(c["ms"])
        doc = {
            "server": SERVER,
            "started_at": started,
            "ended_at": ended or datetime.now(timezone.utc).isoformat(),
            "complete": ended is not None,
            "totals": {
                "apps_run": len(apps),
                "passed": npass,
                "failed": len(apps) - npass,
                "total_wall_ms": total_wall,
                "total_tool_calls": total_calls,
                "median_get_app_state_ms": med("get_app_state"),
                "median_click_ms": med("click"),
                "median_launch_app_ms": med("launch_app"),
                "per_tool_median_ms": {k: round(statistics.median(v)) for k, v in per_tool.items()},
                "per_tool_calls": {k: len(v) for k, v in per_tool.items()},
            },
            "apps": apps,
        }
        with open(RESULTS, "w") as f:
            json.dump(doc, f, indent=1)
        return doc
    for name, fn, proc in TASKS:
        if only and name.lower() not in only:
            continue
        c0 = len(srv.calls_log)
        t0 = time.monotonic()
        ctx = {"retries": 0}
        passed, evidence = False, ""
        timed_out = False
        try:
            passed, evidence = fn(A, ctx)
        except ServerTimeout as e:
            timed_out = True
            evidence = f"TIMEOUT (>45s tool call): {e}"
            log(f"[{name}] TIMEOUT, restarting server: {e}")
            try: srv.restart()
            except Exception as e2: evidence += f" | restart failed: {e2}"
            A = Core(srv)
        except AssertionError as e:
            evidence = f"FAIL: {e}"
        except Exception as e:
            evidence = f"EXC {type(e).__name__}: {e}"
        wall = round((time.monotonic() - t0) * 1000)
        calls = srv.calls_log[c0:]
        rec = {
            "app": name,
            "pass": bool(passed),
            "evidence": str(evidence)[:1200],
            "wall_ms": wall,
            "tool_calls": len(calls),
            "calls": calls,
            "retries": ctx["retries"],
        }
        if timed_out:
            rec["timeout"] = True
        results.append(rec)
        flush()
        log(f"[{name}] {'PASS' if passed else 'FAIL'} wall={wall}ms calls={len(calls)} retries={ctx['retries']} :: {str(evidence)[:220]}")
        if proc:
            pkill(proc)
            time.sleep(0.5)
    ended = datetime.now(timezone.utc).isoformat()
    doc = flush(ended=ended)
    srv.stop()
    t = doc["totals"]
    log(f"DONE passed={t['passed']}/{t['apps_run']} wall={t['total_wall_ms']}ms calls={t['total_tool_calls']} "
        f"med_state={t['median_get_app_state_ms']} med_click={t['median_click_ms']} med_launch={t['median_launch_app_ms']}")
    print(json.dumps({"passed": t["passed"], "apps_run": t["apps_run"], "total_wall_ms": t["total_wall_ms"],
                      "total_tool_calls": t["total_tool_calls"],
                      "median_get_app_state_ms": t["median_get_app_state_ms"],
                      "median_click_ms": t["median_click_ms"],
                      "median_launch_app_ms": t["median_launch_app_ms"],
                      "results": RESULTS, "log": LOGF}, indent=1))

if __name__ == "__main__":
    main()
