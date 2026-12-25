#!/usr/bin/env python3
"""Independent verification bench: ASIDE (munim-computer-use) only, 20 macOS apps.
Spawns ONE aside server via subprocess stdio (JSON-RPC newline-delimited),
records monotonic wall time per tools/call, counts every tools/call.
Writes aside-results.json + aside-log.txt incrementally next to this file.
Test-only driver: does not modify the server or its config.
"""
import json, os, random, re, statistics, string, subprocess, sys, threading, time, queue
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER = os.path.expanduser("~/.local/bin/munim-computer-use")
RESULTS = os.path.join(HERE, "aside-results.json")
LOGF = os.path.join(HERE, "aside-log.txt")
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
        self.calls_log = []  # {tool, ms, ok, error?} for every tools/call, in order
        self._next_id = 100
        self.start()
    def start(self):
        self.p = subprocess.Popen([SERVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self._pending = {}  # id -> queue
        self._lock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()
        self._raw({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                   "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                              "clientInfo": {"name": "verify20-aside", "version": "1"}}}, timeout=30)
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
        """Returns (is_error, text, ms). Raises ServerTimeout on timeout."""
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

# ---------------- aside adapter ----------------
class Aside:
    def __init__(self, srv): self.s = srv
    def launch(self, app, wait_seconds=12):
        e, t, _ = self.s.tool("launch_app", {"app": app, "wait_seconds": wait_seconds})
        return not e, t
    def activate(self, app):
        e, t, _ = self.s.tool("activate_app", {"app": app}); return not e, t
    def state(self, app, query=None):
        args = {"app": app}
        if query: args["query"] = query
        e, t, _ = self.s.tool("get_app_state", args)
        elems = []
        for line in t.splitlines():
            m = re.search(r'\[(e\d+)\]\s+([A-Za-z]+)(?::\s*|\s+)?(?:"([^"]*)")?(?:\s+value="([^"]*)")?', line)
            if m:
                elems.append({"id": m.group(1), "role": m.group(2), "label": m.group(3) or "", "value": m.group(4) or "", "line": line.strip()})
        m = re.search(r"windows=(\d+)", t)
        wins = int(m.group(1)) if m else 0
        return {"ok": not e, "err": e, "raw": t, "elements": elems, "windows": wins}
    def click(self, eid):
        e, t, _ = self.s.tool("click", {"element_id": eid}); return not e, t
    def set_value(self, eid, value):
        e, t, _ = self.s.tool("set_value", {"element_id": eid, "value": value}); return not e, t
    def type_text(self, text, eid=None):
        a = {"text": text}
        if eid: a["element_id"] = eid
        e, t, _ = self.s.tool("type_text", a); return not e, t
    def press(self, key, mods=None):
        a = {"key": key}
        if mods: a["modifiers"] = mods
        e, t, _ = self.s.tool("press_key", a); return not e, t
    def hover(self, eid):
        e, t, _ = self.s.tool("hover", {"element_id": eid}); return not e, t
    def wait(self, sec):
        e, t, _ = self.s.tool("wait", {"seconds": sec}); return not e, t

def find_exact(elems, label, role_sub=None):
    for x in elems:
        if x["label"] == label and (role_sub is None or role_sub.lower() in x["role"].lower()):
            return x
    return None

def find_contains(elems, needle, role_sub=None):
    n = needle.lower()
    for x in elems:
        if n in x["label"].lower() and (role_sub is None or role_sub.lower() in x["role"].lower()):
            return x
    return None

def find_role(elems, *subs):
    for x in elems:
        if any(s.lower() in x["role"].lower() for s in subs):
            return x
    return None

def dump(elems, n=12):
    return "; ".join(f'{x["id"]} {x["role"]} {x["label"][:28]!r}' for x in elems[:n])

def pkill(name):
    try: subprocess.run(["pkill", "-x", name], capture_output=True)
    except Exception: pass

def quit_via(A, bundle, procname, extra_discard=None):
    """Best-effort cmd+q through the server (counted), then caller pkills."""
    try:
        A.activate(bundle)
    except Exception:
        pass
    try:
        A.press("q", ["cmd"])
    except Exception:
        pass
    try:
        A.wait(0.4)
    except Exception:
        pass
    if extra_discard:
        try: extra_discard(A)
        except Exception: pass

# ---------------- tasks (each fully drives + quits its app; returns pass, evidence) ----------------
# ctx: {"retries": int} mutable counter for retry steps.

def task_calculator(A, ctx):
    bid = "com.apple.calculator"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid)
    assert st["ok"], f"state failed"
    el = find_exact(st["elements"], "All Clear", "Button")
    if el:
        okc, tc = A.click(el["id"]); assert okc, f"click All Clear: {tc[:120]}"
    for lbl in ["7", "Add", "8", "Equals"]:
        st = A.state(bid, query=lbl)
        el = find_exact(st["elements"], lbl, "Button") or find_contains(st["elements"], lbl, "Button")
        assert el, f"button {lbl!r} not found; elems={dump(st['elements'])}"
        okc, tc = A.click(el["id"]); assert okc, f"click {lbl}: {tc[:150]}"
    A.wait(0.5)
    st = A.state(bid)
    clean = strip_marks(st["raw"])
    disp = re.findall(r'StaticText "([^"]*)"', clean)
    hit = any(d.strip() == "15" for d in disp)
    if not hit:
        ctx["retries"] += 1
        A.wait(0.8)
        st = A.state(bid)
        clean = strip_marks(st["raw"])
        disp = re.findall(r'StaticText "([^"]*)"', clean)
        hit = any(d.strip() == "15" for d in disp)
    quit_via(A, bid, "Calculator")
    ev = f"display StaticTexts={disp} windows={st['windows']}" + ("" if hit else f"; raw14={clean[:300]!r}")
    return hit, ("display shows 15" if hit else "display missing 15") + " | " + ev

def task_textedit(A, ctx):
    bid = "com.apple.TextEdit"
    marker = "verify-20-" + "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid)  # snapshot first: targets the app for press_key routing
    tries = 0
    while st["windows"] == 0 and tries < 4:  # slow launch: no AX window yet (observed >12s once)
        ctx["retries"] += 1; tries += 1
        A.wait(1.5); st = A.state(bid)
    A.press("n", ["cmd"])
    A.wait(0.6)
    st = A.state(bid)
    el = find_role(st["elements"], "TextArea") or find_role(st["elements"], "TextField")
    if not el:
        # Open panel still up: click New Document image/button if present, then cmd+n once more
        el2 = find_contains(st["elements"], "New Document")
        if el2:
            A.click(el2["id"]); A.wait(0.6); st = A.state(bid)
            el = find_role(st["elements"], "TextArea") or find_role(st["elements"], "TextField")
    assert el, f"no text area; windows={st['windows']} elems={dump(st['elements'])} raw_head={st['raw'][:200]!r}"
    okset, tset = A.set_value(el["id"], marker)
    if not okset:
        okt, tt = A.type_text(marker, el["id"])
        assert okt, f"set_value and type_text both failed: {tset[:100]} / {tt[:100]}"
    A.wait(0.4)
    st2 = A.state(bid)
    hit = marker in st2["raw"]
    if not hit:
        ctx["retries"] += 1
        A.wait(0.6)
        st2 = A.state(bid, query=marker)
        hit = marker in st2["raw"]
    # quit discarding
    def discard(A2):
        st3 = A2.state(bid, query="Save")
        el3 = find_exact(st3["elements"], "Don't Save") or find_contains(st3["elements"], "Don't Save") or find_exact(st3["elements"], "Delete")
        if el3: A2.click(el3["id"])
        A2.wait(0.4)
    quit_via(A, bid, "TextEdit", extra_discard=discard)
    return hit, (f"marker {marker!r} read back from fresh snapshot" if hit else f"marker {marker!r} NOT read back") + f" | windows={st2['windows']}"

def task_finder(A, ctx):
    bid = "com.apple.finder"
    ok, t = A.activate(bid); assert ok, f"activate failed: {t[:150]}"
    st = A.state(bid)
    assert st["ok"] and st["windows"] >= 1, f"windows={st['windows']} ok={st['ok']}"
    el = find_role(st["elements"], "Button")
    hov = "no-button"
    if el:
        okh, th = A.hover(el["id"]); hov = f"{el['id']} {el['role']} {el['label'][:24]!r} ok={okh}"
    A.wait(0.3)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1
    if not passed:
        ctx["retries"] += 1
        st2 = A.state(bid); passed = st2["ok"] and st2["windows"] >= 1
    return passed, f"windows={st['windows']}->{st2['windows']} hover_target={hov} (Finder left running)"

def task_safari(A, ctx):
    bid = "com.apple.Safari"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.2)
    st = A.state(bid, query="Address")
    el = find_contains(st["elements"], "Address") or find_role(st["elements"], "TextField", "SearchField", "ComboBox")
    if el:
        oks, ts = A.set_value(el["id"], "https://example.com")
        assert oks, f"set url: {ts[:150]}"
        A.press("return")
    else:
        A.press("l", ["cmd"]); A.type_text("https://example.com"); A.press("return")
    A.wait(2.0)
    st2 = A.state(bid, query="Example")
    hit = "Example" in st2["raw"]
    if not hit:
        ctx["retries"] += 1
        A.wait(1.0)
        st2 = A.state(bid)
        hit = "Example" in st2["raw"]
    quit_via(A, bid, "Safari")
    return hit, (f"page contains 'Example' after navigating to https://example.com (field={'yy' if el else 'cmd+l'})" if hit else "Example title/text not found") + f" | win={st2['windows']}"

def task_terminal(A, ctx):
    bid = "com.apple.Terminal"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st = A.state(bid)  # snapshot-targets the app for press/type routing
    A.activate(bid)
    okc, tc = A.press("c", ["ctrl"])
    if not okc:
        # observed: activate-first can break press targeting ("app no longer running"); re-snapshot re-targets
        ctx["retries"] += 1
        A.state(bid)
        okc, tc = A.press("c", ["ctrl"])
    A.wait(0.3)
    okt, tt = A.type_text("echo verify-20-marker")
    if not okt:
        ctx["retries"] += 1
        A.state(bid)
        okt, tt = A.type_text("echo verify-20-marker")
    A.press("return")
    A.wait(0.8)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1 and okc and okt
    quit_via(A, bid, "Terminal")
    ev = (f"ctrl+c ok={okc} ({tc[:80]}) type ok={okt} ({tt[:80]}) windows={st2['windows']} "
          f"shell_value_seen={'verify-20-marker' in st2['raw']}")
    return passed, ("protocol-level pass: AX cannot read terminal output; press/type/return all ok + snapshot windows>=1"
                    if passed else "protocol step failed (see detail)") + " | " + ev

def task_calendar(A, ctx):
    bid = "com.apple.iCal"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid, query="Today")
    el = find_exact(st["elements"], "Today", "Button") or find_contains(st["elements"], "Today", "Button")
    assert el, f"Today button not found; elems={dump(st['elements'])}"
    okc, tc = A.click(el["id"]); assert okc, f"click Today: {tc[:150]}"
    A.wait(0.5)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Calendar")
    return passed, f"Today button {el['id']} clicked; post-click snapshot ok={passed} windows={st2['windows']}"

def task_clock(A, ctx):
    bid = "com.apple.clock"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid, query="World")
    el = (find_exact(st["elements"], "World Clock")
          or find_contains(st["elements"], "World Clock", "RadioButton")
          or find_contains(st["elements"], "World Clock", "Button")
          or find_contains(st["elements"], "World", "RadioButton")
          or find_role(st["elements"], "RadioButton", "Button"))
    assert el, f"World Clock control not found; elems={dump(st['elements'])}"
    okc, tc = A.click(el["id"]); assert okc, f"click World Clock: {tc[:150]}"
    A.wait(0.5)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Clock")
    return passed, f"clicked {el['id']} {el['role']} {el['label'][:40]!r}; post-click snapshot ok={passed}"

