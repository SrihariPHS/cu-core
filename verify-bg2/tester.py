#!/usr/bin/env python3
"""Background-only coreuse audit tester (bg2 round).

- Persistent coreuse stdio MCP subprocess; per-call 45s timeout -> restart server.
- NEVER calls activate_app, never passes activate:true.
- Frontmost probed via osascript before each app (Chrome sentinel discipline).
- Outputs: tester-progress.jsonl, tester-calls.jsonl, coreuse-bg-results.json, then tester.done LAST.
"""
import json
import os
import queue
import random
import re
import statistics
import string
import subprocess
import sys
import threading
import time
import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
BIN = os.path.expanduser("~/.local/bin/coreuse")
PROGRESS = BASE / "tester-progress.jsonl"
CALLSLOG = BASE / "tester-calls.jsonl"
RESULTS = BASE / "coreuse-bg-results.json"
DONEFILE = BASE / "tester.done"
STDERRLOG = BASE / "coreuse-stderr.log"
CALL_TIMEOUT = 45.0


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def rand4():
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(4))


class CallTimeout(Exception):
    pass


class Result:
    def __init__(self, ok, wall_ms, text, parsed, is_error):
        self.ok = ok
        self.wall_ms = wall_ms
        self.text = text or ""
        self.parsed = parsed
        self.is_error = is_error

    def snippet(self, n=250):
        t = " ".join(self.text.split())
        return t[:n]


class Client:
    def __init__(self):
        self.proc = None
        self.outq = None
        self.next_id = 1
        self.buffer = []
        self.per_tool = {}  # tool -> [wall_ms]
        self.total_calls = 0
        self.in_app = False
        self.app_calls = 0
        self.tools_count = None
        self.tool_names = []
        self.perms = None
        self.stderr_fh = open(STDERRLOG, "ab")

    # ---------- transport ----------
    def start(self):
        self.proc = subprocess.Popen(
            [BIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=self.stderr_fh, text=True, bufsize=1,
        )
        self.outq = queue.Queue()
        self.buffer = []
        proc = self.proc
        outq = self.outq

        def reader():
            try:
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    outq.put(obj)
            except Exception:
                pass
            outq.put(None)

        threading.Thread(target=reader, daemon=True).start()

    def kill(self):
        p = self.proc
        if p:
            try:
                if p.stdin:
                    p.stdin.close()
            except Exception:
                pass
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        self.proc = None

    def _send(self, obj):
        line = json.dumps(obj)
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def request(self, method, params, timeout=15.0):
        rid = self.next_id
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            # check buffer first
            for i, obj in enumerate(self.buffer):
                if obj.get("id") == rid:
                    return self.buffer.pop(i)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CallTimeout(f"{method} id={rid} exceeded {timeout}s")
            try:
                obj = self.outq.get(timeout=remaining)
            except queue.Empty:
                raise CallTimeout(f"{method} id={rid} exceeded {timeout}s")
            if obj is None:
                raise CallTimeout(f"{method} id={rid} server EOF")
            if obj.get("id") == rid:
                return obj
            self.buffer.append(obj)

    def notify(self, method, params=None):
        try:
            self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})
        except Exception:
            pass

    def initialize(self):
        self.start()
        self.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "bg2-tester", "version": "1.0"},
        }, timeout=15)
        self.notify("notifications/initialized", {})
        r = self.request("tools/list", {}, timeout=15)
        tools = r.get("result", {}).get("tools", [])
        self.tools_count = len(tools)
        self.tool_names = [t.get("name") for t in tools]
        pr = self.call_tool("check_permissions", {"prompt": False}, timeout=20)
        self.perms = pr.parsed if isinstance(pr.parsed, dict) else pr.text[:400]
        return self.tools_count

    def restart(self):
        self.kill()
        return self.initialize()

    # ---------- tools/call ----------
    def call_tool(self, name, args, timeout=CALL_TIMEOUT):
        assert name != "activate_app", "activate_app forbidden in bg2"
        assert args.get("activate") is not True, "activate:true forbidden in bg2"
        t0 = time.monotonic()
        try:
            resp = self.request("tools/call", {"name": name, "arguments": args}, timeout=timeout)
        except CallTimeout:
            wall = (time.monotonic() - t0) * 1000.0
            self._record(name, wall, False, "timeout")
            raise
        wall = (time.monotonic() - t0) * 1000.0
        result = resp.get("result") or {}
        if "error" in resp and not result:
            self._record(name, wall, False, str(resp.get("error"))[:200])
            return Result(False, wall, json.dumps(resp.get("error")), None, True)
        is_error = bool(result.get("isError"))
        texts = []
        for c in result.get("content", []) or []:
            if isinstance(c, dict) and c.get("type") == "text":
                texts.append(c.get("text", ""))
            elif isinstance(c, dict) and "text" in c:
                texts.append(str(c.get("text")))
        text = "\n".join(texts)
        parsed = None
        sc = result.get("structuredContent")
        if sc is not None:
            parsed = sc
        if parsed is None and text:
            try:
                parsed = json.loads(text)
            except Exception:
                parsed = None
        ok = not is_error
        self._record(name, wall, ok, text[:200] if not ok else "")
        return Result(ok, wall, text, parsed, is_error)

    def _record(self, name, wall_ms, ok, snippet):
        self.per_tool.setdefault(name, []).append(wall_ms)
        self.total_calls += 1
        if self.in_app:
            self.app_calls += 1
        try:
            with open(CALLSLOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "ts": now_iso(), "tool": name, "wall_ms": int(round(wall_ms)),
                    "ok": ok, "snippet": " ".join(str(snippet).split())[:200],
                }) + "\n")
        except Exception:
            pass


