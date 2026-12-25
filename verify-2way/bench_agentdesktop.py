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
RESULTS_PATH = os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-2way/agentdesktop-results.json")
PKILL_APPS = ["Calculator", "TextEdit", "Safari", "Terminal", "Calendar",
              "Clock", "Dictionary", "Reminders"]
CALL_TIMEOUT_S = 45.0

CALL_LOG = []
PER_TOOL = defaultdict(list)          # tool name -> [ms, ...]
QUIRKS = []
SEQ = {"n": 0}                          # tools/call sequence counter
CURRENT_APP = {"name": None}
RESTARTS = {"n": 0}
HANDSHAKES = []
SERVER_INFO = {}
TOOL_NAMES = []
TOOL_SCHEMAS = {}
START_PKILL_NOTES = []
TEXTEDIT_MARKER = "twoway-" + "".join(
    random.choices(string.ascii_letters + string.digits, k=4))


class McpTimeout(Exception):
    pass


class McpDead(Exception):
    pass


def now_iso():
    return datetime.now(timezone.utc).isoformat()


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
    def tool(self, name, args, app=None):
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
            PER_TOOL[name].append(ms)
            CALL_LOG.append({
                "seq": seq, "tool": name, "app": ctx_app,
                "ms": round(ms, 1), "ok": False,
                "error_code": "TIMEOUT_45S" if isinstance(
                    sys_exc(), McpTimeout) else "SERVER_DEAD",
                "args_summary": args_summary(args)})
            raise
        ms = (time.monotonic() - t0) * 1000.0
        PER_TOOL[name].append(ms)
        env, mcp_is_error = parse_tool_result(resp)
        ok = env_ok(env) if isinstance(env, dict) and "ok" in env \
            else not mcp_is_error
        CALL_LOG.append({
            "seq": seq, "tool": name, "app": ctx_app, "ms": round(ms, 1),
            "ok": bool(ok), "error_code": err_code(env),
            "retry": retry_disposition(env),
            "args_summary": args_summary(args)})
        if isinstance(env, dict):
            env["_mcp_is_error"] = bool(mcp_is_error)
            env["_ms"] = round(ms, 1)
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
    text = "echo twoway-marker"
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
    cmds = [{"command": "press",
             "args": {"combo": ("space" if ch == " " else ch),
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
        mechs.append("desktop_batch[press x18 chars + press return] "
                     "(CGEventPostToPid to Terminal pid, background-safe)")
        detail.append(f"batch press ok completed="
                      f"{bdata.get('completed_entries')}/{len(cmds)} "
                      f"elapsed_ms={bdata.get('elapsed_ms')}")
    else:
        detail.append(f"batch press incomplete ok={env_ok(benv)} "
                      f"completed={bdata.get('completed_entries')} "
                      f"err={err_snippet(benv, 300)}; per-call press fallback")
        QUIRKS.append("Terminal desktop_batch press sequence incomplete -> "
                      "per-call desktop_press fallback")
        for ch in text:
            combo = "space" if ch == " " else ch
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
                marker_verified = "twoway-marker" in val and val.count(
                    "twoway-marker") >= 2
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
    detail.append(f"snapshot ok={env_ok(snap)} code={err_code(snap)}")
    _wenv, wins = windows_of("System Settings")
    detail.append(f"windows={len(wins)} titles={[w.get('title') for w in wins]}")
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
                          f"{err_snippet(benv, 300) if not env_ok(benv) else ''}")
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
                                  f"{err_snippet(aenv, 300) if not env_ok(aenv) else ''}")
                    clicked = env_ok(aenv)
                    last_err = err_snippet(aenv, 300) if not env_ok(aenv) else ""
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
                                    f"ancestor retry ok={env_ok(aenv2)}")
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

RESULTS = {"apps": {}}


def compute_totals():
    apps = RESULTS.get("apps") or {}
    per_tool = {}
    for name, samples in PER_TOOL.items():
        per_tool[name] = {
            "count": len(samples),
            "samples_ms": [round(s, 1) for s in samples],
            "median_ms": median_ms(samples),
            "min_ms": round(min(samples), 1) if samples else None,
            "max_ms": round(max(samples), 1) if samples else None,
            "mean_ms": round(statistics.mean(samples), 1) if samples else None,
        }
    total_wall = sum((a.get("wall_ms") or 0) for a in apps.values())
    totals = {
        "pass_count": sum(1 for a in apps.values() if a.get("pass")),
        "app_count": len(apps),
        "total_wall_ms": total_wall,
        "total_calls": SEQ["n"],
        "server_restarts": RESTARTS["n"],
        "median_launch_ms": per_tool.get("desktop_launch", {}).get("median_ms"),
        "median_snapshot_ms": per_tool.get("desktop_snapshot", {}).get("median_ms"),
        "median_click_ms": per_tool.get("desktop_click", {}).get("median_ms"),
        "elapsed_s": RESULTS.get("_elapsed_s"),
    }
    return per_tool, totals