def task_dictionary(A, ctx):
    bid = "com.apple.Dictionary"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid)
    el = find_role(st["elements"], "SearchField", "TextField") or find_contains(st["elements"], "Search")
    assert el, f"search field not found; elems={dump(st['elements'])}"
    oks, ts = A.set_value(el["id"], "apple"); assert oks, f"set apple: {ts[:150]}"
    A.press("return")
    A.wait(0.8)
    st2 = A.state(bid, query="apple")
    hit = "apple" in st2["raw"].lower()
    if not hit:
        ctx["retries"] += 1; A.wait(0.6); st2 = A.state(bid); hit = "apple" in st2["raw"].lower()
    quit_via(A, bid, "Dictionary")
    lines = [ln.strip()[:110] for ln in st2["raw"].splitlines() if "apple" in ln.lower()][:3]
    return hit, (f"apple content visible; e.g. {lines}" if hit else "no apple content in snapshot") + f" | win={st2['windows']}"

def task_settings(A, ctx):
    bid = "com.apple.systempreferences"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid)
    A.wait(0.5)
    stq = A.state(bid, query="Wi-Fi")
    st2 = A.state(bid)
    passed = st["ok"] and st["windows"] >= 1 and st2["ok"]
    wi = [x for x in stq["elements"]][:4]
    return passed, (f"read-only: windows={st['windows']} snapshot ok; query Wi-Fi elems={dump(wi,4)}; left running"
                    if passed else f"snapshot failed windows={st['windows']} ok={st['ok']}")