C = Client()


# ---------- osascript helpers (NOT coreuse activate) ----------
def frontmost():
    try:
        r = subprocess.run(
            ["osascript", "-e", 'tell application "System Events" to get name of first application process whose frontmost is true'],
            capture_output=True, text=True, timeout=10)
        v = r.stdout.strip()
        return v if v else f"error:{r.stderr.strip()[:120]}"
    except Exception as e:
        return f"error:{e}"


def osascript_quit(app_name):
    try:
        esc = app_name.replace('"', '\\"')
        r = subprocess.run(["osascript", "-e", f'tell application "{esc}" to quit'],
                           capture_output=True, text=True, timeout=10)
        return r.returncode == 0, (r.stderr.strip()[:120] or "ok")
    except Exception as e:
        return False, str(e)[:120]


# ---------- element helpers ----------
def el_labels(el):
    vals = []
    for k in ("title", "description", "value", "help"):
        v = el.get(k)
        if isinstance(v, str) and v.strip():
            vals.append(v)
    return vals


def el_label(el):
    labs = el_labels(el)
    return labs[0] if labs else ""


def elements_of(parsed):
    if isinstance(parsed, dict):
        els = parsed.get("elements")
        if isinstance(els, list):
            return els
    return []


def windows_of(parsed):
    if isinstance(parsed, dict):
        w = parsed.get("windows")
        if isinstance(w, list):
            return w
    return []


def norm(s):
    return (s or "").replace("’", "'").replace("‘", "'").lower()


def find_el(elts, needles, roles=None, exact=False, exclude_roles=None):
    """needles: preferred order. Returns first enabled match."""
    for needle in needles:
        n = norm(needle)
        for el in elts:
            if el.get("enabled") is False:
                continue
            if roles and el.get("role") not in roles:
                continue
            if exclude_roles and el.get("role") in exclude_roles:
                continue
            for lab in el_labels(el):
                nl = norm(lab)
                if (nl == n) if exact else (n in nl):
                    return el
    return None


def all_text(parsed, exclude_field_roles=False):
    parts = []
    for el in elements_of(parsed):
        if exclude_field_roles and el.get("role") in ("AXTextField", "AXSearchField", "AXSecureTextField"):
            continue
        parts.extend(el_labels(el))
    return "\n".join(parts)


def any_label_contains(elts, needle, exclude_roles=None):
    n = norm(needle)
    for el in elts:
        if exclude_roles and el.get("role") in exclude_roles:
            continue
        for lab in el_labels(el):
            if n in norm(lab):
                return True
    return False


# ---------- coreuse action helpers ----------
def snap(app, full=False, query=None, force_fresh=True):
    args = {"app": app}
    if full:
        args["full"] = True
    if query:
        args["query"] = query
    if force_fresh:
        args["force_fresh"] = True
    r = C.call_tool("get_app_state", args)
    return r


def launch(bid, name):
    r = C.call_tool("launch_app", {"bundle_id": bid, "wait_seconds": 10})
    if r.ok:
        return r
    return C.call_tool("launch_app", {"app": name, "wait_seconds": 10})


def click_el(el):
    return C.call_tool("click", {"element_id": el["id"]})


def click_label(app, needles, roles=None, exact=False, exclude_roles=None):
    """Snapshot -> find -> click. Returns (ok, used_label, err_snippet)."""
    r = snap(app, full=True)
    if not r.ok:
        return False, None, r.snippet()
    el = find_el(elements_of(r.parsed), needles, roles=roles, exact=exact, exclude_roles=exclude_roles)
    if el is None:
        return False, None, "not found: " + ",".join(needles)
    lab = el_label(el)
    cr = click_el(el)
    return cr.ok, lab, ("" if cr.ok else cr.snippet())


def press(app, key, confirm=False):
    args = {"key": key, "app": app}
    if confirm:
        args["confirm"] = True
    return C.call_tool("press_key", args)


def type_into(text, app=None, element_id=None):
    args = {"text": text}
    if element_id:
        args["element_id"] = element_id
    elif app:
        args["app"] = app
    return C.call_tool("type_text", args)


def set_field(element_id, value, submit=True):
    args = {"element_id": element_id, "value": value}
    if submit:
        args["submit"] = True
    return C.call_tool("set_value", args)


def is_running(bid, name):
    r = C.call_tool("list_apps", {})
    if not r.ok or not isinstance(r.parsed, dict):
        return None, r
    for a in r.parsed.get("apps", []) or []:
        if a.get("bundle_id") == bid or norm(a.get("name", "")) == norm(name):
            return True, r
    return False, r


