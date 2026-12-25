#!/usr/bin/env python3
"""Two-way computer-use test sub-agent B: agent-desktop ONLY.

Spawns ONE persistent `agent-desktop mcp` subprocess, speaks MCP JSON-RPC
over stdio (initialize -> notifications/initialized -> tools/list ->
tools/call), drives 10 macOS apps, verifies every objective by fresh
snapshot/list-windows read-back, writes results JSON incrementally.

Test-only: launches/closes the 10 named apps, reads System Settings
read-only, no clipboard/passwords/sends/purchases, never --headed,
never desktop_close_app force, retries only on disposition.retry=="safe".
"""
import json
import os
import random
import select
import statistics
import string
import subprocess
import threading
import time
import traceback
from collections import defaultdict
from datetime import datetime, timezone

BIN = os.path.expanduser("~/.local/node-v22.18.0-darwin-arm64/bin/agent-desktop")
RESULTS_PATH = os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verifier-mini/h2h-20261212/run1-ad/agentdesktop-results.json")
STATUS_VERBATIM = {"value": None}
VERSION_VERBATIM = {"value": None}
PKILL_APPS = ["Calculator", "TextEdit", "Safari", "Terminal", "Calendar",
              "Clock", "Dictionary", "Reminders"]
CALL_TIMEOUT_S = 45.0

CALL_LOG = []          # recorded pass only
PER_TOOL = defaultdict(list)          # recorded pass only: tool -> [ms, ...]
QUIRKS = []
SEQ = {"n": 0}                          # all tools/call counter (ids only)
REC_SEQ = {"n": 0}                      # recorded tools/call counter
RECORDING = {"on": False}               # True only during the recorded pass
OUTLIERS = []                           # recorded calls > 5000 ms
FIRST_SNAP_APPS = set()                 # apps whose first recorded snapshot seen
REMINDERS_EXACT = {"value": None}
CURRENT_APP = {"name": None}
RESTARTS = {"n": 0}
HANDSHAKES = []
SERVER_INFO = {}
TOOL_NAMES = []
TOOL_SCHEMAS = {}
START_PKILL_NOTES = []
TEXTEDIT_MARKER = "AGENTDESKTOP_REVIEW2_MARKER"
TERMINAL_TEXT = "echo AGENTDESKTOP_REVIEW2_MARKER"
WARMUP_RESULTS = []    # [{name, pass, detail}] -- no timings published
RECORDED_APPS = []     # [{name, pass, detail, wall_ms, calls, mechanisms}]
MICRO_RESULTS = []     # 5 entries, excluded from walls/latencies
PHASE = {"name": "warmup"}
PROTOCOL_RESTARTS = {"n": 0}
SHUTDOWN_INFO = {}
LOADAVG = {}


class McpTimeout(Exception):
    pass


class McpDead(Exception):
    pass


def now_iso():
    return datetime.now(timezone.utc).isoformat()



def capture_loadavg(label):
    try:
        a, b, c = os.getloadavg()
        LOADAVG[label] = {"1m": round(a, 2), "5m": round(b, 2), "15m": round(c, 2), "list": [round(a,2), round(b,2), round(c,2)], "at": now_iso()}
    except Exception as e:
        LOADAVG[label] = {"error": f"{type(e).__name__}: {e}", "at": now_iso()}
    return LOADAVG[label]

def err_code(env):
    if isinstance(env, dict):
        e = env.get("error")
        if isinstance(e, dict):
            return e.get("code")
        d = env.get("data")
        if isinstance(d, dict) and isinstance(d.get("error"), dict):
            return d["error"].get("code")
    return None


def retry_disposition(env):
    if isinstance(env, dict):
        for src in (env.get("error"), env.get("data")):
            if isinstance(src, dict):
                disp = src.get("disposition") or {}
                if isinstance(disp, dict) and disp.get("retry"):
                    return disp.get("retry")
    return None


def err_message(env):
    if isinstance(env, dict):
        for src in (env.get("error"), (env.get("data") or {}).get("error")
                    if isinstance(env.get("data"), dict) else None):
            if isinstance(src, dict) and src.get("message"):
                return str(src["message"])
        if env.get("raw_text"):
            return str(env["raw_text"])[:500]
    return None


def env_ok(env):
    if isinstance(env, dict) and "ok" in env:
        return bool(env.get("ok"))
    return False


def err_snippet(env, limit=600):
    try:
        return json.dumps(env, ensure_ascii=False)[:limit]
    except Exception:
        return str(env)[:limit]


def pkill_app(app):
    """pkill one app (spec list only); returns stderr note or ''."""
    try:
        r = subprocess.run(["pkill", app], capture_output=True, text=True,
                           timeout=10)
        note = (r.stderr or "").strip()
        return note
    except Exception as e:  # noqa: BLE001
        return f"pkill {app} exception: {e}"


def pkill_all_start():
    notes = []
    for app in PKILL_APPS:
        note = pkill_app(app)
        if note:
            notes.append(f"pkill {app}: {note}")
    return notes