def task_reminders(A, ctx):
    bid = "com.apple.reminders"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid)
    cont = find_exact(st["elements"], "Continue", "Button")  # first-launch welcome sheet blocks UI
    if cont:
        okc0, _ = A.click(cont["id"]); assert okc0, "click Continue (welcome sheet)"
        A.wait(1.2); st = A.state(bid)
    st = A.state(bid, query="Today")
    assert st["ok"], "state failed"
    el = find_contains(st["elements"], "Today", "Button") or find_contains(st["elements"], "Today")
    detail = "Today control absent (recorded); snapshot-ok verify"
    clicked = False
    if el and el["role"] in ("Button", "Row", "RadioButton", "Tab"):
        # activate+hover first: background clicks hit aside's false "covered by AXMenuBar" path (probes)
        A.activate(bid); A.wait(0.4)
        st1b = A.state(bid, query="Today")
        el2 = find_contains(st1b["elements"], "Today", "Button") or find_contains(st1b["elements"], "Today") or el
        A.hover(el2["id"])
        okc, tc = A.click(el2["id"]); assert okc, f"click Today: {tc[:150]}"
        clicked = True; detail = f"Today {el2['id']} {el2['role']} clicked (post-activate)"
    elif el:
        detail = f"Today present as {el['role']} {el['label'][:30]!r} (non-clickable role); not clicked"
    A.wait(0.4)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Reminders")
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_notes(A, ctx):
    bid = "com.apple.Notes"
    title = "verify-20-note"
    marker = "verify-20-" + "".join(random.choices(string.ascii_lowercase + string.digits, k=4)) + "-marker"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.2)
    st = A.state(bid)
    # Welcome sheet: Escape refreshes outline revealing Continue (observed); click it.
    if "Sheet" in st["raw"] or "Welcome to Notes" in st["raw"]:
        A.press("escape")
        A.wait(0.4)
        st = A.state(bid)
        el = find_exact(st["elements"], "Continue", "Button") or find_contains(st["elements"], "Continue") or find_exact(st["elements"], "Get Started")
        if el:
            okc, tc = A.click(el["id"]); assert okc, f"click Continue: {tc[:150]}"
            A.wait(1.2)
            st = A.state(bid)
        else:
            ctx["retries"] += 1
            A.press("escape"); A.wait(0.4); st = A.state(bid)
            el = find_contains(st["elements"], "Continue")
            if el:
                A.click(el["id"]); A.wait(1.2); st = A.state(bid)
    assert "Sheet" not in st["raw"], f"welcome sheet still blocking; head={st['raw'][:250]!r}"
    A.press("n", ["cmd"])
    A.wait(1.0)
    stn = A.state(bid)
    tas = [x for x in stn["elements"] if x["role"] == "TextArea"]
    ed = tas[-1] if tas else None  # editor pane (last TextArea); type with element focus, no click needed
    okt, tt = A.type_text(title, ed["id"] if ed else None); assert okt, f"type title: {tt[:150]}"
    A.wait(0.4)
    A.press("return")  # separate Return: embedded \n in type_text mangled text in probes
    okt2, tt2 = A.type_text(marker); assert okt2, f"type marker: {tt2[:150]}"
    A.wait(0.8)
    st2 = A.state(bid)
    low = st2["raw"].lower()  # Notes auto-capitalizes the title's first letter
    hit = title.lower() in low and marker.lower() in low
    if not hit:
        ctx["retries"] += 1
        A.wait(0.6); st2 = A.state(bid)
        low = st2["raw"].lower()
        hit = title.lower() in low and marker.lower() in low
    created = hit
    # delete: activate (fixes covered-by-menubar click failures in probes), hover+click the row, forward-delete
    deleted = False; deldetail = "not attempted"
    if created:
        A.activate(bid); A.wait(0.5)
        st2b = A.state(bid)
        row = None
        for x in st2b["elements"]:
            if x["role"] == "Row" and title.lower() in x["label"].lower():
                row = x; break
        if row is None:
            row = find_contains(st2b["elements"], title, "Row") or find_contains(st2b["elements"], title)
        clickok = None
        if row:
            A.hover(row["id"])
            clickok, tc = A.click(row["id"]); A.wait(0.5)
            # focus-verified selection: probes show a background click can land
            # without moving keyboard focus to the list (delete then hits the editor)
            stf = A.state(bid)
            ed_focused = any(x["role"] == "TextArea" and "(focused)" in x.get("line", "") for x in stf["elements"])
            if ed_focused:
                ctx["retries"] += 1
                rowf = None
                for x in stf["elements"]:
                    if x["role"] == "Row" and title.lower() in x["label"].lower():
                        rowf = x; break
                if rowf:
                    A.hover(rowf["id"])
                    clickok, tc = A.click(rowf["id"]); A.wait(0.5)
        okd, td = A.press("forwarddelete"); A.wait(0.9)
        st3 = A.state(bid)
        deleted = title.lower() not in st3["raw"].lower()
        deldetail = f"row={row['id'] if row else None} clickok={clickok} forwarddelete ok={okd} gone={deleted}"
        if not deleted:
            ctx["retries"] += 1
            okd2, td2 = A.press("delete"); A.wait(0.9)
            st3 = A.state(bid)
            deleted = title.lower() not in st3["raw"].lower()
            deldetail += f"; retry delete ok={okd2} gone={deleted}"
        if not deleted:
            ctx["retries"] += 1
            stb = A.state(bid)
            dbtn = find_contains(stb["elements"], "Delete", "Button")
            if dbtn:
                A.click(dbtn["id"]); A.wait(0.9)
                st3 = A.state(bid)
                deleted = title.lower() not in st3["raw"].lower()
                deldetail += f"; toolbar Delete {dbtn['id']} gone={deleted}"
            else:
                deldetail += "; no toolbar Delete button found"
    quit_via(A, bid, "Notes")
    passed = created and deleted
    ev = f"title={title!r} marker={marker!r} created+verified={created} deleted={deleted} ({deldetail})"
    return passed, (("create+verify+delete ok " if passed else "create/verify/delete incomplete ") + ev)