def handle_dont_save(bid):
    """If a save dialog is showing, click Don't Save. Returns True if clicked."""
    try:
        r = snap(bid, full=True)
    except CallTimeout:
        raise
    except Exception:
        return False
    if not r.ok:
        return False
    el = find_el(elements_of(r.parsed), ["Don't Save", "Dont Save", "Don't delete", "Delete"],
                 roles=("AXButton", "AXMenuButton"), exact=False)
    # Only treat as dialog if a Save button also present (avoid random Delete buttons)
    if el is not None:
        lab = norm(el_label(el))
        if "save" in lab:
            cr = click_el(el)
            return cr.ok
    return False


def ensure_quit(bid, name, dialog=False):
    """Try coreuse quit paths; fall back to osascript quit (noted). Returns (quit_ok, detail)."""
    notes = []
    r = press(bid, "cmd+q", confirm=True)
    notes.append("press_key cmd+q " + ("ok" if r.ok else "err:" + r.snippet(120)))
    time.sleep(0.6)
    if dialog:
        if handle_dont_save(bid):
            notes.append("clicked Don't Save")
            time.sleep(0.5)
    running, _ = is_running(bid, name)
    if running is False:
        return True, "; ".join(notes) + "; quit via coreuse"
    # close_window fallback
    try:
        cr = C.call_tool("close_window", {"app": bid})
        notes.append("close_window " + ("ok" if cr.ok else "err:" + cr.snippet(120)))
    except CallTimeout:
        raise
    time.sleep(0.6)
    if dialog and handle_dont_save(bid):
        notes.append("clicked Don't Save after close_window")
        time.sleep(0.5)
    running, _ = is_running(bid, name)
    if running is False:
        return True, "; ".join(notes) + "; quit via coreuse close_window"
    okq, qmsg = osascript_quit(name)
    notes.append(f"osascquit cleanup ({'ok' if okq else 'err'} {qmsg})")
    time.sleep(0.8)
    if dialog and handle_dont_save(bid):
        notes.append("clicked Don't Save after osascript quit")
        time.sleep(0.5)
    running, _ = is_running(bid, name)
    if running is False:
        return True, "; ".join(notes)
    return False, "; ".join(notes) + "; STILL RUNNING"


def settle(s=0.6):
    time.sleep(s)


# ---------- the 20 tasks ----------
def t01_calculator():
    bid, name = "com.apple.calculator", "Calculator"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(0.8)
    steps = [
        ("7", ["7"]),
        ("Add", ["Add", "+", "Plus"]),
        ("8", ["8"]),
        ("Equals", ["Equals", "Equal", "="]),
    ]
    clicked = []
    for label, needles in steps:
        r = snap(bid, full=True)
        if not r.ok:
            return False, f"snapshot before {label} failed: " + r.snippet()
        el = find_el(elements_of(r.parsed), needles, roles=("AXButton", "AXMenuButton"),
                     exact=True)
        if el is None:
            el = find_el(elements_of(r.parsed), needles, roles=("AXButton", "AXMenuButton"))
        if el is None:
            return False, f"button {label} not found; clicked so far {clicked}"
        lab = el_label(el)
        cr = click_el(el)
        if not cr.ok:
            return False, f"click {label} ({lab}) failed: " + cr.snippet()
        clicked.append(f"{label}='{lab}'")
        settle(0.35)
    r = snap(bid, full=True)
    if not r.ok:
        return False, "post snapshot failed; clicked " + ",".join(clicked)
    disp = None
    for el in elements_of(r.parsed):
        for v in (el.get("value"), el.get("title")):
            if isinstance(v, str) and v.strip() == "15":
                disp = el_label(el) or v
                break
        if disp:
            break
    found15 = disp is not None or "15" in all_text(r.parsed)
    qok, qd = ensure_quit(bid, name)
    detail = f"clicked {clicked}; display15={found15} ({disp}); quit_ok={qok} [{qd}]"
    return bool(found15), detail


def t02_textedit():
    bid, name = "com.apple.TextEdit", "TextEdit"
    marker = "bg2-" + rand4()
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + marker + " " + lr.snippet()
    settle(0.7)
    r0 = snap(bid, full=True)
    pr = press(bid, "cmd+n")
    if not pr.ok:
        return False, f"cmd+n failed marker={marker}: " + pr.snippet()
    settle(0.7)
    r = snap(bid, full=True)
    if not r.ok:
        return False, f"snapshot after cmd+n failed marker={marker}: " + r.snippet()
    area = find_el(elements_of(r.parsed), [""], roles=("AXTextArea",)) if False else None
    for el in elements_of(r.parsed):
        if el.get("role") == "AXTextArea" and el.get("enabled") is not False:
            area = el
            break
    if area is not None:
        tr = type_into(marker, element_id=area["id"])
    else:
        tr = type_into(marker, app=bid)
    if not tr.ok:
        return False, f"type marker failed marker={marker}: " + tr.snippet()
    settle(0.5)
    r = snap(bid, full=True)
    verified = r.ok and marker in (r.text or "") or (r.ok and marker in all_text(r.parsed))
    qok, qd = ensure_quit(bid, name, dialog=True)
    detail = f"marker={marker} typed_ok=True verified={bool(verified)} quit_ok={qok} [{qd}]"
    return bool(verified), detail