# ---------------------------------------------------------------- MCP client
class Client:
    def __init__(self):
        self.proc = None
        self.pid = None
        self._id = 0
        self._buf = b""
        self.stderr_lines = []

    # -- lifecycle ---------------------------------------------------------
    def start(self):
        self.proc = subprocess.Popen(
            [BIN, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0)
        self.pid = self.proc.pid
        self._buf = b""
        t = threading.Thread(target=self._drain_stderr, daemon=True)
        t.start()
        t0 = time.monotonic()
        init = self.rpc("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "bench-agentdesktop", "version": "1.0"}})
        self.rpc("notifications/initialized", {}, notify=True)
        tools = self.rpc("tools/list", {})
        ms = (time.monotonic() - t0) * 1000.0
        result = (init or {}).get("result") or {}
        SERVER_INFO.update({
            "name": (result.get("serverInfo") or {}).get("name"),
            "version": (result.get("serverInfo") or {}).get("version"),
            "protocolVersion": result.get("protocolVersion"),
            "binary": BIN,
        })
        tl = ((tools or {}).get("result") or {}).get("tools") or []
        TOOL_NAMES.clear()
        TOOL_SCHEMAS.clear()
        for tool in tl:
            TOOL_NAMES.append(tool.get("name"))
            TOOL_SCHEMAS[tool.get("name")] = tool.get("inputSchema") or {}
        HANDSHAKES.append({"pid": self.pid, "handshake_ms": round(ms, 1),
                           "tools": len(tl), "at": now_iso()})
        return init

    def _drain_stderr(self):
        try:
            for raw in self.proc.stderr:
                try:
                    self.stderr_lines.append(
                        raw.decode("utf-8", "ignore").rstrip()[:500])
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass

    def stop(self):
        p = self.proc
        if p is None:
            return
        try:
            if p.stdin:
                p.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass
            try:
                p.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        self.proc = None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    # -- transport ---------------------------------------------------------
    def _send_line(self, obj):
        data = (json.dumps(obj) + "\n").encode()
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def _readline(self, deadline):
        fd = self.proc.stdout.fileno()
        while b"\n" not in self._buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpTimeout("45s deadline exceeded waiting for server")
            r, _, _ = select.select([fd], [], [], remaining)
            if not r:
                raise McpTimeout("45s deadline exceeded waiting for server")
            chunk = os.read(fd, 65536)
            if not chunk:
                raise McpDead("server stdout EOF (process died?)")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return line.decode("utf-8", "ignore")

    def rpc(self, method, params=None, notify=False, timeout=CALL_TIMEOUT_S):
        if not self.alive():
            raise McpDead("server process not alive")
        deadline = time.monotonic() + timeout
        if notify:
            self._send_line({"jsonrpc": "2.0", "method": method,
                             "params": params or {}})
            return None
        self._id += 1
        my_id = self._id
        self._send_line({"jsonrpc": "2.0", "id": my_id, "method": method,
                         "params": params or {}})
        while True:
            line = self._readline(deadline)
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if verbatim_id(msg) != my_id and "id" in msg:
                continue  # stale/interleaved response
            if "method" in msg and "id" not in msg:
                continue  # notification from server
            return msg

    # -- tools/call ---------------------------------------------------------
    def tool(self, name, args, app=None, _is_retry=False):
        """One timed tools/call. Returns parsed envelope dict.
        Raises McpTimeout/McpDead on transport failure (recorded first)."""
        SEQ["n"] += 1
        seq = SEQ["n"]
        ctx_app = app or CURRENT_APP["name"]
        t0 = time.monotonic()
        try:
            resp = self.rpc("tools/call", {"name": name, "arguments": args})
        except (McpTimeout, McpDead):
            ms = (time.monotonic() - t0) * 1000.0
            if RECORDING["on"]:
                PER_TOOL[name].append(ms)
                REC_SEQ["n"] += 1
                CALL_LOG.append({
                    "seq": seq, "tool": name, "app": ctx_app,
                    "ms": round(ms, 1), "ok": False,
                    "error_code": "TIMEOUT_45S" if isinstance(
                        sys_exc(), McpTimeout) else "SERVER_DEAD",
                    "args_summary": args_summary(args)})
                OUTLIERS.append({
                    "app": ctx_app, "tool": name, "ms": round(ms, 1),
                    "cause": "server-internal", "classification": "server-internal",
                    "retry_ms": None, "disposition": None,
                    "retry_result": "none: 45s timeout raises; app marked "
                                    "FAIL and server restarted per protocol",
                    "error_code": "TIMEOUT_45S" if isinstance(
                        sys_exc(), McpTimeout) else "SERVER_DEAD",
                    "evidence": f"no response within 45s deadline; "
                                f"args={args_summary(args)}"})
            raise
        ms = (time.monotonic() - t0) * 1000.0
        env, mcp_is_error = parse_tool_result(resp)
        ok = env_ok(env) if isinstance(env, dict) and "ok" in env \
            else not mcp_is_error
        if isinstance(env, dict):
            env["_mcp_is_error"] = bool(mcp_is_error)
            env["_ms"] = round(ms, 1)
        if RECORDING["on"]:
            PER_TOOL[name].append(ms)
            REC_SEQ["n"] += 1
            CALL_LOG.append({
                "seq": seq, "tool": name, "app": ctx_app,
                "ms": round(ms, 1), "ok": bool(ok),
                "error_code": err_code(env),
                "retry": retry_disposition(env),
                "args_summary": args_summary(args)})
            _first_snap_now = (name == "desktop_snapshot"
                               and ctx_app is not None
                               and ctx_app not in FIRST_SNAP_APPS)
            if name == "desktop_snapshot" and ctx_app:
                FIRST_SNAP_APPS.add(ctx_app)
            # Outlier rule: any recorded call over 5s gets ONE immediate
            # retry only when disposition.retry == "safe", or when it is a
            # launch/snapshot re-observe. Otherwise no retry (never
            # blind-retry; snapshot/re-find is left to the app task).
            if ms > 5000.0 and not _is_retry:
                code = err_code(env)
                first_snap = _first_snap_now
                if name == "desktop_launch":
                    cause = "cold launch"
                elif first_snap:
                    cause = "load"
                elif code and ("DIALOG" in str(code)
                               or "ALERT" in str(code)):
                    cause = "dialog"
                elif ms >= 20000.0:
                    cause = "server-internal"
                else:
                    cause = "other"
                disp = retry_disposition(env)
                disp_full = None
                if isinstance(env, dict):
                    for src in (env.get("error"), env.get("data")):
                        if isinstance(src, dict) and isinstance(src.get("disposition"), dict):
                            disp_full = src.get("disposition")
                            break
                evidence = (f"code={code} disposition={disp_full} retry={disp} "
                            f"seq={seq} args={args_summary(args)}")
                retry_result = ("not attempted: disposition.retry != safe "
                                "(rule: repeat an action only when "
                                "disposition.retry is 'safe')")
                retry_ms = None
                if disp == "safe":
                    try:
                        renv = self.tool(name, args, app=app,
                                         _is_retry=True)
                        retry_ms = renv.get('_ms') if isinstance(renv, dict) else None
                        retry_result = (
                            f"retried once immediately: "
                            f"ok={env_ok(renv)} code={err_code(renv)} "
                            f"ms={renv.get('_ms') if isinstance(renv, dict) else None}")
                    except Exception as rexc:  # noqa: BLE001
                        retry_result = (f"retry raised "
                                        f"{type(rexc).__name__}: {rexc}")
                OUTLIERS.append({
                    "app": ctx_app, "tool": name, "ms": round(ms, 1),
                    "cause": cause, "classification": cause,
                    "retry_ms": retry_ms,
                    "retry_result": retry_result, "disposition": disp_full,
                    "error_code": code, "evidence": evidence})
        return env


def sys_exc():
    import sys
    return sys.exc_info()[1]


def verbatim_id(msg):
    return msg.get("id") if isinstance(msg, dict) else None


def parse_tool_result(resp):
    """MCP result.content[].text is the agent-desktop JSON envelope."""
    if not isinstance(resp, dict):
        return {"raw": str(resp)}, True
    if "error" in resp and "result" not in resp:
        return {"raw_error": resp.get("error")}, True
    result = resp.get("result") or {}
    is_error = bool(result.get("isError"))
    texts = []
    for c in result.get("content") or []:
        if isinstance(c, dict) and c.get("type") == "text":
            texts.append(c.get("text") or "")
    text = "".join(texts)
    if not text:
        return {"ok": not is_error, "data": result}, is_error
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed, is_error
        return {"ok": not is_error, "data": parsed}, is_error
    except Exception:  # noqa: BLE001 - plain-text rejection
        return {"raw_text": text[:2000], "ok": not is_error}, is_error


def args_summary(args):
    out = {}
    for k, v in (args or {}).items():
        s = json.dumps(v, ensure_ascii=False) if not isinstance(
            v, (str, int, float, bool)) else str(v)
        out[k] = s[:120]
    return out


C = Client()


# ---------------------------------------------------------------- tree utils
def flatten(node, out=None):
    if out is None:
        out = []
    if isinstance(node, dict):
        out.append(node)
        for ch in node.get("children") or []:
            flatten(ch, out)
    return out


def nodes_of(env):
    if not env_ok(env):
        return []
    data = env.get("data") or {}
    return flatten(data.get("tree") or {})


def node_text(n):
    parts = []
    for k in ("name", "value", "title", "text"):
        v = n.get(k)
        if v not in (None, ""):
            parts.append(str(v))
    nid = n.get("native_id")
    if isinstance(nid, dict) and nid.get("value"):
        parts.append(str(nid["value"]))
    return " ".join(parts)


def strip_marks(s):
    return "".join(ch for ch in str(s)
                   if unicodedata_category(ch) != "Cf").strip()


def unicodedata_category(ch):
    import unicodedata
    return unicodedata.category(ch)


def find_nodes(nodes, name=None, contains=None, role=None, roles=None,
               require_ref=True):
    out = []
    for n in nodes:
        if require_ref and not n.get("ref_id"):
            continue
        nm = n.get("name") or ""
        if name is not None and nm.lower() != name.lower():
            continue
        if contains is not None and contains.lower() not in nm.lower():
            continue
        if role is not None and n.get("role") != role:
            continue
        if roles is not None and n.get("role") not in roles:
            continue
        out.append(n)
    return out


def snap_data_contains(env, needle):
    return needle in json.dumps(env.get("data") or {}, ensure_ascii=False)


# ---------------------------------------------------------------- primitives
def launch(app):
    return C.tool("desktop_launch", {"app": app}, app=app)


def close_app(app):
    return C.tool("desktop_close_app", {"app": app}, app=app)


def windows_of(app):
    env = C.tool("desktop_list_windows", {"app": app}, app=app)
    data = env.get("data") if isinstance(env, dict) else None
    wins = data if isinstance(data, list) else []
    return env, wins


def snapshot(app, tries=5, interval=0.7, **extra):
    """Snapshot with safe-retry polling on WINDOW_NOT_FOUND/APP_NOT_FOUND."""
    args = {"app": app, "timeout_ms": 15000}
    args.update(extra)
    last = None
    for i in range(max(1, tries)):
        last = C.tool("desktop_snapshot", args, app=app)
        if env_ok(last):
            return last
        code = err_code(last)
        if code in ("WINDOW_NOT_FOUND", "APP_NOT_FOUND") \
                and i < tries - 1:
            QUIRKS.append(f"{app}: snapshot poll retry code={code} "
                          f"disposition_retry={retry_disposition(last)} "
                          f"error={err_snippet(last, 300)}")
            time.sleep(interval)
            continue
        return last
    return last


def click_ref(ref, app):
    return C.tool("desktop_click", {"ref_id": ref}, app=app)


def click_by_search(app, search_fn, snap_kw=None, attempts=2):
    """Fresh snapshot -> find -> click; on retry==safe, refresh & retry once."""
    snap_kw = snap_kw or {}
    last_click = None
    last_node = None
    snap = None
    for _ in range(attempts):
        snap = snapshot(app, **snap_kw)
        if not env_ok(snap):
            return False, snap, last_click, last_node
        nodes = nodes_of(snap)
        ref_node = search_fn(nodes)
        if not ref_node:
            return False, snap, last_click, last_node
        last_node = ref_node
        last_click = click_ref(ref_node["ref_id"], app)
        if env_ok(last_click):
            return True, snap, last_click, ref_node
        if retry_disposition(last_click) == "safe":
            QUIRKS.append(
                f"{app}: click {ref_node.get('name')!r} failed "
                f"{err_code(last_click)} (retry safe) -> fresh snapshot retry")
            continue
        return False, snap, last_click, ref_node
    return False, snap, last_click, last_node


def median_ms(samples):
    return round(statistics.median(samples), 1) if samples else None


# ------------------------------------------------------------------- the 10
def app_calculator():
    mechs = []
    detail = []
    env = launch("Calculator")
    detail.append(f"launch ok={env_ok(env)}")
    snap = snapshot("Calculator", interactive_only=True)
    if not env_ok(snap):
        close_app("Calculator")
        return False, f"snapshot failed: {err_snippet(snap)}", mechs
    nodes = nodes_of(snap)
    refs = {}
    for label in ("7", "Add", "8", "Equals"):
        c = find_nodes(nodes, name=label, role="button")
        refs[label] = c[0]["ref_id"] if c else None
    detail.append(f"refs={refs}")
    batch_ok = False
    if all(refs.values()):
        cmds = [{"command": "click", "args": {"ref_id": refs[k]}}
                for k in ("7", "Add", "8", "Equals")]
        benv = C.tool("desktop_batch", {
            "commands_json": json.dumps(cmds),
            "stop_on_error": True, "timeout_ms": 30000}, app="Calculator")
        mechs.append("desktop_snapshot(interactive_only) refs -> "
                     "desktop_batch[{click 7,click Add,click 8,click Equals}]")
        bdata = benv.get("data") or {}
        results = bdata.get("results") or []
        batch_ok = env_ok(benv) and len(results) == 4 and all(
            r.get("ok") for r in results)
        detail.append(
            f"batch ok={env_ok(benv)} completed={bdata.get('completed_entries')}"
            f"/{bdata.get('total_entries')} elapsed_ms={bdata.get('elapsed_ms')} "
            f"all_entries_ok={all(r.get('ok') for r in results) if results else False}"
            f" err={err_snippet(benv, 300) if not batch_ok else ''}")
        if not batch_ok:
            QUIRKS.append(
                "Calculator desktop_batch incomplete -> fallback to "
                "fresh-snapshot individual clicks")
            detail.append("batch incomplete; falling back to individual clicks")
    if not batch_ok:
        # Fallback: fresh snapshot before every click (All Clear first best-effort)
        mechs.append("fallback: fresh snapshot + desktop_click per button")
        for label in ("7", "Add", "8", "Equals"):
            ok, _s, cenv, _n = click_by_search(
                "Calculator",
                lambda ns, lab=label: (find_nodes(ns, name=lab, role="button") or [None])[0],
                snap_kw={"interactive_only": True})
            detail.append(f"fallback click {label} ok={ok} "
                          f"err={err_snippet(cenv, 200) if not ok else ''}")
            if not ok:
                break
            time.sleep(0.2)
    time.sleep(0.4)
    verify = snapshot("Calculator")
    display_vals = []
    for n in nodes_of(verify):
        if n.get("role") == "statictext":
            v = strip_marks(n.get("value") or n.get("name") or "")
            if v:
                display_vals.append(v)
    has15 = any(v == "15" for v in display_vals)
    detail.append(f"display statictexts={display_vals[:6]} has15={has15}")
    cenv = close_app("Calculator")
    detail.append(f"close_app ok={env_ok(cenv)}")
    return bool(has15), "; ".join(detail), mechs


def app_textedit():
    mechs = []
    detail = [f"marker={TEXTEDIT_MARKER}"]
    env = launch("TextEdit")
    detail.append(f"launch ok={env_ok(env)} {err_snippet(env, 200) if not env_ok(env) else ''}")
    snap = snapshot("TextEdit", tries=8)
    if not env_ok(snap):
        detail.append(f"initial snapshot failed: {err_snippet(snap)}")
        close_app("TextEdit")
        return False, "; ".join(detail), mechs
    title = (snap.get("data") or {}).get("window", {}).get("title", "")
    detail.append(f"initial window title={title!r}")
    # Spec step: try cmd+n first; modifier chord to background app is a
    # known design limitation -> record and fall back to New button click.
    penv = C.tool("desktop_press", {"combo": "cmd+n", "app": "TextEdit"},
                  app="TextEdit")
    mechs.append(
        f"desktop_press cmd+n attempted: ok={env_ok(penv)} "
        f"code={err_code(penv)} retry={retry_disposition(penv)}")
    detail.append(f"press cmd+n ok={env_ok(penv)} code={err_code(penv)} "
                  f"snippet={err_snippet(penv, 250) if not env_ok(penv) else ''}")
    if not env_ok(penv):
        mechs.append("fallback: click 'New Document' button in Open picker "
                     "(preferred role=button over image; fresh snapshot on "
                     "STALE_REF)")
    # Ensure a document window exists (Open picker -> New Document button)
    cur = snapshot("TextEdit", tries=3)
    cur_nodes = nodes_of(cur)
    new_btns = find_nodes(cur_nodes, name="New Document", role="button")
    doc_fields = [n for n in cur_nodes if n.get("ref_id")
                  and n.get("role") in ("textfield", "textarea", "text")
                  and ("TypeText" in str(n.get("available_actions"))
                       or "SetValue" in str(n.get("available_actions")))]
    if new_btns and not (cur_nodes and cur_nodes[0].get("role") == "window"
                         and "Untitled" in (cur_nodes[0].get("name") or "")):
        ref = new_btns[0]["ref_id"]
        cenv = click_ref(ref, "TextEdit")
        detail.append(f"New Document button click ok={env_ok(cenv)} "
                      f"err={err_snippet(cenv, 250) if not env_ok(cenv) else ''}")
        if not env_ok(cenv) and retry_disposition(cenv) == "safe":
            ok2, _s, cenv2, _n = click_by_search(
                "TextEdit",
                lambda ns: (find_nodes(ns, name="New Document", role="button") or [None])[0])
            detail.append(f"New Document fresh-snapshot retry ok={ok2}")
            cenv = cenv2
        time.sleep(0.8)
    elif doc_fields:
        detail.append("already in a document window; no New click needed")
    else:
        detail.append("no New Document button and no doc field in picker snap "
                      f"(nodes={len(cur_nodes)}); will still try text fields below")
    # Type/set marker into the document text area, verify by read-back.
    verified = False
    for attempt in range(3):
        d = snapshot("TextEdit", tries=3)
        if not env_ok(d):
            detail.append(f"doc snapshot attempt{attempt} failed "
                          f"{err_snippet(d, 200)}")
            time.sleep(0.7)
            continue
        fields = [n for n in nodes_of(d) if n.get("ref_id")
                  and n.get("role") in ("textfield", "textarea", "text")
                  and ("TypeText" in str(n.get("available_actions"))
                       or "SetValue" in str(n.get("available_actions")))]
        if not fields:
            detail.append(f"attempt{attempt}: no editable fields found")
            break
        f0 = fields[0]
        detail.append(f"doc field ref={f0['ref_id']} role={f0.get('role')} "
                      f"actions={f0.get('available_actions')}")
        senv = C.tool("desktop_set_value",
                      {"ref_id": f0["ref_id"], "value": TEXTEDIT_MARKER},
                      app="TextEdit")
        if env_ok(senv):
            mechs.append("desktop_set_value on document textfield")
        else:
            detail.append(f"set_value failed code={err_code(senv)} "
                          f"{err_snippet(senv, 250)}; trying desktop_type")
            tenv = C.tool("desktop_type",
                          {"ref_id": f0["ref_id"], "text": TEXTEDIT_MARKER},
                          app="TextEdit")
            mechs.append(f"desktop_type fallback ok={env_ok(tenv)}")
            detail.append(f"type ok={env_ok(tenv)} code={err_code(tenv)}")
        time.sleep(0.4)
        v = snapshot("TextEdit", tries=2)
        if snap_data_contains(v, TEXTEDIT_MARKER):
            verified = True
            detail.append("marker verified in fresh snapshot")
            break
        time.sleep(0.5)
    # Quit discarding: graceful close; handle save dialog if one appears.
    cenv = close_app("TextEdit")
    detail.append(f"close_app ok={env_ok(cenv)}")
    time.sleep(0.8)
    after = snapshot("TextEdit", tries=1, timeout_ms=5000) \
        if "timeout_ms" in snapshot.__code__.co_varnames else snapshot("TextEdit", tries=1)
    if env_ok(after):
        disc = find_nodes(nodes_of(after), roles=("button",))
        dlg_btns = [n for n in disc if (n.get("name") or "").lower()
                    in ("don't save", "dont save", "delete", "discard")]
        detail.append(f"app still running after close; dialog buttons="
                      f"{[n.get('name') for n in disc][:10]}")
        if dlg_btns:
            denv = click_ref(dlg_btns[0]["ref_id"], "TextEdit")
            mechs.append(f"save-dialog click {dlg_btns[0].get('name')!r}")
            detail.append(f"dialog click ok={env_ok(denv)}")
            time.sleep(0.8)
    else:
        detail.append("post-close snapshot APP_NOT_FOUND (process exited, "
                      "no save dialog)")
    return bool(verified), "; ".join(detail), mechs


def app_finder():
    mechs = []
    detail = []
    env = launch("Finder")
    detail.append(f"launch ok={env_ok(env)} data={err_snippet(env, 250)}")
    wenv, wins = windows_of("Finder")
    detail.append(f"list_windows ok={env_ok(wenv)} count={len(wins)} "
                  f"titles={[w.get('title') for w in wins]}")
    launch_win = ((env.get("data") or {}).get("window") or {})
    wid = launch_win.get("id")
    if not wid:
        visible = [w for w in wins if w.get("visible")] or wins
        wid = visible[0].get("id") if visible else None
    detail.append(f"scoped window_id={wid}")
    # Unscoped snapshot: expected AMBIGUOUS_TARGET when >1 Finder window.
    uenv = C.tool("desktop_snapshot",
                  {"app": "Finder", "timeout_ms": 8000}, app="Finder")
    detail.append(f"unscoped snapshot ok={env_ok(uenv)} "
                  f"code={err_code(uenv)}")
    if wid:
        mechs.append("desktop_snapshot window_id-scoped (unscoped is "
                     "AMBIGUOUS_TARGET with >1 Finder window)")
        senv = snapshot("Finder", window_id=wid)
    else:
        senv = snapshot("Finder")
    detail.append(f"scoped snapshot ok={env_ok(senv)} "
                  f"code={err_code(senv)}")
    hover_note = "hover not attempted"
    if "desktop_hover" in TOOL_NAMES and env_ok(senv):
        nodes = nodes_of(senv)
        btns = [n for n in nodes if n.get("role") == "button" and n.get("ref_id")]
        pref = [n for n in btns if (n.get("name") or "").lower() in ("back", "forward", "share")]
        target = (pref or btns or [None])[0]
        if target:
            henv = C.tool("desktop_hover", {"ref_id": target["ref_id"]},
                          app="Finder")
            hover_note = (f"desktop_hover({target.get('name')!r}) "
                          f"ok={env_ok(henv)} code={err_code(henv)} "
                          f"retry={retry_disposition(henv)} "
                          f"snippet={err_snippet(henv, 250) if not env_ok(henv) else ''}")
            mechs.append("hover tool exists but requires --headed in headless "
                         "mode (see detail); recorded, not faked")
        else:
            hover_note = "no toolbar button ref found for hover"
    elif "desktop_hover" not in TOOL_NAMES:
        hover_note = "desktop_hover absent from tools/list (unavailable)"
    detail.append(hover_note)
    senv2 = snapshot("Finder", window_id=wid) if wid else snapshot("Finder")
    detail.append(f"second scoped snapshot ok={env_ok(senv2)}")
    cenv = close_app("Finder")
    detail.append(f"close_app attempt ok={env_ok(cenv)} code={err_code(cenv)} "
                  f"(Finder is a protected system process; not closed)")
    mechs.append("no Finder quit (protected process); windows read via "
                 "list_windows + window_id-scoped snapshots")
    passed = len(wins) >= 1 and env_ok(senv) and env_ok(senv2)
    return bool(passed), "; ".join(detail), mechs


def app_safari():
    mechs = []
    detail = []
    env = launch("Safari")
    detail.append(f"launch ok={env_ok(env)}")
    snap = snapshot("Safari", tries=6)
    if not env_ok(snap):
        close_app("Safari")
        return False, f"snapshot failed {err_snippet(snap)}; " + "; ".join(detail), mechs
    nodes = nodes_of(snap)
    fields = [n for n in nodes if n.get("ref_id")
              and n.get("role") in ("textfield", "searchfield")]
    def field_rank(n):
        nm = (n.get("name") or "").lower()
        score = 0
        if "smart search" in nm:
            score -= 10
        if "address" in nm:
            score -= 5
        if "SetValue" in str(n.get("available_actions")):
            score -= 3
        return score
    fields.sort(key=field_rank)
    if not fields:
        close_app("Safari")
        return False, "no address/search textfield in snapshot; " + "; ".join(detail), mechs
    f0 = fields[0]
    detail.append(f"address field ref={f0['ref_id']} name={f0.get('name')!r} "
                  f"role={f0.get('role')}")
    senv = C.tool("desktop_set_value",
                  {"ref_id": f0["ref_id"], "value": "https://example.com"},
                  app="Safari")
    mechs.append("desktop_set_value on Safari smart search field "
                 "(cmd+l chord avoided: modifier chords to background apps "
                 "fail process_focus by design)")
    detail.append(f"set_value ok={env_ok(senv)} code={err_code(senv)}")
    if env_ok(senv):
        penv = C.tool("desktop_press", {"combo": "return", "app": "Safari"},
                      app="Safari")
        mechs.append("desktop_press return (non-modifier; AXConfirm)")
        detail.append(f"press return ok={env_ok(penv)} code={err_code(penv)}")
    verified = False
    evidence = ""
    for i in range(6):
        time.sleep(1.0)
        v = snapshot("Safari", tries=1)
        if not env_ok(v):
            detail.append(f"poll{i} snapshot failed {err_code(v)}")
            continue
        for n in nodes_of(v):
            txt = node_text(n)
            if "Example" in txt:
                verified = True
                evidence = txt[:160]
                break
        if verified:
            detail.append(f"poll{i}: 'Example' found: {evidence!r}")
            break
    detail.append(f"example_verified={verified}")
    cenv = close_app("Safari")
    detail.append(f"close_app ok={env_ok(cenv)}")
    return bool(verified), "; ".join(detail), mechs


def app_terminal():
    mechs = []
    detail = []
    env = launch("Terminal")
    detail.append(f"launch ok={env_ok(env)}")
    snap = snapshot("Terminal", tries=6)
    if not env_ok(snap):
        close_app("Terminal")
        return False, f"snapshot failed {err_snippet(snap)}; " + "; ".join(detail), mechs
    _wenv, wins = windows_of("Terminal")
    detail.append(f"windows={len(wins)}")
    nodes = nodes_of(snap)
    shell = [n for n in nodes if n.get("name") == "shell" and n.get("ref_id")]
    sh = shell[0] if shell else None
    detail.append(f"shell ref={sh['ref_id'] if sh else None} "
                  f"actions={sh.get('available_actions') if sh else None}")
    # ctrl+c: modifier chord to background app (expected process_focus fail)
    cenv = C.tool("desktop_press", {"combo": "ctrl+c", "app": "Terminal"},
                  app="Terminal")
    mechs.append(f"desktop_press ctrl+c attempted: ok={env_ok(cenv)} "
                 f"code={err_code(cenv)} (background_chord/process_focus)")
    detail.append(f"ctrl+c ok={env_ok(cenv)} code={err_code(cenv)} "
                  f"snippet={err_snippet(cenv, 200) if not env_ok(cenv) else ''}")
    text = TERMINAL_TEXT
    tenv = None
    if sh:
        tenv = C.tool("desktop_type",
                      {"ref_id": sh["ref_id"], "text": text}, app="Terminal")
        mechs.append(f"desktop_type on shell ref attempted: ok={env_ok(tenv)} "
                     f"code={err_code(tenv)}")
        detail.append(f"type ok={env_ok(tenv)} code={err_code(tenv)} "
                      f"snippet={err_snippet(tenv, 200) if not env_ok(tenv) else ''}")
        senv2 = C.tool("desktop_set_value",
                       {"ref_id": sh["ref_id"], "value": text}, app="Terminal")
        mechs.append(f"desktop_set_value on shell ref attempted: "
                     f"ok={env_ok(senv2)} code={err_code(senv2)}")
        detail.append(f"set_value ok={env_ok(senv2)} code={err_code(senv2)}")
    # Fallback that works headless: plain-key presses go to the pid
    # (CGEventPostToPid) even when Terminal is not frontmost.
    pressed = 0
    press_failed = ""
    # First try a single batch of press commands; fall back to per-call.
    # '_' is not a valid key name (INVALID_ARGS); probe-verified CLI syntax
    # `press shift+- --app Terminal` delivered '_' to the shell.
    def _combo_for(ch):
        if ch == " ":
            return "space"
        if ch == "_":
            return "shift+-"
        return ch
    cmds = [{"command": "press",
             "args": {"combo": _combo_for(ch),
                      "app": "Terminal"}} for ch in text]
    cmds.append({"command": "press",
                 "args": {"combo": "return", "app": "Terminal"}})
    benv = C.tool("desktop_batch", {
        "commands_json": json.dumps(cmds), "stop_on_error": True,
        "timeout_ms": 40000}, app="Terminal")
    bdata = benv.get("data") or {}
    bresults = bdata.get("results") or []
    batch_all_ok = env_ok(benv) and bool(bresults) and all(
        r.get("ok") for r in bresults) \
        and bdata.get("completed_entries") == len(cmds)
    if batch_all_ok:
        pressed = len(text)
        mechs.append(f"desktop_batch[press x{len(text)} chars + press return] "
                     "(CGEventPostToPid to Terminal pid, background-safe; "
                     "'_' mapped to press combo 'shift+-' — bare '_' is INVALID_ARGS, probe-verified)")
        detail.append(f"batch press ok completed="
                      f"{bdata.get('completed_entries')}/{len(cmds)} "
                      f"elapsed_ms={bdata.get('elapsed_ms')}")
    else:
        detail.append(f"batch press incomplete ok={env_ok(benv)} "
                      f"completed={bdata.get('completed_entries')} "
                      f"err={err_snippet(benv, 300)}; per-call press fallback")
        QUIRKS.append("Terminal desktop_batch press sequence incomplete -> "
                      "per-call desktop_press fallback (resume from leading ok results)")
        _leading_ok = 0
        for _r in bresults:
            if _r.get("ok"):
                _leading_ok += 1
            else:
                break
        # Batch results leading oks are chars already delivered to the
        # shell command line; resume there instead of re-typing (which
        # would append a second partial copy, seen in run 1).
        pressed = min(_leading_ok, len(text))
        detail.append(f"batch leading_ok={_leading_ok}; resuming per-call press at char index {pressed} (char={text[pressed:pressed+1]!r})")
        for ch in text[pressed:]:
            combo = _combo_for(ch)
            penv = C.tool("desktop_press",
                          {"combo": combo, "app": "Terminal"}, app="Terminal")
            if env_ok(penv):
                pressed += 1
            else:
                press_failed = f"press {combo!r} code={err_code(penv)}"
                break
        if not press_failed:
            penv = C.tool("desktop_press",
                          {"combo": "return", "app": "Terminal"},
                          app="Terminal")
            mechs.append("per-call desktop_press chars + return fallback")
            detail.append(f"return press ok={env_ok(penv)}")
        else:
            detail.append(f"per-char press stopped: {press_failed}")
    time.sleep(1.0)
    v = snapshot("Terminal", tries=2)
    marker_verified = False
    tail = ""
    if env_ok(v):
        for n in nodes_of(v):
            if n.get("name") == "shell":
                val = n.get("value") or ""
                tail = repr(val[-220:])
                marker_verified = "AGENTDESKTOP_REVIEW2_MARKER" in val and val.count(
                    "AGENTDESKTOP_REVIEW2_MARKER") >= 2
                break
    detail.append(f"marker_verified={marker_verified} shell_tail={tail}")
    detail.append(f"typed_chars_ok={pressed}/{len(text)}")
    cenv2 = close_app("Terminal")
    detail.append(f"close_app ok={env_ok(cenv2)}")
    # Spec protocol: pass if commands sent without fatal error AND
    # windows>=1, marking honestly whether the marker actually executed.
    passed = len(wins) >= 1 and (marker_verified or pressed == len(text))
    if not marker_verified and passed:
        detail.append("PROTOCOL PASS per spec (windows>=1 + presses delivered) "
                      "but marker execution NOT verified in shell read-back")
    return bool(passed), "; ".join(detail), mechs


def app_calendar():
    mechs = []
    detail = []
    env = launch("Calendar")
    detail.append(f"launch ok={env_ok(env)}")
    ok, _s, cenv, node = click_by_search(
        "Calendar",
        lambda ns: (find_nodes(ns, name="Today", role="button") or [None])[0])
    mechs.append("fresh snapshot + desktop_click 'Today' button")
    detail.append(f"Today click ok={ok} err={err_snippet(cenv, 200) if not ok else ''}")
    time.sleep(0.4)
    v = snapshot("Calendar", tries=2)
    detail.append(f"verify snapshot ok={env_ok(v)}")
    _wenv, wins = windows_of("Calendar")
    detail.append(f"windows={len(wins)}")
    cenv2 = close_app("Calendar")
    detail.append(f"close_app ok={env_ok(cenv2)}")
    return bool(ok and env_ok(v)), "; ".join(detail), mechs


def app_clock():
    mechs = []
    detail = []
    env = launch("Clock")
    detail.append(f"launch ok={env_ok(env)}")
    def find_wc(ns):
        c = find_nodes(ns, name="World Clock", role="radiobutton")
        if c:
            return c[0]
        c = find_nodes(ns, contains="World Clock")
        return c[0] if c else None
    ok, snap_before, cenv, node = click_by_search("Clock", find_wc)
    mechs.append("fresh snapshot + desktop_click 'World Clock' radiobutton")
    pre = ""
    if node:
        pre = f"ref={node['ref_id']} value={node.get('value')!r} role={node.get('role')}"
    detail.append(f"World Clock node {pre}; click ok={ok} "
                  f"err={err_snippet(cenv, 200) if not ok else ''}")
    if not ok and node and "desktop_check" in TOOL_NAMES:
        kenv = C.tool("desktop_check", {"ref_id": node["ref_id"]}, app="Clock")
        mechs.append(f"desktop_check fallback ok={env_ok(kenv)}")
        detail.append(f"check fallback ok={env_ok(kenv)} code={err_code(kenv)}")
        ok = env_ok(kenv)
    time.sleep(0.4)
    v = snapshot("Clock", tries=2)
    detail.append(f"verify snapshot ok={env_ok(v)}")
    post_val = None
    for n in nodes_of(v):
        if (n.get("name") or "") == "World Clock":
            post_val = n.get("value")
            break
    detail.append(f"World Clock value after={post_val!r}")
    cenv2 = close_app("Clock")
    detail.append(f"close_app ok={env_ok(cenv2)}")
    passed = env_ok(v) and (ok or post_val == "1")
    return bool(passed), "; ".join(detail), mechs


def app_dictionary():
    mechs = []
    detail = []
    env = launch("Dictionary")
    detail.append(f"launch ok={env_ok(env)}")
    snap = snapshot("Dictionary", tries=6)
    if not env_ok(snap):
        close_app("Dictionary")
        return False, f"snapshot failed {err_snippet(snap)}; " + "; ".join(detail), mechs
    nodes = nodes_of(snap)
    fields = [n for n in nodes if n.get("ref_id")
              and n.get("role") in ("textfield", "searchfield")
              and "SetValue" in str(n.get("available_actions"))]
    if not fields:
        fields = [n for n in nodes if n.get("ref_id")
                  and n.get("role") in ("textfield", "searchfield")]
    if not fields:
        close_app("Dictionary")
        return False, "no search field found; " + "; ".join(detail), mechs
    f0 = fields[0]
    detail.append(f"search field ref={f0['ref_id']} role={f0.get('role')} "
                  f"initial_value={str(f0.get('value'))[:60]!r}")
    senv = C.tool("desktop_set_value",
                  {"ref_id": f0["ref_id"], "value": "apple"}, app="Dictionary")
    mechs.append("desktop_set_value(search field, 'apple')")
    detail.append(f"set_value ok={env_ok(senv)} code={err_code(senv)}")
    if env_ok(senv):
        penv = C.tool("desktop_press", {"combo": "return", "app": "Dictionary"},
                      app="Dictionary")
        mechs.append("desktop_press return (non-modifier)")
        detail.append(f"press return ok={env_ok(penv)} code={err_code(penv)}")
        if not env_ok(penv):
            ok2, _s, cenv3, _n = click_by_search(
                "Dictionary",
                lambda ns: (find_nodes(ns, name="Search", role="button") or [None])[0])
            mechs.append(f"fallback click Search button ok={ok2}")
            detail.append(f"Search button fallback ok={ok2}")
    time.sleep(0.8)
    v = snapshot("Dictionary", tries=2)
    verified = False
    ev = []
    for n in nodes_of(v):
        txt = node_text(n)
        if "resemble apples" in txt:
            verified = True
            ev.append(txt[:140])
            break
        if n.get("role") == "webarea" and (n.get("name") or "").lower() == "apple":
            ev.append(f"webarea name={n.get('name')!r}")
    if ev and any("resemble apples" in e for e in ev):
        verified = True
    detail.append(f"apple_verified={verified} evidence={ev[:2]} "
                  f"snapshot_ok={env_ok(v)}")
    cenv = close_app("Dictionary")
    detail.append(f"close_app ok={env_ok(cenv)}")
    return bool(verified), "; ".join(detail), mechs


def app_system_settings():
    mechs = ["desktop_launch + desktop_list_windows + desktop_snapshot "
             "(read-only; no clicks/changes)"]
    detail = []
    env = launch("System Settings")
    detail.append(f"launch ok={env_ok(env)}")
    snap = snapshot("System Settings", tries=6)
    detail.append(f"unscoped snapshot ok={env_ok(snap)} code={err_code(snap)}")
    _wenv, wins = windows_of("System Settings")
    detail.append(f"windows={len(wins)} titles={[w.get('title') for w in wins]}")
    if not env_ok(snap) and err_code(snap) == "AMBIGUOUS_TARGET" and wins:
        # v3 attempt1: 2 pre-existing windows made the unscoped snapshot
        # AMBIGUOUS_TARGET (v2 unscoped happened to succeed with 2 windows).
        # Finder-style fallback: window_id-scoped snapshot of first visible
        # window. The failed unscoped call stays in the recorded log/cost.
        visible = [w for w in wins if w.get("visible")] or wins
        wid = visible[0].get("id")
        mechs.append("fallback window_id-scoped snapshot (unscoped "
                     "AMBIGUOUS_TARGET with >1 window; Finder precedent)")
        snap = snapshot("System Settings", window_id=wid)
        detail.append(f"scoped snapshot window_id={wid} "
                      f"title={visible[0].get('title')!r} "
                      f"ok={env_ok(snap)} code={err_code(snap)}")
    nodes = nodes_of(snap)
    detail.append(f"snapshot nodes={len(nodes)}")
    cenv = close_app("System Settings")
    mechs.append("desktop_close_app graceful (read-only session in System "
                 "Settings; nothing changed)")
    detail.append(f"close_app ok={env_ok(cenv)} code={err_code(cenv)}")
    passed = len(wins) >= 1 and env_ok(snap)
    return bool(passed), "; ".join(detail), mechs


def walk_parents(node, parents=None, out=None):
    if out is None:
        out = []
    if isinstance(node, dict):
        out.append((node, list(parents or [])))
        for ch in node.get("children") or []:
            walk_parents(ch, (parents or []) + [node], out)
    return out


def app_reminders():
    mechs = []
    detail = []
    env = launch("Reminders")
    detail.append(f"launch ok={env_ok(env)}")
    # The Today smart-list button advertises only RightClick (no semantic
    # Click/SetFocus), so a direct click is POLICY_DENIED headless. Its
    # ancestor cell/treeitem in the sidebar outline advertises Click:
    # click the nearest clickable ancestor (the Today row).
    def find_today_with_ancestors(snap_env):
        pairs = walk_parents((snap_env.get("data") or {}).get("tree") or {})
        for node, parents in pairs:
            if node.get("role") == "button" and node.get("ref_id") \
                    and "today" in (node.get("name") or "").lower():
                return node, parents
        return None, []

    clicked = False
    today_name = None
    last_err = ""
    snap = snapshot("Reminders", tries=4)
    if env_ok(snap):
        tnode, parents = find_today_with_ancestors(snap)
        if tnode:
            today_name = tnode.get("name")
            detail.append(f"Today node={today_name!r} actions="
                          f"{tnode.get('available_actions')}")
            benv = click_ref(tnode["ref_id"], "Reminders")
            mechs.append("fresh snapshot + desktop_click Today button "
                         "(attempted first)")
            detail.append(f"direct Today button click ok={env_ok(benv)} "
                          f"code={err_code(benv)} "
                          f"message={err_message(benv)!r} "
                          f"{err_snippet(benv, 600) if not env_ok(benv) else ''}")
            clicked = env_ok(benv)
            if not clicked:
                anc = [p for p in reversed(parents)
                       if p.get("ref_id")
                       and "Click" in str(p.get("available_actions"))]
                detail.append(f"clickable ancestors="
                              f"{[(p.get('role'), p.get('ref_id')) for p in anc]}")
                if anc:
                    aenv = click_ref(anc[0]["ref_id"], "Reminders")
                    mechs.append(f"fallback desktop_click nearest clickable "
                                 f"ancestor ({anc[0].get('role')} "
                                 f"{anc[0]['ref_id']}, Today row cell)")
                    detail.append(f"ancestor click ok={env_ok(aenv)} "
                                  f"code={err_code(aenv)} "
                                  f"message={err_message(aenv)!r} "
                                  f"{err_snippet(aenv, 600) if not env_ok(aenv) else ''}")
                    clicked = env_ok(aenv)
                    last_err = err_snippet(aenv, 600) if not env_ok(aenv) else ""
                    if not env_ok(aenv):
                        REMINDERS_EXACT["value"] = {
                            "code": err_code(aenv),
                            "message": err_message(aenv)}
                    if not clicked and retry_disposition(aenv) == "safe":
                        snap2 = snapshot("Reminders", tries=2)
                        if env_ok(snap2):
                            tnode2, parents2 = find_today_with_ancestors(snap2)
                            anc2 = [p for p in reversed(parents2)
                                    if p.get("ref_id") and "Click" in str(
                                        p.get("available_actions"))]
                            if anc2:
                                aenv2 = click_ref(anc2[0]["ref_id"], "Reminders")
                                mechs.append("fresh-snapshot ancestor click retry")
                                detail.append(
                                    f"ancestor retry ok={env_ok(aenv2)} "
                                    f"code={err_code(aenv2)} "
                                    f"message={err_message(aenv2)!r}")
                                clicked = env_ok(aenv2)
        else:
            detail.append("no Today button in snapshot (if present clause)")
    else:
        detail.append(f"snapshot failed {err_snippet(snap, 250)}")
    time.sleep(0.4)
    v = snapshot("Reminders", tries=2)
    present_after = None
    for n in nodes_of(v):
        if n.get("role") == "button" and "today" in (n.get("name") or "").lower():
            present_after = n.get("name")
            break
    detail.append(f"verify snapshot ok={env_ok(v)} Today after={present_after!r} "
                  f"clicked={clicked} last_err={last_err}")
    cenv2 = close_app("Reminders")
    detail.append(f"close_app ok={env_ok(cenv2)}")
    passed = env_ok(v) and clicked
    return bool(passed), "; ".join(detail), mechs


APPS = [
    ("Calculator", app_calculator),
    ("TextEdit", app_textedit),
    ("Finder", app_finder),
    ("Safari", app_safari),
    ("Terminal", app_terminal),
    ("Calendar", app_calendar),
    ("Clock", app_clock),
    ("Dictionary", app_dictionary),
    ("System Settings", app_system_settings),
    ("Reminders", app_reminders),
]


# ------------------------------------------------------------ run plumbing
MICRO_DEFS = [
    ("(i) desktop_snapshot Calculator timeout_ms=15000 interactive_only=true",
     "desktop_snapshot"),
    ("(ii) desktop_click Calculator digit '7' by ref", "desktop_click"),
    ("(iii) desktop_press Return frontmost Calculator", "desktop_press"),
    ("(iv) desktop_set_value TextEdit text area by ref", "desktop_set_value"),
    ("(v) desktop_type 20 chars into TextEdit", "desktop_type"),
]


def restart_server(reason):
    QUIRKS.append(f"server restart #{RESTARTS['n'] + 1}: {reason}")
    try:
        C.stop()
    except Exception:  # noqa: BLE001
        pass
    RESTARTS["n"] += 1
    C.start()


def _store_result(key, passed, detail, wall_ms, calls, mechs, record):
    if record:
        RECORDED_APPS.append({
            "app": key, "name": key, "pass": bool(passed),
            "detail": str(detail)[:4000],
            "error": None if passed else str(detail)[:4000],
            "wall_ms": int(wall_ms),
            "calls": int(calls), "mechanisms": list(mechs or [])})
    else:
        WARMUP_RESULTS.append({
            "app": key, "name": key, "pass": bool(passed),
            "error": None if passed else str(detail)[:2000],
            "detail": str(detail)[:2000]})


def run_app_phase(key, fn, record):
    if key in PKILL_APPS:
        note = pkill_app(key)
        if note:
            QUIRKS.append(f"pre-app pkill {key}: {note}")
        time.sleep(0.5)
    CURRENT_APP["name"] = key
    start_seq = REC_SEQ["n"] if record else SEQ["n"]
    t0 = time.monotonic()
    mechs = []

    def _calls():
        return (REC_SEQ["n"] - start_seq) if record else (SEQ["n"] - start_seq)

    try:
        passed, detail, mechs = fn()
    except McpTimeout as e:
        wall = int((time.monotonic() - t0) * 1000)
        _store_result(key, False,
                      f"FAIL 45s per-call timeout: {e} | "
                      f"log_tail={CALL_LOG[-3:] if record else 'warmup-unrecorded'}",
                      wall, _calls(), mechs, record)
        CURRENT_APP["name"] = None
        if record:
            write_results()
        restart_server(f"{key} timeout ({PHASE['name']})")
        print(f"[{PHASE['name']}] {key}: FAIL timeout", flush=True)
        return
    except McpDead as e:
        wall = int((time.monotonic() - t0) * 1000)
        _store_result(key, False, f"FAIL server died/EOF: {e}",
                      wall, _calls(), mechs, record)
        CURRENT_APP["name"] = None
        if record:
            write_results()
        restart_server(f"{key} server death ({PHASE['name']})")
        print(f"[{PHASE['name']}] {key}: FAIL server death", flush=True)
        return
    except Exception:  # noqa: BLE001 - record honestly, keep going
        tb = traceback.format_exc()
        passed = False
        detail = f"FAIL exception: {tb[-1500:]}"
        if not C.alive():
            wall = int((time.monotonic() - t0) * 1000)
            _store_result(key, False, detail, wall, _calls(), mechs, record)
            CURRENT_APP["name"] = None
            if record:
                write_results()
            restart_server(f"{key} exception with dead server ({PHASE['name']})")
            print(f"[{PHASE['name']}] {key}: FAIL exception (dead server)",
                  flush=True)
            return
    wall = int((time.monotonic() - t0) * 1000)
    calls = _calls()
    _store_result(key, passed, detail, wall, calls, mechs, record)
    CURRENT_APP["name"] = None
    if key in PKILL_APPS:
        pkill_app(key)
    if record:
        write_results()
        print(f"[recorded] {key} pass={passed} wall_ms={wall} calls={calls}",
              flush=True)
    else:
        print(f"[warmup] {key} pass={passed}", flush=True)


def _median_of(tool):
    samples = PER_TOOL.get(tool) or []
    return round(statistics.median(samples), 1) if samples else None


def write_results():
    tool_latencies = {k: [round(s, 1) for s in v]
                      for k, v in PER_TOOL.items() if v}
    medians = {
        "snapshot": _median_of("desktop_snapshot"),
        "desktop_snapshot": _median_of("desktop_snapshot"),
        "click": _median_of("desktop_click"),
        "desktop_click": _median_of("desktop_click"),
        "launch": _median_of("desktop_launch"),
        "desktop_launch": _median_of("desktop_launch"),
        "press": _median_of("desktop_press"),
        "desktop_press": _median_of("desktop_press"),
        "set_value": _median_of("desktop_set_value"),
        "desktop_set_value": _median_of("desktop_set_value"),
        "type": _median_of("desktop_type"),
        "desktop_type": _median_of("desktop_type"),
        "quit": _median_of("desktop_close_app"),
        "desktop_close_app": _median_of("desktop_close_app"),
        "hover": _median_of("desktop_hover"),
        "desktop_hover": _median_of("desktop_hover"),
        "list_windows": _median_of("desktop_list_windows"),
        "desktop_list_windows": _median_of("desktop_list_windows"),
        "batch": _median_of("desktop_batch"),
        "desktop_batch": _median_of("desktop_batch"),
        "focus": _median_of("desktop_focus"),
        "desktop_focus": _median_of("desktop_focus"),
        "check": _median_of("desktop_check"),
        "desktop_check": _median_of("desktop_check"),
    }
    median_null_reasons = {}
    for _bucket, _tool in (
            ("snapshot", "desktop_snapshot"), ("click", "desktop_click"),
            ("launch", "desktop_launch"), ("press", "desktop_press"),
            ("set_value", "desktop_set_value"), ("type", "desktop_type"),
            ("quit", "desktop_close_app"), ("hover", "desktop_hover")):
        if not (PER_TOOL.get(_tool) or []):
            median_null_reasons[_bucket] = (
                f"null: no recorded {_tool} calls in recorded pass "
                f"(tools/list hover_available={'desktop_hover' in TOOL_NAMES})")
    totals = {
        "pass_count": sum(1 for a in RECORDED_APPS if a.get("pass")),
        "total": len(RECORDED_APPS),
        "total_wall_ms": sum((a.get("wall_ms") or 0) for a in RECORDED_APPS),
        "total_calls": REC_SEQ["n"],
        "outliers_count": len(OUTLIERS),
        "outliers_unexplained": sum(
            1 for o in OUTLIERS if o.get("cause") == "other"),
        "server_restarts": RESTARTS["n"],
        "protocol_restarts": PROTOCOL_RESTARTS["n"],
    }
    _micro_keys = ["snapshot", "click", "press", "set_value", "type"]
    micro_by_op = {}
    for _i, _mk in enumerate(_micro_keys):
        if _i < len(MICRO_RESULTS):
            _m = MICRO_RESULTS[_i]
            micro_by_op[_mk] = {
                "reps": _m.get("reps_ms"), "reps_attempted": _m.get("reps_attempted"),
                "median_ms": _m.get("median_ms"), "min_ms": _m.get("min_ms"),
                "max_ms": _m.get("max_ms"), "tool": _m.get("tool"),
                "name": _m.get("name"), "ok_count": _m.get("ok_count"),
                "detail": _m.get("detail")}
        else:
            micro_by_op[_mk] = {"reps": [], "median_ms": None, "min_ms": None,
                                "max_ms": None, "reason": "micro segment did not produce this op"}
    workarounds = []
    for _c in CALL_LOG:
        if not _c.get("ok"):
            workarounds.append({
                "app": _c.get("app"), "tool": _c.get("tool"), "ms": _c.get("ms"),
                "error_code": _c.get("error_code"), "retry_disposition": _c.get("retry"),
                "args_summary": _c.get("args_summary"),
                "cost_ms": _c.get("ms"),
                "note": "failed/refused call cost = its recorded ms; see per-app mechanisms for the successful fallback route and its tool latencies in tool_latencies"})
    mechanisms_flat = []
    for _a in RECORDED_APPS:
        for _m in _a.get("mechanisms") or []:
            mechanisms_flat.append({"app": _a.get("app") or _a.get("name"), "mechanism": _m})
    tool_name_mapping = {
        "desktop_snapshot": "snapshot",
        "desktop_click": "click",
        "desktop_launch": "launch",
        "desktop_press": "press",
        "desktop_set_value": "set_value",
        "desktop_type": "type",
        "desktop_close_app": "quit",
        "desktop_hover": "hover",
        "desktop_list_windows": "list_windows",
        "desktop_batch": "batch (counted as its own tool; inner press/click costs inside batch elapsed_ms in detail)",
        "desktop_focus": "focus",
        "desktop_check": "check",
    }
    out = {
        "server": "agent-desktop",
        "binary": BIN,
        "version": SERVER_INFO.get("version") or "1.4.0",
        "version_verbatim": VERSION_VERBATIM["value"],
        "status_verbatim": STATUS_VERBATIM["value"],
        "status": STATUS_VERBATIM["value"],
        "permissions_verbatim": (STATUS_VERBATIM["value"] or {}).get("data", {}).get("permissions") if isinstance(STATUS_VERBATIM["value"], dict) else None,
        "protocol": "warmup+restart+recorded",
        "protocol_notes": [
            "ONE persistent `agent-desktop mcp` subprocess per pass (warmup, then restart, then recorded); MCP stdio tools/call only for recorded timings, no per-call CLI spawning.",
            "Snapshots: timeout_ms=15000 always; interactive_only=true where the prior proven driver used it (Calculator, micro i); full-tree snapshots retained where read-back verification needs non-interactive content (Dictionary webarea text, Terminal shell value, TextEdit fields).",
            "desktop_close_app graceful only, never force/headed; retries only when disposition.retry=='safe' (outliers and snapshot polling record disposition verbatim).",
            "Modifier chords to background apps refused by design (process_focus/background_chord): TextEdit cmd+n -> New Document button; Safari cmd+l avoided -> address-field set_value; Terminal ctrl+c refused -> batch press-return route. Hover headless POLICY_DENIED recorded as unsupported, Finder pass rests on snapshots.",
        ],
        "warmup_restart_confirmation": {
            "warmup_completed_apps": len(WARMUP_RESULTS),
            "warmup_pass_count": sum(1 for a in WARMUP_RESULTS if a.get("pass")),
            "restart_between_warmup_and_recorded": PROTOCOL_RESTARTS["n"] >= 1,
            "protocol_restarts": PROTOCOL_RESTARTS["n"],
            "server_restarts_total": RESTARTS["n"],
            "handshakes": list(HANDSHAKES),
        },
        "tool_name_mapping": tool_name_mapping,
        "median_null_reasons": median_null_reasons,
        "mechanisms": mechanisms_flat,
        "workarounds": workarounds,
        "micro_by_op": micro_by_op,
        "revision_note": ("V3 re-audit (fresh numbers, not copied from v2): adapted from verify-v2/bench_agentdesktop_v2.py; marker=AGENTDESKTOP_REVIEW2_MARKER; loadavg start/mid/end recorded; results to verify-v3/agentdesktop-results.json. Attempt1 (preserved as agentdesktop-results-attempt1-8of10.json) scored 8/10: System Settings unscoped snapshot AMBIGUOUS_TARGET with 2 pre-existing windows (probe-verified scoped snapshots ok for both windows); driver then patched with Finder-style window_id-scoped fallback for System Settings (failed unscoped call still recorded) and the whole protocol (warmup+restart+recorded+micro) re-run fresh for this JSON. V2 re-audit: copied from verify-final/bench_agentdesktop_final.py without editing original; "
                          "marker=AGENTDESKTOP_REVIEW2_MARKER; strict safe-only outlier retries with classification/retry_ms; "
                          "status/version captured verbatim at runtime. Prior rev3 note: micro launch activate removed; micro (v) desktop_focus prep. "
                          "(rev1 micro invalid: activate launch ok=False, "
                          "Calculator/TextEdit never started); micro (v) "
                          "desktop_type now does untimed desktop_focus "
                          "prep (rev2 type reps were POLICY_DENIED fast "
                          "fails: TypeText action appears only after "
                          "focus). Superseded: rev1 under "
                          "verify-final/superseded-run2/, rev2 under "
                          "verify-final/superseded-run3/."),
        "generated_at": now_iso(),
        "loadavg_samples": dict(LOADAVG),
        "loadavg": dict(LOADAVG),
        "phase": PHASE["name"],
        "server_info": dict(SERVER_INFO),
        "handshakes": list(HANDSHAKES),
        "tools": {
            "count": len(TOOL_NAMES),
            "names": list(TOOL_NAMES),
            "hover_available": "desktop_hover" in TOOL_NAMES,
            "press_available": "desktop_press" in TOOL_NAMES,
            "batch_available": "desktop_batch" in TOOL_NAMES,
            "set_value_available": "desktop_set_value" in TOOL_NAMES,
        },
        "warmup_notes": list(WARMUP_RESULTS),
        "apps": list(RECORDED_APPS),
        "totals": totals,
        "tool_latencies": tool_latencies,
        "medians": medians,
        "micro": list(MICRO_RESULTS),
        "micro_note": ("Micro medians excluded from per-app walls and "
                       "from recorded tool_latencies (RECORDING off "
                       "during micro)."),
        "outliers": list(OUTLIERS),
        "reminders_exact_error": REMINDERS_EXACT["value"],
        "call_log_recorded": list(CALL_LOG),
        "quirks": list(QUIRKS),
        "start_pkill_notes": list(START_PKILL_NOTES),
        "textedit_marker": TEXTEDIT_MARKER,
        "terminal_text": TERMINAL_TEXT,
        "server_shutdown": dict(SHUTDOWN_INFO),
    }
    tmp = RESULTS_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    os.replace(tmp, RESULTS_PATH)
    return out


# ------------------------------------------------------------------- micro
def _timed_tool(name, args, app=None):
    t0 = time.monotonic()
    try:
        env = C.tool(name, args, app=app)
        if isinstance(env, dict) and env.get("_ms") is not None:
            return env, float(env["_ms"]), None
        return env, round((time.monotonic() - t0) * 1000.0, 1), None
    except Exception as e:  # noqa: BLE001
        return None, round((time.monotonic() - t0) * 1000.0, 1), \
            f"{type(e).__name__}: {e}"


def _micro_entry(idx, reps, ok_count, detail):
    name, tool = MICRO_DEFS[idx]
    vals = [r for r in reps if isinstance(r, (int, float))]
    med = round(statistics.median(vals), 1) if vals else None
    MICRO_RESULTS.append({
        "name": name, "tool": tool,
        "median_ms": med, "median": med,
        "min_ms": round(min(vals), 1) if vals else None,
        "max_ms": round(max(vals), 1) if vals else None,
        "reps_ms": [round(r, 1) for r in vals],
        "reps_attempted": len(reps),
        "ok_count": ok_count,
        "detail": detail})


def _find_button(env, label):
    for n in nodes_of(env or {}):
        if n.get("role") == "button" and (n.get("name") or "") == label \
                and n.get("ref_id"):
            return n
    return None


def _editable_fields(env):
    return [n for n in nodes_of(env or {}) if n.get("ref_id")
            and n.get("role") in ("textfield", "textarea", "text")
            and ("TypeText" in str(n.get("available_actions"))
                 or "SetValue" in str(n.get("available_actions")))]


def _textedit_doc_field():
    """Ensure a TextEdit document; return (field_node_or_None, note)."""
    snap = snapshot("TextEdit", tries=5)
    if not env_ok(snap):
        return None, f"snapshot failed {err_snippet(snap, 200)}"
    fields = _editable_fields(snap)
    if fields:
        return fields[0], "already in a document window"
    nb = find_nodes(nodes_of(snap), name="New Document", role="button")
    if nb:
        cenv = click_ref(nb[0]["ref_id"], "TextEdit")
        time.sleep(0.8)
        snap2 = snapshot("TextEdit", tries=5)
        fields2 = _editable_fields(snap2)
        return (fields2[0] if fields2 else None), \
            f"clicked New Document ok={env_ok(cenv)}"
    return None, "no editable field and no New Document button"


def run_micro():
    pkill_app("Calculator")
    pkill_app("TextEdit")
    time.sleep(0.8)
    CURRENT_APP["name"] = "Calculator(micro)"
    # Setup: Calculator frontmost for (i)-(iii).
    setup = ""
    try:
        lenv = C.tool("desktop_launch",
                      {"app": "Calculator"},
                      app="Calculator")
        setup = f"launch ok={env_ok(lenv)}"
        time.sleep(0.8)
    except Exception as e:  # noqa: BLE001
        setup = f"launch exception {type(e).__name__}: {e}"
    # (i) snapshot x7: timeout_ms 15000, interactive_only true.
    reps, oks, d1 = [], 0, setup
    for _ in range(7):
        env, ms, err = _timed_tool(
            "desktop_snapshot",
            {"app": "Calculator", "timeout_ms": 15000,
             "interactive_only": True},
            app="Calculator")
        reps.append(ms)
        oks += 1 if (env is not None and env_ok(env)) else 0
        if err:
            d1 += f"; snapshot rep error {err}"
    _micro_entry(0, reps, oks,
                 "7 reps desktop_snapshot on Calculator with "
                 "timeout_ms=15000 interactive_only=true; " + d1)
    # (ii) click digit '7' by ref x7 (fresh snapshot per rep for the ref).
    reps, oks, d2 = [], 0, ""
    for _ in range(7):
        try:
            snap = snapshot("Calculator", interactive_only=True)
            node = _find_button(snap, "7")
            if not node:
                cands = [n for n in nodes_of(snap)
                         if n.get("role") == "button"
                         and (n.get("name") or "").isdigit()
                         and n.get("ref_id")]
                node = cands[0] if cands else None
            if not node:
                reps.append(None)
                d2 += "no digit ref found; "
                continue
            env, ms, err = _timed_tool("desktop_click",
                                       {"ref_id": node["ref_id"]},
                                       app="Calculator")
            reps.append(ms)
            oks += 1 if (env is not None and env_ok(env)) else 0
            if err:
                d2 += f"click rep error {err}; "
        except Exception as e:  # noqa: BLE001
            reps.append(None)
            d2 += f"rep exception {type(e).__name__}: {e}; "
        time.sleep(0.15)
    _micro_entry(1, reps, oks,
                 "7 reps desktop_click on Calculator digit '7' by ref "
                 "(fresh snapshot per rep to obtain the ref); " + d2)
    # (iii) press Return frontmost x7 (no app arg; Calculator frontmost).
    reps, oks, d3 = [], 0, ""
    mode = "frontmost (no app arg)"
    pargs = {"combo": "return"}
    for i in range(7):
        env, ms, err = _timed_tool("desktop_press", dict(pargs),
                                   app="Calculator")
        reps.append(ms)
        good = env is not None and env_ok(env)
        oks += 1 if good else 0
        if i == 0 and not good and mode.startswith("frontmost"):
            mode = "app-targeted (frontmost no-app press failed on rep 1)"
            d3 = (f"rep1 frontmost failed code="
                  f"{err_code(env) if env else err} message="
                  f"{err_message(env) if env else err!r}; remaining reps "
                  f"used app=Calculator; ")
            pargs = {"combo": "return", "app": "Calculator"}
        time.sleep(0.15)
    _micro_entry(2, reps, oks,
                 f"7 reps desktop_press Return; mode={mode}; " + d3)
    try:
        close_app("Calculator")
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.5)
    pkill_app("Calculator")
    CURRENT_APP["name"] = "TextEdit(micro)"
    try:
        C.tool("desktop_launch", {"app": "TextEdit"},
               app="TextEdit")
        time.sleep(0.8)
    except Exception:  # noqa: BLE001
        pass
    # (iv) set_value on TextEdit text area by ref x7.
    reps, oks, d4 = [], 0, ""
    for _ in range(7):
        try:
            fnode, fd = _textedit_doc_field()
            d4 = fd
            if not fnode:
                reps.append(None)
                continue
            env, ms, err = _timed_tool(
                "desktop_set_value",
                {"ref_id": fnode["ref_id"], "value": "micro-set-value"},
                app="TextEdit")
            reps.append(ms)
            oks += 1 if (env is not None and env_ok(env)) else 0
            if err:
                d4 += f"; set_value rep error {err}"
        except Exception as e:  # noqa: BLE001
            reps.append(None)
            d4 += f"; rep exception {type(e).__name__}: {e}"
        time.sleep(0.15)
    _micro_entry(3, reps, oks,
                 "7 reps desktop_set_value on TextEdit text area by ref "
                 "(fresh snapshot per rep); doc: " + d4)
    # (v) type 20 chars into TextEdit x7. Headless desktop_type needs the
    # field's TypeText action, which appears only after desktop_focus on
    # the ref (probe: unfocused type -> POLICY_DENIED supported_action;
    # focused type -> ok, value verified). Focus+snapshot are untimed
    # prep; only the desktop_type call is timed.
    text20 = "0123456789abcdefghij"
    reps, oks, d5 = [], 0, f"text={text20!r} len={len(text20)}; "
    for _ in range(7):
        try:
            fnode, fd = _textedit_doc_field()
            if not fnode:
                reps.append(None)
                d5 += f"no field ({fd}); "
                continue
            try:
                C.tool("desktop_focus", {"ref_id": fnode["ref_id"]},
                       app="TextEdit")
            except Exception:  # noqa: BLE001 - prep only, type rep decides
                pass
            time.sleep(0.2)
            snap = snapshot("TextEdit", tries=3)
            tfields = [n for n in _editable_fields(snap)
                       if "TypeText" in str(n.get("available_actions"))]
            target = tfields[0] if tfields else fnode
            env, ms, err = _timed_tool(
                "desktop_type",
                {"ref_id": target["ref_id"], "text": text20},
                app="TextEdit")
            reps.append(ms)
            oks += 1 if (env is not None and env_ok(env)) else 0
            if err:
                d5 += f"type rep error {err}; "
            elif env is not None and not env_ok(env):
                d5 += (f"type failed code={err_code(env)} "
                       f"message={err_message(env)!r}; ")
        except Exception as e:  # noqa: BLE001
            reps.append(None)
            d5 += f"rep exception {type(e).__name__}: {e}; "
        time.sleep(0.15)
    _micro_entry(4, reps, oks,
                 "7 reps desktop_type 20 chars into TextEdit by ref "
                 "(fresh snapshot per rep); " + d5)
    # Cleanup TextEdit (graceful close; discard dialog if present).
    try:
        close_app("TextEdit")
        time.sleep(0.8)
        try:
            after = snapshot("TextEdit", tries=1)
            if env_ok(after):
                dlg = [n for n in nodes_of(after)
                       if n.get("role") == "button"
                       and (n.get("name") or "").lower()
                       in ("don't save", "dont save", "delete", "discard")]
                if dlg:
                    click_ref(dlg[0]["ref_id"], "TextEdit")
                    time.sleep(0.5)
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass
    pkill_app("TextEdit")
    pkill_app("Calculator")
    CURRENT_APP["name"] = None


# --------------------------------------------------------------------- main
def _capture_status_version():
    try:
        r = subprocess.run([BIN, "status"], capture_output=True, text=True, timeout=20)
        txt = (r.stdout or "").strip()
        try:
            STATUS_VERBATIM["value"] = json.loads(txt) if txt else {"raw": txt, "stderr": r.stderr}
        except Exception:
            STATUS_VERBATIM["value"] = {"raw": txt[:2000], "stderr": (r.stderr or "")[:500], "returncode": r.returncode}
    except Exception as e:
        STATUS_VERBATIM["value"] = {"error": f"{type(e).__name__}: {e}"}
    try:
        r = subprocess.run([BIN, "--version"], capture_output=True, text=True, timeout=20)
        VERSION_VERBATIM["value"] = ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        VERSION_VERBATIM["value"] = f"{type(e).__name__}: {e}"


def main():
    t_start = time.monotonic()
    capture_loadavg("start")
    _capture_status_version()
    START_PKILL_NOTES.extend(pkill_all_start())
    for n in START_PKILL_NOTES:
        QUIRKS.append(f"start {n}")
    time.sleep(1.0)
    # 1) WARM-UP PASS (unrecorded): fresh server, failures to notes only.
    PHASE["name"] = "warmup"
    RECORDING["on"] = False
    C.start()
    for key, fn in APPS:
        run_app_phase(key, fn, record=False)
    # 2) RESTART server fresh.
    PROTOCOL_RESTARTS["n"] += 1
    restart_server("protocol restart between warmup and recorded pass")
    capture_loadavg("mid")
    for n in pkill_all_start():
        QUIRKS.append(f"recorded-pass start {n}")
    time.sleep(1.0)
    # 3) RECORDED PASS (timed; per-tool latencies recorded here only).
    PHASE["name"] = "recorded"
    RECORDING["on"] = True
    for key, fn in APPS:
        run_app_phase(key, fn, record=True)
    RECORDING["on"] = False
    # 4) MICRO-MEDIANS (excluded from per-app walls / recorded latencies).
    PHASE["name"] = "micro"
    try:
        run_micro()
    except Exception:  # noqa: BLE001
        QUIRKS.append(f"micro outer exception: {traceback.format_exc()[-1200:]}")
        while len(MICRO_RESULTS) < 5:
            idx = len(MICRO_RESULTS)
            nm, tl = MICRO_DEFS[idx]
            MICRO_RESULTS.append({
                "name": nm, "tool": tl, "median_ms": None, "median": None,
                "min_ms": None, "max_ms": None, "reps_ms": [],
                "reps_attempted": 0, "ok_count": 0,
                "detail": "micro segment did not run (see quirks)"})
    write_results()
    # 5) Shutdown + final cleanup (pkill list only).
    own_pid = C.pid
    own_alive_before = C.alive()
    try:
        C.stop()
    except Exception:  # noqa: BLE001
        pass
    SHUTDOWN_INFO.update({
        "own_pid": own_pid, "alive_before_stop": own_alive_before,
        "alive_after_stop": C.alive(),
        "stderr_tail": C.stderr_lines[-5:] if C.stderr_lines else [],
        "elapsed_s": round(time.monotonic() - t_start, 1)})
    for app in PKILL_APPS:
        pkill_app(app)
    capture_loadavg("end")
    final = write_results()
    totals = final["totals"]
    medians = final["medians"]
    print(f"PASS {totals['pass_count']}/10 "
          f"total_wall_ms={totals['total_wall_ms']} "
          f"total_calls={totals['total_calls']} "
          f"restarts={totals['server_restarts']}")
    for a in RECORDED_APPS:
        print(f"  {a['name']}: pass={a['pass']} wall_ms={a['wall_ms']} "
              f"calls={a['calls']}")
    print(f"medians snapshot={medians.get('desktop_snapshot')} "
          f"click={medians.get('desktop_click')} "
          f"launch={medians.get('desktop_launch')} "
          f"press={medians.get('desktop_press')} "
          f"set_value={medians.get('desktop_set_value')} "
          f"type={medians.get('desktop_type')}")
    for m in MICRO_RESULTS:
        print(f"micro {m['tool']}: median_ms={m.get('median_ms')} "
              f"min_ms={m.get('min_ms')} max_ms={m.get('max_ms')} "
              f"reps_ms={m.get('reps_ms')}")
    print(f"outliers count={totals['outliers_count']} "
          f"unexplained={totals['outliers_unexplained']}")
    if REMINDERS_EXACT["value"]:
        print(f"Reminders exact error: {REMINDERS_EXACT['value']}")
    print(f"loadavg={LOADAVG}")
    print(f"results={RESULTS_PATH}")
    print(f"driver={os.path.abspath(__file__)}")


if __name__ == "__main__":
    main()