def task_stickies(A, ctx):
    bid = "com.apple.Stickies"
    marker = "verify-20-" + "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(0.8)
    st0 = A.state(bid)
    wins0 = st0["windows"]
    A.press("n", ["cmd"])
    A.wait(0.8)
    st = A.state(bid)
    ta = find_role(st["elements"], "TextArea")
    # first focused/empty TextArea belongs to the new sticky (window 0)
    okt, tt = A.type_text(marker)
    assert okt, f"type marker: {tt[:150]}"
    A.wait(0.6)
    st2 = A.state(bid)
    hit = marker in st2["raw"]
    if not hit:
        ctx["retries"] += 1; A.wait(0.6); st2 = A.state(bid); hit = marker in st2["raw"]
    # empty it: cmd+a + delete; fallback set_value "". Verify by TextArea label
    # (probes: cmd+a+delete sometimes leaves the last character behind)
    ta2 = None
    for x in st2["elements"]:
        if x["role"] == "TextArea" and marker in x["label"]:
            ta2 = x; break
    if ta2: A.click(ta2["id"])
    A.press("a", ["cmd"])
    A.press("delete")
    A.wait(0.5)
    st3 = A.state(bid)
    def ta_with_marker(stx, midx_hint=None):
        for x in stx["elements"]:
            if x["role"] == "TextArea" and marker[:14] in x["label"]:
                return x
        return None
    ta_left = ta_with_marker(st3)
    gone = ta_left is None
    emptymethod = "cmd+a+delete"
    if not gone:
        ctx["retries"] += 1
        target = ta_left or ta2
        if target:
            oks, ts = A.set_value(target["id"], "")
            A.wait(0.5); st3 = A.state(bid)
            gone = ta_with_marker(st3) is None
            emptymethod = f"cmd+a+delete left text ({ta_left['label'][:30]!r}); set_value '' on {target['id']} ok={oks}"
    # close the sticky window: activate, cmd+w; fallback block-parsed close-button click
    wins_pre_close = st3["windows"]
    A.activate(bid); A.wait(0.5)
    st3b = A.state(bid)
    wins_pre_close = st3b["windows"]
    A.press("w", ["cmd"])
    A.wait(0.6)
    st4 = A.state(bid)
    closed = st4["windows"] < wins_pre_close
    closemethod = "activate+cmd+w"
    if not closed:
        ctx["retries"] += 1
        blocks = re.split(r"── window \d+: ", st4["raw"])
        cb_id = None
        for b in blocks[1:2]:  # new sticky is window 0
            m = re.search(r'\[(e\d+)\]\s+Button "close"', b)
            if m: cb_id = m.group(1); break
        if cb_id is None:
            cb = find_exact(st4["elements"], "close", "Button")
            cb_id = cb["id"] if cb else None
        if cb_id:
            A.hover(cb_id)
            okc3, tc3 = A.click(cb_id); A.wait(0.7)
            st4 = A.state(bid)
            closed = st4["windows"] < wins_pre_close
            closemethod = f"activate+cmd+w then close-button {cb_id} ok={okc3} ({tc3[:70]})"
    quit_via(A, bid, "Stickies")
    passed = hit and gone and closed
    ev = (f"marker={marker!r} typed+verified={hit} emptied={gone} via {emptymethod} "
          f"window closed={closed} via {closemethod} windows {wins0}->{wins_pre_close}->{st4['windows']}")
    return passed, (("create+verify+empty+close ok " if passed else "sticky flow incomplete ") + ev)