def t03_finder():
    bid, name = "com.apple.finder", "Finder"
    r1 = snap(bid, full=False)
    if not r1.ok:
        return False, "snapshot1 failed: " + r1.snippet()
    nwin = len(windows_of(r1.parsed))
    elts = elements_of(r1.parsed)
    toolbar_ids = {e["id"] for e in elts if e.get("role") == "AXToolbar"}
    target = None
    for e in elts:
        if e.get("role") in ("AXButton", "AXMenuButton") and e.get("parent_id") in toolbar_ids and e.get("enabled") is not False:
            target = e
            break
    if target is None:
        target = find_el(elts, ["Share", "Group", "Action"], roles=("AXButton", "AXMenuButton"))
    if target is None:
        for e in elts:
            if e.get("role") == "AXMenuButton" and e.get("enabled") is not False:
                target = e
                break
    hover_ok = False
    hover_lab = None
    if target is not None:
        hover_lab = el_label(target)
        hr = C.call_tool("hover", {"element_id": target["id"]})
        hover_ok = hr.ok
        if not hr.ok:
            hover_lab = hover_lab + " err:" + hr.snippet(120)
    settle(0.4)
    r2 = snap(bid, full=False)
    ok2 = r2.ok
    detail = f"windows1={nwin} hover_target={hover_lab} hover_ok={hover_ok} snapshot2_ok={ok2}"
    return bool(nwin >= 1 and hover_ok and ok2), detail


def t04_safari():
    bid, name = "com.apple.Safari", "Safari"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.0)
    r = snap(bid, full=True)
    if not r.ok:
        return False, "snapshot failed: " + r.snippet()
    elts = elements_of(r.parsed)
    field = find_el(elts, ["Address"], roles=("AXTextField", "AXSearchField"))
    if field is None:
        for e in elts:
            if e.get("role") in ("AXTextField", "AXSearchField") and e.get("enabled") is not False:
                field = e
                break
    nav_ok = False
    nav_detail = ""
    if field is not None:
        sr = set_field(field["id"], "https://example.com", submit=True)
        nav_ok = sr.ok
        nav_detail = f"set_value addr id={field['id']} ok={sr.ok}"
        if not sr.ok:
            nav_detail += " err:" + sr.snippet(150)
    if not nav_ok:
        pr = press(bid, "cmd+l")
        settle(0.4)
        tr = type_into("https://example.com", app=bid)
        settle(0.3)
        rr = press(bid, "return")
        nav_ok = bool(tr.ok and rr.ok)
        nav_detail += f"; fallback cmd+l={pr.ok} type={tr.ok} return={rr.ok}"
    settle(1.8)
    r = snap(bid, full=True)
    found = r.ok and ("Example" in all_text(r.parsed) or "Example" in (r.text or ""))
    qok, qd = ensure_quit(bid, name)
    detail = f"{nav_detail}; Example_found={bool(found)} quit_ok={qok} [{qd}]"
    return bool(found), detail


def t05_terminal():
    bid, name = "com.apple.Terminal", "Terminal"
    marker = "bg2-" + rand4()
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed marker=" + marker + ": " + lr.snippet()
    settle(0.9)
    pr = press(bid, "cmd+n")
    settle(0.7)
    r = snap(bid, full=True)
    if not r.ok:
        return False, f"snapshot failed marker={marker}: " + r.snippet()
    cmd = "echo " + marker
    tr = type_into(cmd, app=bid)
    typed_ok = tr.ok
    detail_type = f"type '{cmd}' ok={typed_ok}"
    if not typed_ok:
        detail_type += " err:" + tr.snippet(150)
    rr = press(bid, "return")
    settle(0.8)
    r = snap(bid, full=True)
    snap_ok = r.ok
    marker_seen = snap_ok and (marker in all_text(r.parsed) or marker in (r.text or ""))
    qok, qd = ensure_quit(bid, name)
    detail = (f"marker={marker} cmd+n_ok={pr.ok} {detail_type} return_ok={rr.ok} "
              f"snapshot_ok={snap_ok} marker_seen={bool(marker_seen)} quit_ok={qok} [{qd}]")
    # protocol pass per brief: typed without error + snapshot ok
    return bool(typed_ok and snap_ok), detail


def t06_calendar():
    bid, name = "com.apple.iCal", "Calendar"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(0.9)
    okc, lab, err = click_label(bid, ["Today"], exact=True)
    if not okc:
        okc, lab, err = click_label(bid, ["Today"])
    settle(0.6)
    r = snap(bid, full=True)
    qok, qd = ensure_quit(bid, name)
    detail = f"Today clicked={okc} label={lab} err={err}; post_snapshot_ok={r.ok} quit_ok={qok} [{qd}]"
    return bool(r.ok), detail