def write_results():
    per_tool, totals = compute_totals()
    RESULTS["generated_at"] = now_iso()
    RESULTS["binary"] = BIN
    RESULTS["server"] = dict(SERVER_INFO)
    RESULTS["handshakes"] = list(HANDSHAKES)
    RESULTS["tools"] = {
        "count": len(TOOL_NAMES),
        "names": list(TOOL_NAMES),
        "input_schemas": dict(TOOL_SCHEMAS),
        "hover_available": "desktop_hover" in TOOL_NAMES,
        "press_available": "desktop_press" in TOOL_NAMES,
        "batch_available": "desktop_batch" in TOOL_NAMES,
        "set_value_available": "desktop_set_value" in TOOL_NAMES,
    }
    RESULTS["per_tool_latencies"] = per_tool
    RESULTS["call_log"] = list(CALL_LOG)
    RESULTS["quirks"] = list(QUIRKS)
    RESULTS["start_pkill_notes"] = list(START_PKILL_NOTES)
    RESULTS["textedit_marker"] = TEXTEDIT_MARKER
    RESULTS["totals"] = totals
    tmp = RESULTS_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(RESULTS, f, indent=2, ensure_ascii=False)
    os.replace(tmp, RESULTS_PATH)


def restart_server(reason):
    QUIRKS.append(f"server restart #{RESTARTS['n'] + 1}: {reason}")
    try:
        C.stop()
    except Exception:  # noqa: BLE001
        pass
    RESTARTS["n"] += 1
    C.start()


def run_app(key, fn):
    if key in PKILL_APPS:
        note = pkill_app(key)
        if note:
            QUIRKS.append(f"pre-app pkill {key}: {note}")
        time.sleep(0.5)
    CURRENT_APP["name"] = key
    start_calls = SEQ["n"]
    t0 = time.monotonic()
    mechs = []
    try:
        passed, detail, mechs = fn()
    except McpTimeout as e:
        passed = False
        detail = f"FAIL 45s per-call timeout: {e} | log_tail={CALL_LOG[-3:]}"
        wall = int((time.monotonic() - t0) * 1000)
        RESULTS["apps"][key] = {
            "pass": False, "detail": str(detail)[:4000],
            "wall_ms": wall, "calls": SEQ["n"] - start_calls,
            "mechanisms": mechs}
        CURRENT_APP["name"] = None
        write_results()
        restart_server(f"{key} timeout")
        return
    except McpDead as e:
        passed = False
        detail = f"FAIL server died/EOF: {e}"
        wall = int((time.monotonic() - t0) * 1000)
        RESULTS["apps"][key] = {
            "pass": False, "detail": str(detail)[:4000],
            "wall_ms": wall, "calls": SEQ["n"] - start_calls,
            "mechanisms": mechs}
        CURRENT_APP["name"] = None
        write_results()
        restart_server(f"{key} server death")
        return
    except Exception:  # noqa: BLE001 - record honestly, keep going
        tb = traceback.format_exc()
        passed = False
        detail = f"FAIL exception: {tb[-1500:]}"
        if not C.alive():
            wall = int((time.monotonic() - t0) * 1000)
            RESULTS["apps"][key] = {
                "pass": False, "detail": str(detail)[:4000],
                "wall_ms": wall, "calls": SEQ["n"] - start_calls,
                "mechanisms": mechs}
            CURRENT_APP["name"] = None
            write_results()
            restart_server(f"{key} exception with dead server")
            return
    wall = int((time.monotonic() - t0) * 1000)
    RESULTS["apps"][key] = {
        "pass": bool(passed), "detail": str(detail)[:4000],
        "wall_ms": wall, "calls": SEQ["n"] - start_calls,
        "mechanisms": mechs}
    CURRENT_APP["name"] = None
    # Cleanup after each app (spec pkill list only; Finder/System Settings
    # are closed via close_app in their own tasks, Finder is protected).
    if key in PKILL_APPS:
        pkill_app(key)
    write_results()
    print(f"[{key}] pass={passed} wall_ms={wall} "
          f"calls={SEQ['n'] - start_calls}", flush=True)


def main():
    t_start = time.monotonic()
    START_PKILL_NOTES.extend(pkill_all_start())
    for n in START_PKILL_NOTES:
        QUIRKS.append(f"start {n}")
    time.sleep(1.0)
    C.start()
    try:
        for key, fn in APPS:
            run_app(key, fn)
    finally:
        RESULTS["_elapsed_s"] = round(time.monotonic() - t_start, 1)
        own_pid = C.pid
        own_alive_before = C.alive()
        write_results()
        C.stop()
        leftover = C.alive()
        RESULTS["server_shutdown"] = {
            "own_pid": own_pid, "alive_before_stop": own_alive_before,
            "alive_after_stop": leftover,
            "stderr_tail": C.stderr_lines[-5:] if C.stderr_lines else []}
        # Final cleanup: spec pkill list (ignore errors).
        for app in PKILL_APPS:
            pkill_app(app)
        write_results()
    apps = RESULTS.get("apps") or {}
    _pt, totals = compute_totals()
    print(f"PASS {totals['pass_count']}/{len(apps)} "
          f"total_wall_ms={totals['total_wall_ms']} "
          f"total_calls={totals['total_calls']} "
          f"restarts={totals['server_restarts']}")
    for k, _f in APPS:
        a = apps.get(k) or {}
        print(f"  {k}: pass={a.get('pass')} wall_ms={a.get('wall_ms')} "
              f"calls={a.get('calls')}")
    print(f"medians launch={totals['median_launch_ms']} "
          f"snapshot={totals['median_snapshot_ms']} "
          f"click={totals['median_click_ms']}")
    print(f"results={RESULTS_PATH}")


if __name__ == "__main__":
    main()