def task_weather(A, ctx):
    bid = "com.apple.weather"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.5)
    st = A.state(bid)
    assert st["ok"], "state failed"
    el = None
    for x in st["elements"]:
        if x["role"] == "Button" and ("°" in x["label"] or "Forecast" in x["label"]):
            el = x; break
    detail = "no city/hourly control present (recorded); snapshot-only verify"
    if el:
        okc, tc = A.click(el["id"]); assert okc, f"click hourly/city: {tc[:150]}"
        detail = f"clicked {el['id']} {el['label'][:50]!r}"
    A.wait(0.6)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Weather")
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_stocks(A, ctx):
    bid = "com.apple.stocks"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(2.0)
    st = A.state(bid)
    A.wait(1.0)
    st = A.state(bid)
    assert st["ok"], "state failed"
    el = None
    for x in st["elements"]:
        lab = x["label"]
        if x["role"] in ("Row", "GenericElement", "Button") and re.search(r"(ASX|AAPL|MSFT|watchlist|\$|%|S&P|NASDAQ)", lab, re.I):
            el = x; break
    detail = f"no watchlist row/control present (welcome screen; elems={dump(st['elements'],6)}); snapshot-only verify"
    if el:
        okc, tc = A.click(el["id"])
        detail = f"clicked {el['id']} {el['role']} {el['label'][:50]!r} ok={okc}"
        assert okc, f"click watchlist: {tc[:150]}"
    A.wait(0.6)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Stocks")
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_maps(A, ctx):
    bid = "com.apple.Maps"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.2)
    st = A.state(bid)
    nn = find_exact(st["elements"], "Not Now", "Button")
    if nn:
        A.click(nn["id"]); A.wait(1.0); st = A.state(bid)
    pre = "sydney" in st["raw"].lower()
    tf = find_role(st["elements"], "TextField", "SearchField")
    method = "?"
    if tf:
        oks, ts = A.set_value(tf["id"], "Sydney")
        assert oks, f"set Sydney: {ts[:150]}"
        A.press("return"); method = f"set_value {tf['id']} + Return"
    else:
        A.press("l", ["cmd"]); A.type_text("Sydney"); A.press("return"); method = "cmd+l+type+Return"
    A.wait(2.0)
    st2 = A.state(bid)
    hit = "sydney" in st2["raw"].lower()
    if not hit:
        ctx["retries"] += 1; A.wait(1.0); st2 = A.state(bid); hit = "sydney" in st2["raw"].lower()
    quit_via(A, bid, "Maps")
    slines = [ln.strip()[:100] for ln in st2["raw"].splitlines() if "sydney" in ln.lower()][:3]
    return hit, (f"searched Sydney via {method}; post snapshot contains Sydney: {slines}" if hit else "Sydney not in post-search snapshot") + f" | pre_search_sydney_present={pre} windows={st2['windows']}"