def t07_clock():
    bid, name = "com.apple.clock", "Clock"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(0.9)
    okc, lab, err = click_label(bid, ["World Clock"])
    settle(0.6)
    r = snap(bid, full=True)
    qok, qd = ensure_quit(bid, name)
    detail = f"World Clock clicked={okc} label={lab} err={err}; post_snapshot_ok={r.ok} quit_ok={qok} [{qd}]"
    return bool(r.ok), detail


def t08_dictionary():
    bid, name = "com.apple.Dictionary", "Dictionary"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(0.9)
    r = snap(bid, full=True)
    if not r.ok:
        return False, "snapshot failed: " + r.snippet()
    elts = elements_of(r.parsed)
    field = find_el(elts, ["Search"], roles=("AXSearchField", "AXTextField"))
    if field is None:
        for e in elts:
            if e.get("role") in ("AXSearchField", "AXTextField") and e.get("enabled") is not False:
                field = e
                break
    nav_ok = False
    nav_detail = "no search field"
    if field is not None:
        sr = set_field(field["id"], "apple", submit=True)
        nav_ok = sr.ok
        nav_detail = f"set_value search id={field['id']} ok={sr.ok}"
        if not sr.ok:
            nav_detail += " err:" + sr.snippet(150)
    settle(0.9)
    r = snap(bid, full=True)
    found = r.ok and ("apple" in norm(all_text(r.parsed, exclude_field_roles=True)))
    qok, qd = ensure_quit(bid, name)
    detail = f"{nav_detail}; apple_outside_field={bool(found)} post_snapshot_ok={r.ok} quit_ok={qok} [{qd}]"
    return bool(found), detail


def t09_system_settings():
    bid, name = "com.apple.systempreferences", "System Settings"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.0)
    r = snap(bid, full=True)
    nwin = len(windows_of(r.parsed)) if r.ok else 0
    qok, qd = ensure_quit(bid, name)
    detail = f"read-only snapshot ok={r.ok} windows={nwin} quit_ok={qok} [{qd}]"
    return bool(r.ok and nwin >= 1), detail


def t10_reminders():
    bid, name = "com.apple.reminders", "Reminders"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(0.9)
    okc, lab, err = click_label(bid, ["Today"], exact=True)
    if not okc:
        okc, lab, err = click_label(bid, ["Today"])
    settle(0.6)
    r = snap(bid, full=True)
    qok, qd = ensure_quit(bid, name)
    detail = f"Today clicked={okc} label={lab} err={err}; post_snapshot_ok={r.ok} quit_ok={qok} [{qd}]"
    return bool(r.ok), detail


def t11_notes():
    bid, name = "com.apple.Notes", "Notes"
    title = "bg2-note-" + rand4()
    marker = "bg2-" + rand4()
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed title=" + title + ": " + lr.snippet()
    settle(0.8)
    pr = press(bid, "cmd+n")
    if not pr.ok:
        return False, f"cmd+n failed title={title}: " + pr.snippet()
    settle(0.7)
    r = snap(bid, full=True)
    if not r.ok:
        return False, f"snapshot after cmd+n failed title={title}: " + r.snippet()
    target = None
    for e in elements_of(r.parsed):
        if e.get("role") == "AXTextArea" and e.get("enabled") is not False:
            target = e
            break
    if target is None:
        for e in elements_of(r.parsed):
            if e.get("role") == "AXTextField" and e.get("enabled") is not False and "search" not in norm(el_label(e)):
                target = e
                break
    if target is not None:
        tr1 = type_into(title, element_id=target["id"])
    else:
        tr1 = type_into(title, app=bid)
    settle(0.4)
    press(bid, "return")
    settle(0.3)
    tr2 = type_into(marker, app=bid)
    settle(0.6)
    r = snap(bid, full=True)
    created = bool(r.ok and title in all_text(r.parsed))
    marker_seen = bool(r.ok and marker in all_text(r.parsed))
    # delete: click the note row/title element then cmd+delete
    del_ok = False
    del_detail = ""
    if created:
        row = find_el(elements_of(r.parsed), [title])
        if row is not None:
            cr = click_el(row)
            del_detail = f"row click ok={cr.ok} id={row['id']}"
            settle(0.5)
        else:
            del_detail = "row not found"
        dr = press(bid, "cmd+delete", confirm=True)
        del_detail += f"; cmd+delete ok={dr.ok}"
        if not dr.ok:
            del_detail += " err:" + dr.snippet(150)
        del_ok = dr.ok
        settle(0.7)
    r = snap(bid, full=True)
    title_after = bool(r.ok and title in all_text(r.parsed))
    marker_after = bool(r.ok and marker in all_text(r.parsed))
    qok, qd = ensure_quit(bid, name)
    detail = (f"title={title} marker={marker} type_title_ok={tr1.ok} type_marker_ok={tr2.ok} "
              f"created={created} marker_seen={marker_seen}; delete[{del_detail}] del_ok={del_ok} "
              f"title_after={title_after} marker_after={marker_after}; quit_ok={qok} [{qd}]")
    return bool(created and marker_seen and del_ok), detail