def task_mail(A, ctx):
    bid = "com.apple.mail"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.5)
    st = A.state(bid)
    assert st["ok"] and st["windows"] >= 1, f"windows={st['windows']} ok={st['ok']}"
    row = None
    for x in st["elements"]:
        if x["role"] == "Row" and re.search(r"20\d\d", x.get("line", x["label"])):
            row = x; break
    if row is None:
        for x in st["elements"]:
            if x["role"] == "Row" and x["label"].strip():
                row = x; break
    detail = "no message row found; snapshot-only"
    if row:
        A.activate(bid); A.wait(0.4)  # uniform: activate+hover before row clicks (hit-test fix)
        A.hover(row["id"])
        okc, tc = A.click(row["id"])
        detail = f"selected first message row {row['id']} ok={okc} ({tc[:60]})"
    A.wait(0.6)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Mail")
    return passed, f"read-only; windows={st['windows']}->{st2['windows']}; {detail}; nothing opened/sent"

def task_contacts(A, ctx):
    bid = "com.apple.AddressBook"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid)
    assert st["ok"], "state failed"
    row = None
    for x in st["elements"]:
        if x["role"] == "Row" and x["label"].strip():
            row = x; break
    detail = "no contact row present (recorded); snapshot-only verify"
    if row:
        # activate+hover first: probes showed background row clicks fail the
        # aside hit-test ("covered by AXMenuBar"); post-activate clicks succeed
        A.activate(bid); A.wait(0.5)
        st1b = A.state(bid)
        row2 = None
        for x in st1b["elements"]:
            if x["role"] == "Row" and x["id"] == row["id"]:
                row2 = x; break
        if row2 is None:
            for x in st1b["elements"]:
                if x["role"] == "Row" and x["label"].strip():
                    row2 = x; break
        assert row2, "contact row vanished after activate"
        A.hover(row2["id"])
        okc, tc = A.click(row2["id"]); assert okc, f"click contact row: {tc[:150]}"
        detail = f"clicked contact row {row2['id']} {row2['label'][:40]!r} (read-only select, post-activate)"
    A.wait(0.5)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Contacts")
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_preview(A, ctx):
    bid = "com.apple.Preview"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid)
    passed = st["ok"]
    stq = A.state(bid, query="Open")
    if not (st["ok"] or stq["ok"]):
        ctx["retries"] += 1
        A.wait(0.8); st = A.state(bid); passed = st["ok"] or stq["ok"]
    quit_via(A, bid, "Preview")
    return bool(passed), f"state call succeeded (objective criterion); windows={st['windows']} elems={len(st['elements'])}"

def task_fontbook(A, ctx):
    bid = "com.apple.FontBook"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.0)
    st = A.state(bid)
    assert st["ok"], "state failed"
    el = None
    for x in st["elements"]:  # font-family expander groups first (not toolbar checkboxes)
        if x["role"] == "Group" and x["label"].startswith("Show "):
            el = x; break
    if el is None:
        stq = A.state(bid, query="Show")
        for x in stq["elements"]:
            if x["role"] == "Group" and x["label"].startswith("Show "):
                el = x; break
    if el is None:
        for x in st["elements"]:
            if x["label"].startswith("Show "):
                el = x; break
    if el is None:
        el = find_role(st["elements"], "Row")
    detail = "no font family row present (recorded); snapshot-only verify"
    if el:
        okc, tc = A.click(el["id"])
        if not okc:
            # try a StaticText font name in the same snapshot
            alt = None
            for x in st["elements"]:
                if x["role"] == "StaticText" and x["label"] and x["label"] not in ("Aa",):
                    alt = x; break
            if alt:
                okc, tc = A.click(alt["id"])
                detail = f"clicked {el['id']} failed ({tc[:80]}); fallback StaticText {alt['id']} {alt['label'][:30]!r} ok={okc}"
            else:
                detail = f"clicked {el['id']} {el['role']} {el['label'][:40]!r} ok={okc} ({tc[:80]})"
        else:
            detail = f"clicked font family control {el['id']} {el['role']} {el['label'][:50]!r}"
        assert okc, f"click font family failed: {tc[:150]}"
    A.wait(0.5)
    st2 = A.state(bid)
    passed = st2["ok"]
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Font Book")
    return passed, f"{detail}; post snapshot ok={passed} windows={st2['windows']}"