def t12_stickies():
    bid, name = "com.apple.Stickies", "Stickies"
    marker = "bg2-" + rand4()
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed marker=" + marker + ": " + lr.snippet()
    settle(0.8)
    r = snap(bid, full=True)
    if not r.ok:
        return False, f"pre snapshot failed marker={marker}: " + r.snippet()
    before_wins = windows_of(r.parsed)
    before_n = len(before_wins)
    pr = press(bid, "cmd+n")
    settle(0.7)
    tr_detail = f"cmd+n ok={pr.ok}"
    r = snap(bid, full=True)
    area = None
    if r.ok:
        for e in elements_of(r.parsed):
            if e.get("role") == "AXTextArea" and e.get("enabled") is not False:
                area = e
                break
    if area is not None:
        tr = type_into(marker, element_id=area["id"])
    else:
        tr = type_into(marker, app=bid)
    tr_detail += f"; type ok={tr.ok}"
    if not tr.ok:
        tr_detail += " err:" + tr.snippet(150)
    settle(0.6)
    r = snap(bid, full=True)
    verified = bool(r.ok and marker in all_text(r.parsed))
    wins_now = windows_of(r.parsed) if r.ok else []
    # find window index containing marker (title)
    idx = None
    for i, w in enumerate(wins_now):
        if marker in str(w.get("title", "")):
            idx = i
            break
    close_detail = ""
    close_ok = False
    order = []
    if idx is not None:
        order.append(idx)
    for i in (0, len(wins_now) - 1):
        if i >= 0 and i not in order:
            order.append(i)
    for wi in order:
        cr = C.call_tool("close_window", {"app": bid, "window_index": wi})
        close_detail += f"close_window[{wi}] ok={cr.ok}"
        if not cr.ok:
            close_detail += " err:" + cr.snippet(150)
        close_detail += "; "
        if cr.ok:
            close_ok = True
            break
        settle(0.4)
    settle(0.6)
    r = snap(bid, full=True)
    after_n = len(windows_of(r.parsed)) if r.ok else -1
    dropped = after_n >= 0 and after_n < (before_n + 1)  # new sticky added one; dropped if back <= before
    # stricter: dropped vs post-type count
    dropped = after_n >= 0 and after_n < len(wins_now)
    detail = (f"marker={marker} {tr_detail}; verified={verified} windows_before={before_n} "
              f"windows_typed={len(wins_now)} marker_window_idx={idx}; {close_detail}windows_after={after_n} dropped={dropped}")
    return bool(verified and dropped), detail


def t13_weather():
    bid, name = "com.apple.weather", "Weather"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.0)
    r = snap(bid, full=True)
    clicked = False
    lab = None
    if r.ok:
        cand = None
        for e in elements_of(r.parsed):
            if e.get("role") in ("AXButton", "AXStaticText", "AXRow", "AXMenuButton") and "°" in el_label(e):
                cand = e
                break
        if cand is not None:
            lab = el_label(cand)[:80]
            cr = click_el(cand)
            clicked = cr.ok
            if not cr.ok:
                lab += " err:" + cr.snippet(120)
    settle(0.7)
    r = snap(bid, full=True)
    qok, qd = ensure_quit(bid, name)
    detail = f"city/control clicked={clicked} label={lab}; post_snapshot_ok={r.ok} quit_ok={qok} [{qd}]"
    return bool(r.ok), detail


def t14_stocks():
    bid, name = "com.apple.stocks", "Stocks"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.0)
    r = snap(bid, full=True)
    clicked = False
    lab = None
    if r.ok:
        cand = None
        for e in elements_of(r.parsed):
            if e.get("role") in ("AXStaticText", "AXRow", "AXButton") and e.get("enabled") is not False:
                t = el_label(e).strip()
                if len(t) > 3 and any(ch.isalpha() for ch in t):
                    cand = e
                    break
        if cand is not None:
            lab = el_label(cand)[:80]
            cr = click_el(cand)
            clicked = cr.ok
            if not cr.ok:
                lab += " err:" + cr.snippet(120)
    settle(0.7)
    r = snap(bid, full=True)
    qok, qd = ensure_quit(bid, name)
    detail = f"watchlist/item clicked={clicked} label={lab}; post_snapshot_ok={r.ok} quit_ok={qok} [{qd}]"
    return bool(r.ok), detail


def t15_maps():
    bid, name = "com.apple.Maps", "Maps"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.0)
    r = snap(bid, full=True)
    if not r.ok:
        return False, "snapshot failed: " + r.snippet()
    pre_sydney = any_label_contains(elements_of(r.parsed), "Sydney",
                                     exclude_roles=("AXTextField", "AXSearchField"))
    elts = elements_of(r.parsed)
    field = find_el(elts, ["Search"], roles=("AXSearchField", "AXTextField"))
    if field is None:
        for e in elts:
            if e.get("role") in ("AXSearchField", "AXTextField") and e.get("enabled") is not False:
                field = e
                break
    nav_ok = False
    nav_detail = "no search field"
    if field is not None:
        sr = set_field(field["id"], "Sydney", submit=True)
        nav_ok = sr.ok
        nav_detail = f"set_value search id={field['id']} ok={sr.ok}"
        if not sr.ok:
            nav_detail += " err:" + sr.snippet(150)
    settle(1.4)
    r = snap(bid, full=True)
    found = r.ok and any_label_contains(elements_of(r.parsed), "Sydney",
                                         exclude_roles=("AXTextField", "AXSearchField"))
    found_any = r.ok and "sydney" in norm(all_text(r.parsed))
    qok, qd = ensure_quit(bid, name)
    detail = (f"{nav_detail}; pre_sydney_outside_field={pre_sydney} sydney_outside_field_after={bool(found)} "
              f"sydney_anywhere_after={bool(found_any)} quit_ok={qok} [{qd}]")
    return bool(found or found_any), detail