def task_imagecapture(A, ctx):
    bid = "com.apple.Image_Capture"
    ok, t = A.launch(bid); assert ok, f"launch failed: {t[:150]}"
    A.wait(1.2)
    st = A.state(bid)
    detail = "no permission dialog present"
    cancel = find_exact(st["elements"], "Cancel", "Button") or find_contains(st["elements"], "Cancel", "Button")
    if cancel and ("permission" in st["raw"].lower() or "allow" in st["raw"].lower() or "access" in st["raw"].lower()):
        okc, tc = A.click(cancel["id"])
        detail = f"permission dialog present; clicked Cancel {cancel['id']} ok={okc}"
        A.wait(0.6); st = A.state(bid)
    A.wait(0.4)
    st2 = A.state(bid)
    passed = st2["ok"] and st2["windows"] >= 1
    if not passed:
        ctx["retries"] += 1; st2 = A.state(bid); passed = st2["ok"]
    quit_via(A, bid, "Image Capture")
    return passed, f"read-only snapshot ok={passed} windows={st2['windows']}; {detail}"

TASKS = [
    ("Calculator",     task_calculator,    "Calculator"),
    ("TextEdit",       task_textedit,      "TextEdit"),
    ("Finder",         task_finder,        None),
    ("Safari",         task_safari,        "Safari"),
    ("Terminal",       task_terminal,      "Terminal"),
    ("Calendar",       task_calendar,      "Calendar"),
    ("Clock",          task_clock,         "Clock"),
    ("Dictionary",     task_dictionary,    "Dictionary"),
    ("System Settings",task_settings,      None),  # leave running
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
    log(f"START aside-only verify-20 driver-v3 FINAL (v2 + uniform activate-before-row-click, focus-verified Notes delete, FontBook role-preference; same 20 objectives) server={SERVER} only={only or 'all'}")
    # pre-clean test apps (Finder + System Settings left alone)
    for proc in ["Calculator","TextEdit","Safari","Terminal","Calendar","Clock","Dictionary",
                 "Reminders","Notes","Stickies","Weather","Stocks","Maps","Mail","Contacts",
                 "Preview","Font Book","Image Capture"]:
        pkill(proc)
    time.sleep(1.0)
    srv = Server()
    A = Aside(srv)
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
            A = Aside(srv)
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
        log(f"[{name}] {'PASS' if passed else 'FAIL'} wall={wall}ms calls={len(calls)} retries={ctx['retries']} :: {str(evidence)[:200]}")
        # cleanup fallback (shell pkill, not a counted tool call); skipped for Finder/System Settings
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