def t16_mail():
    bid, name = "com.apple.mail", "Mail"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.2)
    r = snap(bid, full=True)
    nwin = len(windows_of(r.parsed)) if r.ok else 0
    qok, qd = ensure_quit(bid, name)
    detail = f"read-only snapshot ok={r.ok} windows={nwin} quit_ok={qok} [{qd}]"
    return bool(r.ok and nwin >= 1), detail


def t17_contacts():
    bid, name = "com.apple.AddressBook", "Contacts"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.0)
    r = snap(bid, full=True)
    clicked = False
    lab = None
    if r.ok:
        cand = None
        for e in elements_of(r.parsed):
            if e.get("role") == "AXRow" and e.get("enabled") is not False:
                t = el_label(e).strip()
                if t and norm(t) not in ("contacts", "all contacts"):
                    cand = e
                    break
        if cand is not None:
            lab = el_label(cand)[:80]
            cr = click_el(cand)
            clicked = cr.ok
            if not cr.ok:
                lab += " err:" + cr.snippet(120)
    settle(0.6)
    r2 = snap(bid, full=True)
    qok, qd = ensure_quit(bid, name)
    detail = f"contact row clicked={clicked} label={lab}; post_snapshot_ok={r2.ok} quit_ok={qok} [{qd}]"
    return bool(r2.ok), detail


def t18_preview():
    bid, name = "com.apple.Preview", "Preview"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(0.9)
    r = snap(bid, full=True)
    nwin = len(windows_of(r.parsed)) if r.ok else 0
    qok, qd = ensure_quit(bid, name)
    detail = f"snapshot ok={r.ok} windows={nwin} quit_ok={qok} [{qd}]"
    return bool(r.ok), detail


def t19_fontbook():
    bid, name = "com.apple.FontBook", "Font Book"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.0)
    r = snap(bid, full=True)
    clicked = False
    lab = None
    if r.ok:
        cand = None
        skip = {"font book", "all fonts", "installed", "preview", "my fonts"}
        for e in elements_of(r.parsed):
            if e.get("role") == "AXRow" and e.get("enabled") is not False:
                t = el_label(e).strip()
                if t and norm(t) not in skip:
                    cand = e
                    break
        if cand is not None:
            lab = el_label(cand)[:80]
            cr = click_el(cand)
            clicked = cr.ok
            if not cr.ok:
                lab += " err:" + cr.snippet(120)
    settle(0.6)
    r2 = snap(bid, full=True)
    qok, qd = ensure_quit(bid, name)
    detail = f"family clicked={clicked} label={lab}; post_snapshot_ok={r2.ok} quit_ok={qok} [{qd}]"
    return bool(r2.ok), detail


def t20_image_capture():
    bid, name = "com.apple.Image_Capture", "Image Capture"
    lr = launch(bid, name)
    if not lr.ok:
        return False, "launch failed: " + lr.snippet()
    settle(1.0)
    r = snap(bid, full=True)
    dismiss_detail = "no dialog"
    if r.ok:
        txt = norm(all_text(r.parsed))
        looks_dialog = any(k in txt for k in ("permission", "allow", "request access", "access your", "password"))
        if looks_dialog:
            cel = find_el(elements_of(r.parsed), ["Cancel"], roles=("AXButton", "AXMenuButton"), exact=True)
            if cel is not None:
                cr = click_el(cel)
                dismiss_detail = f"dialog-like; clicked Cancel ok={cr.ok}"
                settle(0.6)
            else:
                dismiss_detail = "dialog-like text but no Cancel button"
    r = snap(bid, full=True)
    nwin = len(windows_of(r.parsed)) if r.ok else 0
    qok, qd = ensure_quit(bid, name)
    detail = f"snapshot ok={r.ok} windows={nwin} dismiss[{dismiss_detail}] quit_ok={qok} [{qd}]"
    return bool(r.ok and nwin >= 1), detail


TASKS = [
    ("Calculator", t01_calculator),
    ("TextEdit", t02_textedit),
    ("Finder", t03_finder),
    ("Safari", t04_safari),
    ("Terminal", t05_terminal),
    ("Calendar", t06_calendar),
    ("Clock", t07_clock),
    ("Dictionary", t08_dictionary),
    ("System Settings", t09_system_settings),
    ("Reminders", t10_reminders),
    ("Notes", t11_notes),
    ("Stickies", t12_stickies),
    ("Weather", t13_weather),
    ("Stocks", t14_stocks),
    ("Maps", t15_maps),
    ("Mail", t16_mail),
    ("Contacts", t17_contacts),
    ("Preview", t18_preview),
    ("Font Book", t19_fontbook),
    ("Image Capture", t20_image_capture),
]


def progress(obj):
    with open(PROGRESS, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj) + "\n")
        fh.flush()


def probe_frontmost_sentinel():
    fm = frontmost()
    if fm != "Google Chrome":
        time.sleep(1.0)
        fm2 = frontmost()
        return fm2, ("" if fm2 == "Google Chrome" else f"sentinel not front at app start: {fm2}")
    return fm, ""


def main():
    run_t0 = time.monotonic()
    # fresh outputs for this run (do not touch watcher files)
    for p in (PROGRESS, CALLSLOG, RESULTS):
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass
    tools_count = C.initialize()
    print(f"initialize: tools_count={tools_count} names={C.tool_names} perms={C.perms}", flush=True)

    per_app = []
    app_names_by_bid = {  # for timeout cleanup
        "Calculator": ("com.apple.calculator", "Calculator"),
        "TextEdit": ("com.apple.TextEdit", "TextEdit"),
        "Finder": ("com.apple.finder", "Finder"),
        "Safari": ("com.apple.Safari", "Safari"),
        "Terminal": ("com.apple.Terminal", "Terminal"),
        "Calendar": ("com.apple.iCal", "Calendar"),
        "Clock": ("com.apple.clock", "Clock"),
        "Dictionary": ("com.apple.Dictionary", "Dictionary"),
        "System Settings": ("com.apple.systempreferences", "System Settings"),
        "Reminders": ("com.apple.reminders", "Reminders"),
        "Notes": ("com.apple.Notes", "Notes"),
        "Stickies": ("com.apple.Stickies", "Stickies"),
        "Weather": ("com.apple.weather", "Weather"),
        "Stocks": ("com.apple.stocks", "Stocks"),
        "Maps": ("com.apple.Maps", "Maps"),
        "Mail": ("com.apple.mail", "Mail"),
        "Contacts": ("com.apple.AddressBook", "Contacts"),
        "Preview": ("com.apple.Preview", "Preview"),
        "Font Book": ("com.apple.FontBook", "Font Book"),
        "Image Capture": ("com.apple.Image_Capture", "Image Capture"),
    }

    for app_name, fn in TASKS:
        fm, sentinel_note = probe_frontmost_sentinel()
        progress({"app": app_name, "phase": "start", "ts": now_iso(), "frontmost_at_start": fm})
        C.in_app = True
        C.app_calls = 0
        t0 = time.monotonic()
        task_pass = False
        detail = ""
        try:
            task_pass, detail = fn()
            detail = str(detail)
        except CallTimeout as e:
            task_pass = False
            detail = f"TIMEOUT45: {e}; restarting coreuse server"
            try:
                C.in_app = False
                C.restart()
                detail += "; server restarted ok"
            except Exception as re_:
                detail += f"; restart failed: {re_}"
            bid, nm = app_names_by_bid.get(app_name, (None, app_name))
            okq, qmsg = osascript_quit(nm)
            detail += f"; cleanup osascript quit {nm}: ok={okq} {qmsg}"
        except Exception as e:
            task_pass = False
            detail = f"EXCEPTION {type(e).__name__}: {e}"
        finally:
            C.in_app = False
        wall_ms = int(round((time.monotonic() - t0) * 1000.0))
        if sentinel_note:
            detail = sentinel_note + "; " + detail
        rec = {
            "app": app_name,
            "task_pass": bool(task_pass),
            "wall_ms": wall_ms,
            "calls": int(C.app_calls),
            "detail": detail[:1500],
            "frontmost_at_start": fm,
        }
        per_app.append(rec)
        progress({"app": app_name, "phase": "done", "ts": now_iso(),
                  "task_pass": bool(task_pass), "detail": rec["detail"]})
        print(f"[{app_name}] pass={task_pass} wall={wall_ms}ms calls={rec['calls']} :: {rec['detail'][:300]}", flush=True)

    run_elapsed_ms = int(round((time.monotonic() - run_t0) * 1000.0))
    per_tool_median = {}
    per_tool_counts = {}
    total_wall = 0
    for tool, walls in C.per_tool.items():
        per_tool_counts[tool] = len(walls)
        per_tool_median[tool] = int(round(statistics.median(walls))) if walls else 0
        total_wall += sum(walls)
    results = {
        "tools_count": tools_count,
        "tools": C.tool_names,
        "permissions": C.perms,
        "per_app": per_app,
        "total_wall_ms": int(round(total_wall)),
        "run_elapsed_ms": run_elapsed_ms,
        "total_calls": int(C.total_calls),
        "per_tool_median_ms": per_tool_median,
        "per_tool_counts": per_tool_counts,
    }
    RESULTS.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {RESULTS} total_calls={C.total_calls} total_wall_ms={results['total_wall_ms']} elapsed={run_elapsed_ms}", flush=True)
    try:
        C.kill()
    except Exception:
        pass
    # tester.done LAST, only after results written
    DONEFILE.write_text(json.dumps({"done": True, "at": now_iso()}) + "\n", encoding="utf-8")
    print("touched tester.done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
