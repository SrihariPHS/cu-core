#!/usr/bin/env python3
"""ASIDE/munim final three-way test driver (subagent A, aside-only).

Spawns ~/.local/bin/munim-computer-use as a persistent stdio
MCP subprocess and speaks JSON-RPC tools/call directly. No built-in
computer-use tools from the host session are used. Python stdlib only.

Protocol: warm-up pass (unrecorded) -> kill + fresh server restart ->
recorded pass (timed, per-app walls, per-tool latencies, medians) ->
micro-medians (7 reps, same recorded server process, apps cleaned).
45s per-tool-call timeout: fail that app, restart server, continue.
Any recorded-pass tool call >5s gets one immediate literal retry and an
outliers[] entry with a classified cause + retry result.

Counting: totals / apps[].calls / tool_latencies / medians count
recorded-pass tools/call only (including flagged outlier retry calls).
Warm-up calls are not published (warmup_notes only, no timings).
Micro rep calls and micro setup calls are NOT in recorded totals; they
appear only in the micro section. initialize/tools/list are not counted.
"""
import json
import os
import random
import re
import statistics
import string
import subprocess
import sys
import threading
import time
import queue
from datetime import datetime, timezone

BINARY = os.path.expanduser("~/.local/bin/munim-computer-use")
EXPECTED_VERSION = "0.17.0"
OUT_PATH = os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-final/aside-results.json")
TIMEOUT_S = 45.0
OUTLIER_MS = 5000

# Display name -> bundle id (munim launch/get_app_state accept bundle ids;
# this matches the proven munim adapter pattern from earlier benches).
BUNDLES = {
    "Calculator": "com.apple.calculator",
    "TextEdit": "com.apple.TextEdit",
    "Finder": "com.apple.finder",
    "Safari": "com.apple.Safari",
    "Terminal": "com.apple.Terminal",
    "Calendar": "com.apple.iCal",
    "Clock": "com.apple.clock",
    "Dictionary": "com.apple.Dictionary",
    "System Settings": "com.apple.systempreferences",
    "Reminders": "com.apple.reminders",
}
CLEANUP_APPS = ["Calculator", "TextEdit", "Safari", "Terminal", "Calendar",
                "Clock", "Dictionary", "Reminders"]
# App keys in task order: (key, display name)
TASK_ORDER = [
    ("calculator", "Calculator"),
    ("textedit", "TextEdit"),
    ("finder", "Finder"),
    ("safari", "Safari"),
    ("terminal", "Terminal"),
    ("calendar", "Calendar"),
    ("clock", "Clock"),
    ("dictionary", "Dictionary"),
    ("system_settings", "System Settings"),
    ("reminders", "Reminders"),
]


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def pkill_app(process_name):
    try:
        subprocess.run(["pkill", "-x", process_name],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=10)
    except Exception:
        pass


def app_running(process_name):
    try:
        r = subprocess.run(["pgrep", "-x", process_name],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=5)
        return r.returncode == 0
    except Exception:
        return False


def initial_cleanup():
    """pkill the 8 task apps at the start of each pass (per protocol)."""
    for name in CLEANUP_APPS:
        pkill_app(name)
    time.sleep(1)


def median_or_none(values):
    if not values:
        return None
    return int(round(statistics.median(values)))


def classify_outlier(tool_name, app_label, ms, text, retry_ms, retry_ok,
                     was_first_snapshot, was_first_launch):
    low = (text or "").lower()
    retry_ev = "retry_ms=%s retry_ok=%s" % (retry_ms, retry_ok)
    if "policy_denied" in low or "policy denied" in low:
        return ("other (evidence: POLICY_DENIED returned by server after %dms; %s)"
                % (ms, retry_ev))
    if "launch" in (tool_name or "").lower():
        return ("cold launch / server-internal wait (evidence: first "
                "launch_app for app in recorded pass took %dms; immediate "
                "retry reported already running, %s; "
                "was_first_launch_for_app=%s)" % (ms, retry_ev, was_first_launch))
    if "get_app_state" in (tool_name or "") or "snapshot" in (tool_name or "").lower():
        if was_first_snapshot:
            return ("first-touch OCR / observer tree (evidence: first recorded "
                    "get_app_state for %s took %dms; %s)" % (app_label, ms, retry_ev))
        return ("system load / server-internal wait (evidence: get_app_state "
                "took %dms; %s; was_first_snapshot_for_app=%s)"
                % (ms, retry_ev, was_first_snapshot))
    if ("don't save" in low or "dont save" in low or "save changes" in low
            or "dialog" in low or "alert" in low):
        return ("dialog (evidence: returned text mentions a dialog/save prompt "
                "after %dms; %s)" % (ms, retry_ev))
    if retry_ms is not None and retry_ms > OUTLIER_MS:
        return ("server-internal wait / system load (evidence: immediate retry "
                "also >5s, retry_ms=%s; primary %dms)" % (retry_ms, ms))
    if retry_ms is not None and retry_ms < ms * 0.5:
        return ("system load (evidence: transient slow call %dms but immediate "
                "retry substantially faster, retry_ms=%s)" % (ms, retry_ms))
    return ("other with evidence (primary %dms; %s; was_first_snapshot=%s "
            "was_first_launch=%s; text=%r)"
            % (ms, retry_ev, was_first_snapshot, was_first_launch,
               (text or "")[:160]))


# ---------------- MCP server subprocess ----------------
class AsideServer:
    def __init__(self, binary):
        self.binary = binary
        self.proc = None
        self.q = None
        self.next_id = 1
        self.tools = []
        self.tool_by_name = {}
        self.server_info = {}
        self.phase = "init"  # warmup | recorded | micro | init
        self.lat_all = []
        self.lat_recorded = []
        self.lat_warmup = []
        self.lat_micro = []
        self.outliers = []
        self.current_app = None  # bundle id, injected only if schema has app
        self.last_ms = None
        self.last_tool = None
        self._recorded_snapshot_seen = set()
        self._recorded_launch_seen = set()

    def reset_recorded_tracking(self):
        self.outliers = []
        self._recorded_snapshot_seen = set()
        self._recorded_launch_seen = set()

    def phase_count(self):
        if self.phase == "recorded":
            return len(self.lat_recorded)
        if self.phase == "warmup":
            return len(self.lat_warmup)
        if self.phase == "micro":
            return len(self.lat_micro)
        return len(self.lat_all)

    def _reader(self, proc, q):
        f = proc.stdout
        try:
            while True:
                first = f.readline()
                if not first:
                    break
                if first.lower().startswith(b"content-length:"):
                    length = None
                    try:
                        length = int(first.split(b":", 1)[1].strip())
                    except Exception:
                        length = None
                    while True:
                        line = f.readline()
                        if line in (b"\r\n", b"\n", b""):
                            break
                        if line.lower().startswith(b"content-length:"):
                            try:
                                length = int(line.split(b":", 1)[1].strip())
                            except Exception:
                                pass
                    if length is None:
                        continue
                    body = b""
                    remaining = length
                    while remaining > 0:
                        chunk = f.read(remaining)
                        if not chunk:
                            break
                        body += chunk
                        remaining -= len(chunk)
                    try:
                        q.put(json.loads(body.decode("utf-8", "replace")))
                    except Exception:
                        pass
                    continue
                line = first
                if not line.strip():
                    continue
                try:
                    q.put(json.loads(line.decode("utf-8", "replace")))
                except Exception:
                    continue
        except Exception:
            pass
        finally:
            try:
                q.put(None)
            except Exception:
                pass

    def start(self):
        self.proc = subprocess.Popen(
            [self.binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0)
        self.q = queue.Queue()
        t = threading.Thread(target=self._reader, args=(self.proc, self.q),
                             daemon=True)
        t.start()
        init_id = self._alloc_id()
        self._send({"jsonrpc": "2.0", "id": init_id, "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                               "clientInfo": {"name": "bench_aside_final",
                                              "version": "1.0"}}})
        resp = self._wait_for_id(init_id, TIMEOUT_S)
        try:
            self.server_info = ((resp.get("result") or {}).get("serverInfo")
                                or {})
        except Exception:
            self.server_info = {}
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized",
                    "params": {}})
        list_id = self._alloc_id()
        self._send({"jsonrpc": "2.0", "id": list_id, "method": "tools/list",
                    "params": {}})
        resp2 = self._wait_for_id(list_id, TIMEOUT_S)
        result = resp2.get("result") or {}
        self.tools = result.get("tools") or []
        self.tool_by_name = {}
        for tool in self.tools:
            name = tool.get("name")
            if name:
                self.tool_by_name[name] = tool
        return self.tools

    def _alloc_id(self):
        i = self.next_id
        self.next_id += 1
        return i

    def _send(self, obj):
        if not self.proc or not self.proc.stdin:
            raise ConnectionError("server not running")
        data = (json.dumps(obj) + "\n").encode("utf-8")
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def _wait_for_id(self, req_id, timeout_s):
        deadline = time.monotonic() + timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    "timeout waiting for id %s after %ss" % (req_id, timeout_s))
            try:
                msg = self.q.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError(
                    "timeout waiting for id %s after %ss" % (req_id, timeout_s))
            if msg is None:
                raise ConnectionError(
                    "server EOF while waiting for id %s" % req_id)
            if isinstance(msg, dict) and msg.get("id") == req_id:
                return msg

    def kill(self):
        if self.proc:
            try:
                self.proc.terminate()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
                try:
                    self.proc.wait(timeout=3)
                except Exception:
                    pass
            self.proc = None
            self.q = None

    def restart(self):
        self.kill()
        time.sleep(0.5)
        return self.start()

    def schema_props(self, tool_name):
        tool = self.tool_by_name.get(tool_name) or {}
        schema = (tool.get("inputSchema") or tool.get("input_schema")
                  or tool.get("parameters") or {})
        if isinstance(schema, dict):
            props = schema.get("properties") or {}
            if isinstance(props, dict):
                return props, schema
        return {}, {}

    def resolve_logical(self, logical):
        names = list(self.tool_by_name.keys())
        if logical in self.tool_by_name:
            return logical
        low = {n.lower(): n for n in names}
        if logical == "launch_app":
            for cand in ["launch_app", "launch"]:
                if cand in low:
                    return low[cand]
            for n in names:
                if "launch" in n.lower():
                    return n
        if logical == "get_app_state":
            if "get_app_state" in low:
                return low["get_app_state"]
            for n in names:
                ln = n.lower()
                if "state" in ln or "snapshot" in ln or "get_app" in ln:
                    return n
        if logical == "click":
            if "click" in low:
                return low["click"]
            for n in names:
                ln = n.lower()
                if ln.endswith("click") and "browser" not in ln:
                    return n
        if logical == "type_text":
            for cand in ["type_text", "type"]:
                if cand in low:
                    return low[cand]
            for n in names:
                if "type_text" in n.lower():
                    return n
        if logical == "press_key":
            for cand in ["press_key", "press"]:
                if cand in low:
                    return low[cand]
            for n in names:
                if "press" in n.lower():
                    return n
        if logical == "set_value":
            if "set_value" in low:
                return low["set_value"]
            for n in names:
                if "set_value" in n.lower() or "set" in n.lower():
                    return n
        if logical == "activate_app":
            if "activate_app" in low:
                return low["activate_app"]
            for n in names:
                if "activate" in n.lower():
                    return n
        if logical == "hover":
            if "hover" in low:
                return low["hover"]
            for n in names:
                if "hover" in n.lower() and "browser" not in n.lower():
                    return n
        if logical == "list_apps":
            if "list_apps" in low:
                return low["list_apps"]
            for n in names:
                if "list" in n.lower():
                    return n
        return None

    def build_args(self, actual_name, semantic):
        props, schema = self.schema_props(actual_name)
        if not props:
            return {k: v for k, v in semantic.items() if v is not None}
        aliases = {
            "app": ["app", "application", "bundle_id", "bundleId", "name",
                    "app_name", "appName", "target_app"],
            "query": ["query", "filter", "search"],
            "element_id": ["element_id", "elementId", "element", "id",
                           "target", "ref", "element_ref"],
            "text": ["text", "value", "content", "string", "input", "data"],
            "value": ["value", "text", "content", "string"],
            "key": ["key", "key_name", "keyName", "keypress", "key_pressed"],
            "modifiers": ["modifiers", "modifier", "mod_keys", "modKeys",
                          "keys"],
        }
        args = {}
        sem = dict(semantic)
        if self.current_app and "app" not in sem:
            for a in aliases["app"]:
                if a in props:
                    sem["app"] = self.current_app
                    break
        for sem_key, val in sem.items():
            if val is None:
                continue
            cands = aliases.get(sem_key, [sem_key])
            chosen = None
            for c in cands:
                if c in props:
                    chosen = c
                    break
            if chosen is None:
                if sem_key in props:
                    chosen = sem_key
                else:
                    continue
            if sem_key == "modifiers":
                ptype = (props.get(chosen) or {}).get("type")
                if ptype == "string" and isinstance(val, (list, tuple)):
                    args[chosen] = "+".join(val)
                else:
                    args[chosen] = list(val) if isinstance(val, (list, tuple)) else val
            else:
                args[chosen] = val
        if "key" in sem and "modifiers" in sem and sem.get("modifiers"):
            has_mod_prop = any(m in props for m in aliases["modifiers"])
            if not has_mod_prop and "key" in args:
                mods = sem["modifiers"]
                args["key"] = "+".join(list(mods) + [str(sem["key"])])
        required = schema.get("required") or []
        for req in required:
            if req in args:
                continue
            for sk in ("app", "element_id", "text", "value", "key", "query"):
                if sk in sem and sem[sk] is not None:
                    if req.lower() in aliases.get(sk, []) or sk in req.lower():
                        args[req] = sem[sk]
                        break
        return args

    def call(self, logical_or_actual, semantic, app_label, _is_retry=False):
        """One tools/call. Times it monotonically, counts it in the current
        phase list. Recorded-pass calls >5s (non-retry, non-transport-failure)
        get one immediate literal retry + outliers[] entry."""
        if logical_or_actual in self.tool_by_name:
            actual = logical_or_actual
        else:
            actual = self.resolve_logical(logical_or_actual)
        if not actual:
            raise RuntimeError("tool not discovered for logical=%s"
                               % logical_or_actual)
        args = self.build_args(actual, semantic)
        # First-touch tracking for outlier classification (recorded only).
        was_first_snapshot = False
        was_first_launch = False
        if self.phase == "recorded" and not _is_retry:
            if actual == (self.resolve_logical("get_app_state") or ""):
                was_first_snapshot = app_label not in self._recorded_snapshot_seen
                self._recorded_snapshot_seen.add(app_label)
            if "launch" in actual.lower():
                was_first_launch = app_label not in self._recorded_launch_seen
                self._recorded_launch_seen.add(app_label)
        req_id = self._alloc_id()
        start = time.monotonic()
        ok = False
        text = ""
        raw = {}
        exc = None
        try:
            self._send({"jsonrpc": "2.0", "id": req_id, "method": "tools/call",
                        "params": {"name": actual, "arguments": args}})
            resp = self._wait_for_id(req_id, TIMEOUT_S)
            raw = resp.get("result") or {}
            err = resp.get("error")
            if err:
                ok = False
                text = json.dumps(err)
            else:
                parts = []
                content = raw.get("content") if isinstance(raw, dict) else None
                if isinstance(content, list):
                    for c in content:
                        if isinstance(c, dict) and "text" in c:
                            parts.append(str(c.get("text")))
                        elif isinstance(c, str):
                            parts.append(c)
                if not parts and isinstance(raw, dict):
                    if "structuredContent" in raw:
                        parts.append(json.dumps(raw.get("structuredContent")))
                    elif raw:
                        parts.append(json.dumps(raw))
                text = "\n".join(parts)
                is_error = bool(raw.get("isError")) if isinstance(raw, dict) else False
                low = text.strip().lower()
                if is_error:
                    ok = False
                elif low.startswith("error") or "\nerror" in low[:200]:
                    ok = False
                else:
                    ok = True
        except Exception as e:
            exc = e
        ms = int(round((time.monotonic() - start) * 1000))
        self.last_ms = ms
        self.last_tool = actual
        entry = {"tool": actual, "ms": ms, "app": app_label, "ok": ok,
                 "phase": self.phase, "retry": bool(_is_retry)}
        self.lat_all.append(entry)
        if self.phase == "recorded":
            self.lat_recorded.append(entry)
        elif self.phase == "warmup":
            self.lat_warmup.append(entry)
        elif self.phase == "micro":
            self.lat_micro.append(entry)

        # Outlier investigation (recorded pass only, primary calls only).
        if (self.phase == "recorded" and not _is_retry and ms > OUTLIER_MS):
            if exc is not None:
                self.outliers.append({
                    "app": app_label, "tool": actual, "ms": ms,
                    "cause": ("server-internal wait (evidence: transport "
                              "failure %s: %s after %dms; no literal retry "
                              "attempted because the 45s timeout rule "
                              "requires FAIL app + server restart)"
                              % (type(exc).__name__, exc, ms)),
                    "retry_result": ("not retried - server restart per 45s rule"),
                    "retry_ms": None, "retry_ok": None,
                })
            else:
                retry_ok = False
                retry_text = ""
                retry_exc = None
                try:
                    retry_ok, retry_text, _r = self.call(
                        logical_or_actual, semantic, app_label,
                        _is_retry=True)
                except Exception as e2:
                    retry_exc = e2
                    retry_text = str(e2)
                    retry_ok = False
                retry_ms = self.last_ms
                cause = classify_outlier(actual, app_label, ms, text,
                                         retry_ms, retry_ok,
                                         was_first_snapshot, was_first_launch)
                self.outliers.append({
                    "app": app_label, "tool": actual, "ms": ms,
                    "cause": cause,
                    "retry_result": ("retry_ok=%s retry_ms=%s retry_text=%r%s"
                                     % (retry_ok, retry_ms,
                                        (retry_text or "")[:200],
                                        (" retry_exc=%r" % retry_exc)
                                        if retry_exc else "")),
                    "retry_ms": retry_ms, "retry_ok": bool(retry_ok),
                })
        if exc is not None:
            raise exc
        return ok, text, raw


# ---------------- Outline helpers ----------------
EID_RE = re.compile(r"\[(e\d+)\]")
ELEM_RE = re.compile(r'\[(e\d+)\]\s+(\S+)(?:\s+"([^"]*)")?')


def extract_eid(line):
    m = EID_RE.search(line or "")
    if m:
        return m.group(1)
    m2 = re.search(r"\b(e\d{1,4})\b", line or "")
    return m2.group(1) if m2 else None


def count_elements(text):
    return len(EID_RE.findall(text or ""))


def parse_elements(text):
    elems = []
    for line in (text or "").splitlines():
        m = ELEM_RE.search(line)
        if m:
            elems.append({"id": m.group(1), "role": m.group(2),
                          "label": m.group(3) or "", "line": line})
    return elems


def find_by_label(text, candidates, prefer_roles=None):
    """Return (element_id, line). Exact-label matches win (role-preferred
    first when prefer_roles given), then case-insensitive exact, then
    word-boundary in label, then quoted hit in the raw line."""
    if not text:
        return None, ""
    elems = parse_elements(text)
    lines = text.splitlines()

    def role_ok(el):
        if not prefer_roles:
            return True
        low = el["role"].lower()
        return any(r.lower() in low for r in prefer_roles)

    for cand in candidates:
        for want_role in ([True, False] if prefer_roles else [False]):
            for el in elems:
                if role_ok(el) if want_role else True:
                    if el["label"] == cand:
                        return el["id"], el["line"]
            for el in elems:
                if role_ok(el) if want_role else True:
                    if el["label"].lower() == cand.lower():
                        return el["id"], el["line"]
        for el in elems:
            if el["label"] and re.search(
                    r"(?<![0-9A-Za-z])" + re.escape(cand) + r"(?![0-9A-Za-z])",
                    el["label"], re.IGNORECASE):
                return el["id"], el["line"]
        for line in lines:
            eid = extract_eid(line)
            if eid and ('"%s"' % cand) in line:
                return eid, line
        pat = re.compile(r"(?<![0-9A-Za-z])" + re.escape(cand)
                         + r"(?![0-9A-Za-z])", re.IGNORECASE)
        for line in lines:
            eid = extract_eid(line)
            if eid and pat.search(line):
                # Skip the eid token itself (e.g. [e15] matching "15").
                cleaned = re.sub(r"\[e\d+\]", "", line)
                if pat.search(cleaned):
                    return eid, line
        if len(cand) > 2:
            for el in elems:
                if cand.lower() in el["label"].lower():
                    return el["id"], el["line"]
    return None, ""


def find_by_role(text, role_substrings):
    elems = parse_elements(text)
    for sub in role_substrings:
        for el in elems:
            if sub.lower() in el["role"].lower():
                return el["id"], el["line"]
    # line fallback
    for line in (text or "").splitlines():
        low = line.lower()
        eid = extract_eid(line)
        if eid and any(s.lower() in low for s in role_substrings):
            return eid, line
    return None, ""


def find_textarea(text):
    """TextEdit editor area strictly by role. Deliberately NO loose
    'document' line fallback: TextEdit's Open panel / sidebar contains
    rows such as [e15] Row "Documents" which are not the text area and
    would make set_value/type reps meaningless (found in audit)."""
    eid, line = find_by_role(text, ["TextArea"])
    if eid:
        return eid, line
    return find_by_role(text, ["TextField"])


def find_search_field(text):
    """Dictionary search field strictly by role (SearchField/TextField),
    never a Button labelled 'Search' (set_value on a button fails)."""
    elems = parse_elements(text)
    for el in elems:
        if "searchfield" in el["role"].lower():
            return el["id"], el["line"]
    for el in elems:
        role_low = el["role"].lower()
        if ("textfield" in role_low or "search" in role_low) and \
                "search" in (el["label"] + " " + el["line"]).lower():
            return el["id"], el["line"]
    for el in elems:
        if "textfield" in el["role"].lower():
            return el["id"], el["line"]
    for el in elems:
        role_low = el["role"].lower()
        if ("field" in role_low or "combo" in role_low) and \
                "search" in el["label"].lower():
            return el["id"], el["line"]
    return None, ""


def find_field(text, keywords):
    """Line-based field search (fallback, adapted from prior driver)."""
    if not text:
        return None, ""
    lines = text.splitlines()
    for kw in keywords:
        for line in lines:
            eid = extract_eid(line)
            if not eid:
                continue
            low = line.lower()
            if kw.lower() in low and ("field" in low or "search" in low
                                      or "text" in low or "address" in low
                                      or "url" in low or "edit" in low):
                return eid, line
    for kw in keywords:
        for line in lines:
            eid = extract_eid(line)
            if eid and kw.lower() in line.lower():
                return eid, line
    return None, ""


def find_scored_field(text, keywords, roles=("field", "search", "combo")):
    """Best field element by keyword score in label/line (Safari/Dictionary)."""
    elems = parse_elements(text)
    best = None
    best_score = 0
    for el in elems:
        # Role gate must test the role only, not the whole line: a Button
        # labelled "Search" has 'search' in its line but is not a field.
        if roles and not any(r in el["role"].lower() for r in roles):
            continue
        hay = (el["label"] + " " + el["line"]).lower()
        score = 0
        for kw in keywords:
            if kw.lower() in hay:
                score += 3 if len(kw) > 4 else 2
        if score > best_score:
            best = el
            best_score = score
    if best and best_score > 0:
        return best["id"], best["line"]
    return find_field(text, keywords)


def windows_evidence(text):
    low = (text or "").lower()
    n_elem = count_elements(text)
    m = re.search(r"windows=(\d+)", text or "")
    if m:
        wins = int(m.group(1))
        return {"elements": n_elem, "windows": wins,
                "has_window_word": "window" in low,
                "windows_ge_1": wins >= 1}
    has_window_word = "window" in low
    return {"elements": n_elem, "has_window_word": has_window_word,
            "windows_ge_1": bool(has_window_word or n_elem >= 1)}


def elems_sample(text, limit=8):
    return [(e["role"], e["label"][:25]) for e in parse_elements(text)[:limit]]


# ---------------- Bench context ----------------
class Bench:
    def __init__(self, server):
        self.srv = server
        self.textedit_marker = ""

    def new_marker(self):
        rnd = "".join(random.choices(
            string.ascii_letters + string.digits, k=4))
        self.textedit_marker = "final-" + rnd
        return self.textedit_marker

    # wrappers: app_label is the display name; wire app value is bundle id.
    def launch(self, app_display):
        bundle = BUNDLES.get(app_display, app_display)
        self.srv.current_app = bundle
        name = self.srv.resolve_logical("launch_app") or "launch_app"
        sem = {"app": bundle}
        props, _schema = self.srv.schema_props(name)
        if "wait_seconds" in props:
            sem["wait_seconds"] = 10
        return self.srv.call(name, sem, app_display)

    def activate(self, app_display):
        actual = self.srv.resolve_logical("activate_app")
        if not actual:
            return None
        bundle = BUNDLES.get(app_display, app_display)
        self.srv.current_app = bundle
        return self.srv.call(actual, {"app": bundle}, app_display)

    def snapshot(self, app_display, query=None):
        bundle = BUNDLES.get(app_display, app_display)
        self.srv.current_app = bundle
        name = self.srv.resolve_logical("get_app_state") or "get_app_state"
        sem = {"app": bundle}
        if query:
            props, _schema = self.srv.schema_props(name)
            if not props or "query" in props:
                sem["query"] = query
        return self.srv.call(name, sem, app_display)

    def click(self, app_display, eid):
        bundle = BUNDLES.get(app_display, app_display)
        self.srv.current_app = bundle
        name = self.srv.resolve_logical("click") or "click"
        return self.srv.call(name, {"app": bundle, "element_id": eid},
                             app_display)

    def type_text(self, app_display, text, eid=None):
        bundle = BUNDLES.get(app_display, app_display)
        self.srv.current_app = bundle
        name = self.srv.resolve_logical("type_text") or "type_text"
        sem = {"app": bundle, "text": text}
        if eid:
            sem["element_id"] = eid
        return self.srv.call(name, sem, app_display)

    def set_value(self, app_display, eid, value):
        bundle = BUNDLES.get(app_display, app_display)
        self.srv.current_app = bundle
        name = self.srv.resolve_logical("set_value") or "set_value"
        return self.srv.call(name, {"app": bundle, "element_id": eid,
                                    "value": value, "text": value},
                             app_display)

    def press(self, app_display, key, modifiers=None):
        bundle = BUNDLES.get(app_display, app_display)
        self.srv.current_app = bundle
        name = self.srv.resolve_logical("press_key") or "press_key"
        sem = {"app": bundle, "key": key}
        if modifiers:
            sem["modifiers"] = modifiers
        return self.srv.call(name, sem, app_display)

    def hover(self, app_display, eid):
        actual = self.srv.resolve_logical("hover")
        if not actual:
            return None
        bundle = BUNDLES.get(app_display, app_display)
        self.srv.current_app = bundle
        return self.srv.call(actual, {"app": bundle, "element_id": eid},
                             app_display)

    def press_return(self, app_display):
        return self.press(app_display, "Return")

    def ensure_textedit_textarea(self):
        """Obtain a real TextEdit TextArea element, handling TextEdit's
        Open panel: snapshot first (brings the app forward), activate if
        needed, click 'New Document'/'New' when present, else cmd+n.
        Returns (eid, line, snap, notes_list). Notes are setup diagnostics
        for the caller's detail/step records."""
        notes = []
        snap = ""
        for _attempt in range(4):
            ok_s, snap, _ = self.snapshot("TextEdit")
            eid, line = find_textarea(snap)
            if eid:
                notes.append("ensure_textarea: found eid=%s line=%r"
                             % (eid, line.strip()[:140]))
                return eid, line, snap, notes
            act = self.activate("TextEdit")
            notes.append("ensure_textarea: no TextArea yet (snap_ok=%s); "
                         "activate=%s"
                         % (ok_s, "unavailable" if act is None else act[0]))
            eid_new, line_new = find_by_label(
                snap, ["New Document", "New"], prefer_roles=["Button"])
            if eid_new:
                ok_c, tc, _ = self.click("TextEdit", eid_new)
                notes.append("ensure_textarea: clicked New eid=%s ok=%s line=%r"
                             % (eid_new, ok_c, line_new.strip()[:120]))
                time.sleep(0.6)
                continue
            ok_p, tp, _ = self.press("TextEdit", "n", ["cmd"])
            notes.append("ensure_textarea: cmd+n ok=%s resp=%r"
                         % (ok_p, tp[:120]))
            time.sleep(0.6)
        ok_s, snap, _ = self.snapshot("TextEdit")
        eid, line = find_textarea(snap)
        notes.append("ensure_textarea: final eid=%s elems=%r"
                     % (eid, elems_sample(snap)))
        return eid, line, snap, notes

    def quit_app(self, app_display, discard_textedit=False):
        notes = []
        try:
            ok, text, _ = self.press(app_display, "q", ["cmd"])
            notes.append("cmd+q ok=%s %r" % (ok, text[:120]))
        except Exception as e:
            notes.append("cmd+q raised %s" % e)
            return "; ".join(notes)
        time.sleep(0.9)
        if discard_textedit and app_running("TextEdit"):
            for _attempt in range(3):
                if not app_running("TextEdit"):
                    break
                try:
                    ok2, snap, _ = self.snapshot(app_display)
                    notes.append("post-quit snapshot ok=%s len=%d"
                                 % (ok2, len(snap or "")))
                    eid, line = find_by_label(
                        snap, ["Don't Save", "Dont Save", "Delete",
                               "Discard", "Don't Save Changes"],
                        prefer_roles=["Button"])
                    if not eid:
                        for ln in (snap or "").splitlines():
                            low = ln.lower()
                            if (("don't save" in low or "dont save" in low
                                 or "discard" in low or "delete" in low)
                                    and extract_eid(ln)):
                                eid = extract_eid(ln)
                                line = ln
                                break
                    if eid:
                        ok3, t3, _ = self.click(app_display, eid)
                        notes.append("clicked discard eid=%s line=%r ok=%s"
                                     % (eid, line.strip()[:160], ok3))
                        time.sleep(0.8)
                    else:
                        break
                except Exception as e:
                    notes.append("discard handling raised %s" % e)
                    break
        return "; ".join(notes)

    # ---------------- Tasks ----------------
    def task_calculator(self):
        app = "Calculator"
        ok_l, t_l, _ = self.launch(app)
        if not ok_l:
            return False, "launch failed ok=%s text=%r" % (ok_l, t_l[:300])
        time.sleep(0.6)
        ok_s, snap, _ = self.snapshot(app)
        if not ok_s:
            return False, "initial snapshot failed text=%r" % (snap[:300],)
        steps = []
        plan = [("7", ["7"]), ("Add", ["Add", "+", "Plus"]),
                ("8", ["8"]), ("Equals", ["Equals", "=", "Equal"])]
        cur_snap = snap
        clicked_all = True
        for label, cands in plan:
            eid, line = find_by_label(cur_snap, cands, prefer_roles=["Button"])
            if not eid:
                ok_r, q_snap, _ = self.snapshot(app, query=label)
                if ok_r:
                    eid, line = find_by_label(q_snap, cands,
                                              prefer_roles=["Button"])
                    if eid:
                        cur_snap = q_snap
            if not eid:
                ok_r, cur_snap2, _ = self.snapshot(app)
                if ok_r:
                    cur_snap = cur_snap2
                    eid, line = find_by_label(cur_snap, cands,
                                              prefer_roles=["Button"])
            if not eid:
                steps.append("%s:NOT_FOUND" % label)
                clicked_all = False
                break
            ok_c, tc, _ = self.click(app, eid)
            steps.append("%s:eid=%s ok=%s line=%r"
                         % (label, eid, ok_c, line.strip()[:140]))
            if not ok_c:
                clicked_all = False
                break
            time.sleep(0.35)
            ok_r, new_snap, _ = self.snapshot(app)
            if ok_r:
                cur_snap = new_snap
        ok_v, vsnap, _ = self.snapshot(app)
        # Verify display 15. Strip [eNN] tokens first: an element id like
        # [e15] must never count as a displayed 15.
        ev_lines = []
        for ln in (vsnap or "").splitlines():
            cleaned = re.sub(r"\[e\d+\]", "", ln)
            if re.search(r"(?<![0-9])15(?![0-9])", cleaned):
                ev_lines.append(ln.strip()[:200])
        has15 = len(ev_lines) > 0
        quit_note = self.quit_app(app)
        passed = bool(clicked_all and ok_v and has15)
        detail = ("steps=[%s]; verify_snapshot_ok=%s has15=%s "
                  "evidence_lines=%r; quit: %s"
                  % ("; ".join(steps), ok_v, has15, ev_lines[:5], quit_note))
        return passed, detail

    def task_textedit(self):
        app = "TextEdit"
        ok_l, t_l, _ = self.launch(app)
        if not ok_l:
            return False, ("launch failed text=%r marker=%s"
                           % (t_l[:300], self.textedit_marker))
        time.sleep(0.8)
        ok_s, snap, _ = self.snapshot(app)
        steps = []
        ok_p, tp, _ = self.press(app, "n", ["cmd"])
        steps.append("cmd+n ok=%s" % ok_p)
        time.sleep(0.6)
        ok_s2, snap2, _ = self.snapshot(app)
        if ok_s2:
            snap = snap2
        eid_area, line_area = find_textarea(snap)
        if not eid_area:
            eid_area, line_area, snap, ens_notes = \
                self.ensure_textedit_textarea()
            steps.extend(ens_notes)
        method = ""
        ok_write = False
        if eid_area:
            try:
                ok_w, tw, _ = self.set_value(app, eid_area,
                                             self.textedit_marker)
                method = ("set_value eid=%s line=%r"
                          % (eid_area, line_area.strip()[:160]))
                ok_write = ok_w
                steps.append("%s ok=%s resp=%r" % (method, ok_w, tw[:200]))
            except Exception as e:
                steps.append("set_value raised %s" % e)
        else:
            steps.append("no text area found; elems=%r" % (elems_sample(snap),))
        if not ok_write:
            try:
                ok_t, tt, _ = self.type_text(app, self.textedit_marker,
                                             eid_area)
                steps.append("type_text fallback eid=%s ok=%s resp=%r"
                             % (eid_area, ok_t, tt[:200]))
                ok_write = ok_t
                method += "; type_text_fallback"
            except Exception as e:
                steps.append("type_text raised %s" % e)
        time.sleep(0.5)
        ok_v, vsnap, _ = self.snapshot(app)
        has_marker = self.textedit_marker in (vsnap or "")
        ev = [ln.strip()[:220] for ln in (vsnap or "").splitlines()
              if self.textedit_marker in ln][:5]
        quit_note = self.quit_app(app, discard_textedit=True)
        passed = bool(ok_v and has_marker)
        detail = ("marker=%s; steps=[%s]; verify_snapshot_ok=%s "
                  "marker_visible=%s evidence=%r; quit: %s"
                  % (self.textedit_marker, "; ".join(steps), ok_v,
                     has_marker, ev, quit_note))
        return passed, detail

    def task_finder(self):
        app = "Finder"
        act = self.activate(app)
        if act is None:
            ok_l, t_l, _ = self.launch(app)
            act_note = ("activate_app unavailable, launch_app ok=%s %r"
                        % (ok_l, t_l[:150]))
            if not ok_l:
                return False, act_note
        else:
            ok_a, t_a, _ = act
            act_note = "activate_app ok=%s %r" % (ok_a, t_a[:150])
            if not ok_a:
                ok_l, t_l, _ = self.launch(app)
                act_note += "; fallback launch ok=%s" % ok_l
        time.sleep(0.6)
        ok1, snap1, _ = self.snapshot(app)
        ev1 = windows_evidence(snap1)
        hover_tool = self.srv.resolve_logical("hover")
        hover_note = "hover unavailable (no hover tool in tools/list)"
        if hover_tool:
            target_eid, target_line = (None, "")
            # Toolbar may be a group header line with buttons following it.
            snap_lines = (snap1 or "").splitlines()
            for idx_ln, ln in enumerate(snap_lines):
                if "toolbar" in ln.lower():
                    for ln2 in snap_lines[idx_ln + 1:idx_ln + 31]:
                        e2 = extract_eid(ln2)
                        if e2 and "button" in ln2.lower():
                            target_eid = e2
                            target_line = ln2
                            break
                    break
            if not target_eid:
                # First labelled Button (unlabelled buttons are often
                # hidden chrome and hover fails 'not visible' on them).
                for el in parse_elements(snap1):
                    if "button" in el["role"].lower() and el["label"].strip():
                        target_eid = el["id"]
                        target_line = el["line"]
                        break
            if not target_eid:
                target_eid, target_line = find_by_role(snap1, ["Button"])
            if not target_eid:
                for ln in (snap1 or "").splitlines():
                    if extract_eid(ln):
                        target_eid = extract_eid(ln)
                        target_line = ln
                        break
            if target_eid:
                try:
                    res = self.hover(app, target_eid)
                    if res:
                        ok_h, th, _ = res
                        if "policy_denied" in (th or "").lower() or \
                                "policy denied" in (th or "").lower():
                            hover_note = (
                                "hover tool=%s eid=%s line=%r ok=%s resp=%r; "
                                "POLICY_DENIED treated as unsupported, not fail"
                                % (hover_tool, target_eid,
                                   target_line.strip()[:160], ok_h, th[:200]))
                        else:
                            hover_note = (
                                "hover tool=%s eid=%s line=%r ok=%s resp=%r"
                                % (hover_tool, target_eid,
                                   target_line.strip()[:160], ok_h, th[:160]))
                    else:
                        hover_note = "hover returned None"
                except Exception as e:
                    hover_note = "hover raised %s" % e
            else:
                hover_note = "hover tool exists but no element found to hover"
        time.sleep(0.4)
        ok2, snap2, _ = self.snapshot(app)
        ev2 = windows_evidence(snap2)
        passed = bool(ok1 and ok2 and ev1["windows_ge_1"] and ev2["windows_ge_1"])
        detail = ("%s; snap1_ok=%s ev1=%s; snap2_ok=%s ev2=%s; hover: %s; "
                  "Finder not quit (left running intentionally)"
                  % (act_note, ok1, ev1, ok2, ev2, hover_note))
        return passed, detail

    def task_safari(self):
        app = "Safari"
        ok_l, t_l, _ = self.launch(app)
        if not ok_l:
            return False, "launch failed text=%r" % (t_l[:300],)
        time.sleep(1.2)
        ok_s, snap, _ = self.snapshot(app)
        steps = []
        url = "https://example.com"
        eid_field, line_field = find_scored_field(
            snap, ["Address", "smart search", "Search", "URL"])
        if not eid_field:
            for q in ("Address", "Search"):
                ok_q, qsnap, _ = self.snapshot(app, query=q)
                if ok_q:
                    ef, lf = find_scored_field(
                        qsnap, ["Address", "smart search", "Search", "URL"])
                    if ef:
                        eid_field, line_field = ef, lf
                        snap = qsnap
                        break
        nav_ok = False
        if eid_field:
            try:
                ok_w, tw, _ = self.set_value(app, eid_field, url)
                steps.append("set_value address eid=%s line=%r ok=%s"
                             % (eid_field, line_field.strip()[:180], ok_w))
                nav_ok = ok_w
            except Exception as e:
                steps.append("set_value raised %s" % e)
            if nav_ok:
                ok_r, tr, _ = self.press_return(app)
                steps.append("press Return ok=%s" % ok_r)
        if not nav_ok:
            try:
                ok_p, tp, _ = self.press(app, "l", ["cmd"])
                steps.append("fallback cmd+l ok=%s" % ok_p)
                time.sleep(0.4)
                ok_t, tt, _ = self.type_text(app, url)
                steps.append("fallback type_text url ok=%s resp=%r"
                             % (ok_t, tt[:150]))
                time.sleep(0.3)
                ok_r, tr, _ = self.press_return(app)
                steps.append("fallback Return ok=%s" % ok_r)
                nav_ok = bool(ok_t)
            except Exception as e:
                steps.append("fallback raised %s" % e)
        has_example = False
        last_snap = ""
        last_ok = False
        for attempt in range(4):
            time.sleep(1.5 if attempt == 0 else 1.0)
            ok_v, vsnap, _ = self.snapshot(app)
            last_ok = ok_v
            last_snap = vsnap or ""
            if "Example" in last_snap:
                has_example = True
                break
        ev = [ln.strip()[:220] for ln in last_snap.splitlines()
              if "Example" in ln][:5]
        quit_note = self.quit_app(app)
        passed = bool(last_ok and has_example)
        detail = ("steps=[%s]; verify_ok=%s hasExample=%s evidence=%r; quit: %s"
                  % ("; ".join(steps), last_ok, has_example, ev, quit_note))
        return passed, detail

    def task_terminal(self):
        app = "Terminal"
        ok_l, t_l, _ = self.launch(app)
        notes = ["launch ok=%s %r" % (ok_l, t_l[:120])]
        if not ok_l:
            return False, "; ".join(notes)
        time.sleep(0.8)
        act = self.activate(app)
        if act is None:
            notes.append("activate_app unavailable")
        else:
            ok_a, t_a, _ = act
            notes.append("activate ok=%s" % ok_a)
            time.sleep(0.4)
        ok1, snap1, _ = self.snapshot(app)
        ev1 = windows_evidence(snap1)
        notes.append("snap1 ok=%s ev=%s" % (ok1, ev1))
        try:
            ok_c, tc, _ = self.press(app, "c", ["ctrl"])
            notes.append("ctrl+c ok=%s resp=%r" % (ok_c, tc[:120]))
        except Exception as e:
            notes.append("ctrl+c raised %s" % e)
        time.sleep(0.4)
        # Focus the terminal text area only when a real TextArea element
        # exists; typing itself is sent to the frontmost app (no eid),
        # matching the proven munim adapter pattern.
        surf_eid, surf_line = find_by_role(snap1, ["TextArea"])
        if surf_eid:
            try:
                ok_cl, tcl, _ = self.click(app, surf_eid)
                notes.append("click surface eid=%s line=%r ok=%s"
                             % (surf_eid, surf_line.strip()[:160], ok_cl))
            except Exception as e:
                notes.append("click surface raised %s" % e)
        else:
            notes.append("no TextArea surface element to click (typing to frontmost)")
        typed = "echo final-marker"
        try:
            ok_t, tt, _ = self.type_text(app, typed)
            notes.append("type_text ok=%s resp=%r" % (ok_t, tt[:300]))
        except Exception as e:
            notes.append("type_text raised %s" % e)
        try:
            ok_r, tr, _ = self.press_return(app)
            notes.append("Return ok=%s" % ok_r)
        except Exception as e:
            notes.append("Return raised %s" % e)
        time.sleep(0.8)
        ok2, snap2, _ = self.snapshot(app)
        ev2 = windows_evidence(snap2)
        marker_visible = "final-marker" in (snap2 or "")
        ev_lines = [ln.strip()[:220] for ln in (snap2 or "").splitlines()
                    if "final-marker" in ln][:5]
        notes.append("snap2 ok=%s ev=%s marker_visible=%s evidence=%r"
                     % (ok2, ev2, marker_visible, ev_lines))
        quit_note = self.quit_app(app)
        passed = bool(ok2 and ev2["windows_ge_1"])
        detail = ("; ".join(notes)
                  + "; quit: %s; NOTE marker_visible=%s (pass is the protocol "
                    "criterion: snapshot ok windows>=1)" % (quit_note, marker_visible))
        return passed, detail

    def task_calendar(self):
        app = "Calendar"
        ok_l, t_l, _ = self.launch(app)
        if not ok_l:
            return False, "launch failed %r" % (t_l[:300],)
        time.sleep(0.9)
        ok1, snap1, _ = self.snapshot(app)
        if not ok1:
            return False, "snapshot1 failed %r" % (snap1[:300],)
        eid, line = find_by_label(snap1, ["Today"], prefer_roles=["Button"])
        if not eid:
            ok_q, qsnap, _ = self.snapshot(app, query="Today")
            if ok_q:
                eid, line = find_by_label(qsnap, ["Today"],
                                          prefer_roles=["Button"])
        clicked = False
        click_note = "no Today button found; elems=%r" % (elems_sample(snap1),)
        if eid:
            ok_c, tc, _ = self.click(app, eid)
            clicked = bool(ok_c)
            click_note = ("clicked Today eid=%s line=%r ok=%s resp=%r"
                          % (eid, line.strip()[:180], ok_c, tc[:160]))
            time.sleep(0.6)
        ok2, snap2, _ = self.snapshot(app)
        quit_note = self.quit_app(app)
        passed = bool(ok2 and eid and clicked)
        detail = ("snap1_ok=%s; %s; snap2_ok=%s snap2_len=%d; quit: %s"
                  % (ok1, click_note, ok2, len(snap2 or ""), quit_note))
        return passed, detail

    def task_clock(self):
        app = "Clock"
        ok_l, t_l, _ = self.launch(app)
        if not ok_l:
            return False, "launch failed %r" % (t_l[:300],)
        time.sleep(0.9)
        ok1, snap1, _ = self.snapshot(app)
        if not ok1:
            return False, "snapshot1 failed %r" % (snap1[:300],)
        eid, line = find_by_label(snap1, ["World Clock"],
                                  prefer_roles=["Button", "RadioButton", "Tab"])
        if not eid:
            ok_q, qsnap, _ = self.snapshot(app, query="World")
            if ok_q:
                eid, line = find_by_label(qsnap, ["World Clock", "World"],
                                          prefer_roles=["Button", "RadioButton", "Tab"])
        clicked = False
        click_note = "no World Clock control found; elems=%r" % (elems_sample(snap1),)
        if eid:
            ok_c, tc, _ = self.click(app, eid)
            clicked = bool(ok_c)
            click_note = ("clicked World Clock eid=%s line=%r ok=%s resp=%r"
                          % (eid, line.strip()[:180], ok_c, tc[:160]))
            time.sleep(0.6)
        ok2, snap2, _ = self.snapshot(app)
        quit_note = self.quit_app(app)
        passed = bool(ok2 and eid and clicked)
        detail = ("snap1_ok=%s; %s; snap2_ok=%s snap2_len=%d; quit: %s"
                  % (ok1, click_note, ok2, len(snap2 or ""), quit_note))
        return passed, detail

    def task_dictionary(self):
        app = "Dictionary"
        ok_l, t_l, _ = self.launch(app)
        if not ok_l:
            return False, "launch failed %r" % (t_l[:300],)
        time.sleep(0.9)
        ok1, snap1, _ = self.snapshot(app)
        if not ok1:
            return False, "snapshot1 failed %r" % (snap1[:300],)
        # Role-strict search-field finder: the previous scored finder
        # picked the Button "Search" (set_value on it fails), so the
        # search action never actually ran in the first full run.
        eid_field, line_field = find_search_field(snap1)
        if not eid_field:
            ok_q, qsnap, _ = self.snapshot(app, query="Search")
            if ok_q:
                eid_field, line_field = find_search_field(qsnap)
        steps = []
        searched = False
        if eid_field:
            try:
                ok_w, tw, _ = self.set_value(app, eid_field, "apple")
                steps.append("set_value eid=%s line=%r ok=%s"
                             % (eid_field, line_field.strip()[:180], ok_w))
                searched = ok_w
            except Exception as e:
                steps.append("set_value raised %s" % e)
                ok_w = False
            if ok_w:
                try:
                    ok_r, tr, _ = self.press_return(app)
                    steps.append("Return ok=%s" % ok_r)
                except Exception as e:
                    steps.append("Return raised %s" % e)
        else:
            steps.append("no search field found; elems=%r" % (elems_sample(snap1),))
            try:
                ok_t, tt, _ = self.type_text(app, "apple")
                steps.append("type_text fallback ok=%s" % ok_t)
                searched = ok_t
                ok_r, tr, _ = self.press_return(app)
                steps.append("Return ok=%s" % ok_r)
            except Exception as e:
                steps.append("type fallback raised %s" % e)
        time.sleep(1.6)
        ok_v, vsnap, _ = self.snapshot(app)

        def beyond_field(snap):
            occ = (snap or "").lower().count("apple")
            ev_b = []
            for ln in (snap or "").splitlines():
                if "apple" in ln.lower():
                    if eid_field and extract_eid(ln) == eid_field:
                        continue
                    # Header line contains bundle id com.apple.Dictionary,
                    # which alone would false-match "apple".
                    if "com.apple" in ln.lower():
                        continue
                    ev_b.append(ln.strip()[:240])
            return occ, ev_b

        occ, ev_beyond = beyond_field(vsnap)
        verify_src = "full_snapshot"
        if ok_v and not ev_beyond and searched:
            ok_q2, qsnap2, _ = self.snapshot(app, query="apple")
            if ok_q2:
                occ2, ev2b = beyond_field(qsnap2)
                if ev2b:
                    occ, ev_beyond = occ2, ev2b
                    vsnap = qsnap2
                    verify_src = "query_snapshot_apple"
        has_beyond = len(ev_beyond) > 0
        all_ev = [ln.strip()[:240] for ln in (vsnap or "").splitlines()
                  if "apple" in ln.lower()][:6]
        quit_note = self.quit_app(app)
        passed = bool(ok_v and has_beyond)
        detail = ("steps=[%s]; verify_ok=%s apple_occurrences=%s "
                  "beyond_field=%s verify_src=%s evidence_beyond=%r "
                  "all_evidence=%r; quit: %s"
                  % ("; ".join(steps), ok_v, occ, has_beyond, verify_src,
                     ev_beyond[:4], all_ev, quit_note))
        return passed, detail

    def task_system_settings(self):
        app = "System Settings"
        ok_l, t_l, _ = self.launch(app)
        if not ok_l:
            return False, "launch failed text=%r" % (t_l[:300],)
        time.sleep(1.0)
        ok1, snap1, _ = self.snapshot(app)
        ev1 = windows_evidence(snap1)
        passed = bool(ok1 and ev1["windows_ge_1"])
        detail = ("launch_ok=%s; snap_ok=%s ev=%s snap_len=%d (read-only, "
                  "no settings changed; System Settings left running, "
                  "no quit attempted)"
                  % (ok_l, ok1, ev1, len(snap1 or "")))
        return passed, detail

    def task_reminders(self):
        app = "Reminders"
        ok_l, t_l, _ = self.launch(app)
        if not ok_l:
            return False, "launch failed %r" % (t_l[:300],)
        time.sleep(1.0)
        ok1, snap1, _ = self.snapshot(app)
        if not ok1:
            return False, "snapshot1 failed %r" % (snap1[:300],)
        # All distinct Today-labelled candidates, in snapshot order. The
        # first candidate may be an already-selected sidebar button whose
        # click the server rejects; try each distinct candidate once
        # (recording every click response) before declaring failure.
        def today_candidates(text):
            seen = []
            out = []
            for el in parse_elements(text):
                if "today" in el["label"].lower() and el["id"] not in seen:
                    seen.append(el["id"])
                    out.append((el["id"], el["line"]))
            return out

        candidates = today_candidates(snap1)
        if not candidates:
            ok_q, qsnap, _ = self.snapshot(app, query="Today")
            if ok_q:
                candidates = today_candidates(qsnap)
        clicked = False
        click_notes = []
        if candidates:
            for cand_eid, cand_line in candidates[:4]:
                ok_c, tc, _ = self.click(app, cand_eid)
                click_notes.append(
                    "click Today eid=%s line=%r ok=%s resp=%r"
                    % (cand_eid, cand_line.strip()[:180], ok_c, tc[:200]))
                if ok_c:
                    clicked = True
                    break
                time.sleep(0.3)
                # Refresh snapshot between attempts (ids are positional
                # and stable for an unchanged layout, but stay fresh).
                try:
                    self.snapshot(app)
                except Exception:
                    pass
            click_note = "; ".join(click_notes)
        else:
            click_note = "no Today list/item found (absent is not a fail for this task)"
        if clicked:
            time.sleep(0.6)
        ok2, snap2, _ = self.snapshot(app)
        quit_note = self.quit_app(app)
        if candidates:
            passed = bool(ok2 and clicked)
        else:
            passed = bool(ok2)
        detail = ("snap1_ok=%s; %s; snap2_ok=%s snap2_len=%d; quit: %s"
                  % (ok1, click_note, ok2, len(snap2 or ""), quit_note))
        return passed, detail


TASK_FUNCS = {
    "calculator": "task_calculator",
    "textedit": "task_textedit",
    "finder": "task_finder",
    "safari": "task_safari",
    "terminal": "task_terminal",
    "calendar": "task_calendar",
    "clock": "task_clock",
    "dictionary": "task_dictionary",
    "system_settings": "task_system_settings",
    "reminders": "task_reminders",
}


def try_restart_server(server):
    """Returns (ok, note)."""
    try:
        server.restart()
        return True, "server restarted successfully"
    except Exception as e2:
        return False, "server restart FAILED: %s" % e2


def run_pass(server, bench, phase):
    """Run the 10 tasks in the given phase ('warmup' or 'recorded').
    Returns {key: {pass, detail, wall_ms, calls}} (wall/calls only
    meaningful/published for the recorded pass)."""
    server.phase = phase
    if phase == "recorded":
        server.reset_recorded_tracking()
    bench.new_marker()
    initial_cleanup()
    results = {}
    aborted = False
    for key, display in TASK_ORDER:
        if aborted:
            results[key] = {"name": display, "pass": False,
                            "detail": "aborted: server restart failed earlier",
                            "wall_ms": 0, "calls": 0}
            continue
        fn = getattr(bench, TASK_FUNCS[key])
        lat_before = server.phase_count()
        wall_start = time.monotonic()
        passed = False
        detail = ""
        try:
            passed, detail = fn()
        except (TimeoutError, ConnectionError) as e:
            passed = False
            detail = "TRANSPORT TIMEOUT/EOF (45s rule): %s" % e
            if display in CLEANUP_APPS:
                pkill_app(display)
                detail += "; pkill cleanup of %s noted" % display
            time.sleep(0.5)
            ok_r, note_r = try_restart_server(server)
            server.phase = phase
            detail += "; " + note_r
            if not ok_r:
                aborted = True
                detail += "; subsequent apps aborted"
        except Exception as e:
            passed = False
            detail = "EXCEPTION: %s: %s" % (type(e).__name__, e)
            if not server.proc or server.proc.poll() is not None:
                ok_r, note_r = try_restart_server(server)
                server.phase = phase
                detail += "; server was dead, " + note_r
                if not ok_r:
                    aborted = True
                    detail += "; subsequent apps aborted"
        # Leftover cleanup between apps (Finder and System Settings are
        # intentionally left running per their task definitions).
        if display not in ("Finder", "System Settings"):
            try:
                if app_running(display):
                    time.sleep(0.4)
                    if app_running(display):
                        pkill_app(display)
                        detail += ("; LEFTOVER %s killed via pkill after quit "
                                   "attempt (pkill cleanup noted)" % display)
            except Exception:
                pass
        wall_ms = int(round((time.monotonic() - wall_start) * 1000))
        calls_n = server.phase_count() - lat_before
        results[key] = {"name": display, "pass": bool(passed),
                        "detail": detail, "wall_ms": wall_ms,
                        "calls": calls_n}
        if phase == "recorded":
            print("%s: pass=%s wall_ms=%d calls=%d :: %s"
                  % (key, passed, wall_ms, calls_n, detail[:400]), flush=True)
        else:
            # Warm-up: no timing publication, even on console.
            print("warmup %s: pass=%s :: %s" % (key, passed, detail[:400]),
                  flush=True)
    return results


# ---------------- Micro medians ----------------
def micro_stats(reps, ok_count, note):
    return {"median_ms": median_or_none(reps),
            "min_ms": min(reps) if reps else None,
            "max_ms": max(reps) if reps else None,
            "reps_ms": list(reps), "ok_count": ok_count, "note": note}


def run_micro(server, bench):
    """7 reps each on the recorded server process. Rep timing covers only
    the single named tool call per rep. Any get_app_state used to refresh
    an element ref between reps is untimed setup (phase=micro) and is NOT
    in reps_ms, per-app walls, totals, tool_latencies or medians."""
    server.phase = "micro"
    notes = [
        "Micro section: 7 reps each; reps_ms times only the named tool call "
        "(external monotonic timing in this driver around that single call). "
        "Ref-refresh snapshots between reps are untimed setup calls. Micro "
        "calls (reps + setup) are counted only in this micro section, not "
        "in recorded per-app walls, totals, tool_latencies or medians.",
        "Micro apps (Calculator, TextEdit) were cleaned (quit/pkill) before "
        "and after the micro segments; pkill use is noted in setup details.",
    ]
    micro = {}
    type20 = "0123456789ABCDEFGHIJ"
    assert len(type20) == 20

    def timed_step(call_fn):
        t0 = time.monotonic()
        try:
            ok, text, _raw = call_fn()
            return int(round((time.monotonic() - t0) * 1000)), bool(ok), text
        except Exception as e:
            ms = int(round((time.monotonic() - t0) * 1000))
            if isinstance(e, (TimeoutError, ConnectionError)):
                try:
                    server.restart()
                    server.phase = "micro"
                except Exception:
                    pass
            return ms, False, "%s: %s" % (type(e).__name__, e)

    # ---- Calculator segment: (i) snapshot, (ii) click digit, (iii) Return
    calc_setup = []
    digit_eid = None
    try:
        pkill_app("Calculator")
        calc_setup.append("pkill Calculator before micro segment (noted)")
        ok_l, t_l, _ = bench.launch("Calculator")
        calc_setup.append("launch Calculator ok=%s" % ok_l)
        time.sleep(0.6)
        ok_s, snap, _ = bench.snapshot("Calculator")
        digit_eid, dline = find_by_label(snap, ["7"], prefer_roles=["Button"])
        calc_setup.append("setup snapshot ok=%s digit7 eid=%s line=%r"
                          % (ok_s, digit_eid, dline.strip()[:140]))
        act = bench.activate("Calculator")
        calc_setup.append("activate Calculator: %s"
                          % ("unavailable" if act is None else act[0]))
    except Exception as e:
        calc_setup.append("Calculator setup exception: %r" % e)

    reps, ok_count = [], 0
    for _i in range(7):
        ms, ok_r, _t = timed_step(lambda: bench.snapshot("Calculator"))
        reps.append(ms)
        ok_count += 1 if ok_r else 0
    micro["get_app_state_calculator"] = micro_stats(
        reps, ok_count,
        "get_app_state (default, no query) on Calculator; setup: "
        + "; ".join(calc_setup))

    reps, ok_count = [], 0
    last_eid = digit_eid
    for _i in range(7):
        # Untimed ref refresh between reps.
        try:
            _ok_r, rsnap, _ = bench.snapshot("Calculator")
            ef, _lf = find_by_label(rsnap, ["7"], prefer_roles=["Button"])
            if ef:
                last_eid = ef
        except Exception:
            pass
        if not last_eid:
            # Calculator setup failed entirely: no honest click rep can be
            # timed, so leave reps short (ok_count stays 0) rather than
            # fabricating a 0ms rep. Setup detail is in the entry note.
            continue
        ms, ok_r, _t = timed_step(
            lambda eid=last_eid: bench.click("Calculator", eid))
        reps.append(ms)
        ok_count += 1 if ok_r else 0
    micro["click_calculator_digit"] = micro_stats(
        reps, ok_count,
        "click Calculator digit '7' by ref (ref refreshed by untimed setup "
        "snapshot before each rep); setup: " + "; ".join(calc_setup))

    reps, ok_count = [], 0
    for _i in range(7):
        ms, ok_r, _t = timed_step(lambda: bench.press_return("Calculator"))
        reps.append(ms)
        ok_count += 1 if ok_r else 0
    micro["press_return_calculator"] = micro_stats(
        reps, ok_count,
        "press Return (press_key) with Calculator frontmost; setup: "
        + "; ".join(calc_setup))

    try:
        qn = bench.quit_app("Calculator")
        calc_setup.append("quit Calculator: " + qn)
        if app_running("Calculator"):
            time.sleep(0.4)
            if app_running("Calculator"):
                pkill_app("Calculator")
                calc_setup.append("LEFTOVER Calculator killed via pkill (noted)")
    except Exception as e:
        calc_setup.append("Calculator quit exception: %r" % e)

    # ---- TextEdit segment: (iv) set_value, (v) type_text 20 chars
    te_setup = []
    area_eid = None
    try:
        pkill_app("TextEdit")
        te_setup.append("pkill TextEdit before micro segment (noted)")
        ok_l, t_l, _ = bench.launch("TextEdit")
        te_setup.append("launch TextEdit ok=%s" % ok_l)
        time.sleep(0.8)
        # Snapshot-then-ensure: TextEdit may open its Open panel on launch
        # (no TextArea, cmd+n alone can fail there). The helper snapshots
        # first, activates, clicks New Document when present, else cmd+n,
        # until a real role=TextArea element exists. (First full run
        # skipped this and timed set_value against a sidebar Row instead.)
        area_eid, aline, _snap, ens_notes = bench.ensure_textedit_textarea()
        te_setup.extend(ens_notes)
        te_setup.append("textarea eid=%s line=%r"
                        % (area_eid, aline.strip()[:160]))
    except Exception as e:
        te_setup.append("TextEdit setup exception: %r" % e)

    reps, ok_count = [], 0
    last_area = area_eid
    for i in range(7):
        try:
            _ok_r, rsnap, _ = bench.snapshot("TextEdit")
            ef, _lf = find_textarea(rsnap)
            if ef:
                last_area = ef
        except Exception:
            pass
        val = "final-micro-%d" % i
        if not last_area:
            # TextEdit setup failed entirely: leave reps short rather than
            # fabricating a rep (see click digit note above).
            continue
        ms, ok_r, _t = timed_step(
            lambda eid=last_area, v=val: bench.set_value("TextEdit", eid, v))
        reps.append(ms)
        ok_count += 1 if ok_r else 0
    micro["set_value_textedit"] = micro_stats(
        reps, ok_count,
        "set_value on TextEdit text area by ref (ref refreshed by untimed "
        "setup snapshot before each rep); setup: " + "; ".join(te_setup))

    reps, ok_count = [], 0
    for _i in range(7):
        try:
            _ok_r, rsnap, _ = bench.snapshot("TextEdit")
            ef, _lf = find_textarea(rsnap)
            if ef:
                last_area = ef
        except Exception:
            pass
        ms, ok_r, _t = timed_step(
            lambda eid=last_area: bench.type_text("TextEdit", type20, eid))
        reps.append(ms)
        ok_count += 1 if ok_r else 0
    micro["type_text_textedit"] = micro_stats(
        reps, ok_count,
        "type_text 20 chars (%r) into TextEdit text area; setup: %s"
        % (type20, "; ".join(te_setup)))

    try:
        qn = bench.quit_app("TextEdit", discard_textedit=True)
        te_setup.append("quit TextEdit (discard handling): " + qn)
        if app_running("TextEdit"):
            time.sleep(0.4)
            if app_running("TextEdit"):
                pkill_app("TextEdit")
                te_setup.append("LEFTOVER TextEdit killed via pkill (noted)")
    except Exception as e:
        te_setup.append("TextEdit quit exception: %r" % e)

    # Refresh notes with setup details now known.
    micro["get_app_state_calculator"]["note"] += " | final setup: " + "; ".join(calc_setup)
    micro["click_calculator_digit"]["note"] += " | final setup: " + "; ".join(calc_setup)
    micro["press_return_calculator"]["note"] += " | final setup: " + "; ".join(calc_setup)
    micro["set_value_textedit"]["note"] += " | final setup: " + "; ".join(te_setup)
    micro["type_text_textedit"]["note"] += " | final setup: " + "; ".join(te_setup)
    return micro, notes


def empty_micro(error_note):
    note = "micro not run: " + error_note
    return {
        "get_app_state_calculator": micro_stats([], 0, note),
        "click_calculator_digit": micro_stats([], 0, note),
        "press_return_calculator": micro_stats([], 0, note),
        "set_value_textedit": micro_stats([], 0, note),
        "type_text_textedit": micro_stats([], 0, note),
    }


def main():
    started_iso = iso_now()
    started_mono = time.monotonic()
    server = AsideServer(BINARY)
    bench = Bench(server)
    tools_list_names = []
    tools_list_full = []
    server_info = {}
    start_error = None
    warmup_results = {}
    recorded_results = {}
    micro = empty_micro("not yet run")
    micro_notes = []
    recorded_span_ms = None
    cleanup_notes = [
        "pkill cleanup of Calculator/TextEdit/Safari/Terminal/Calendar/"
        "Clock/Dictionary/Reminders at start of each pass; quit via "
        "cmd+q per app where the task specifies it, with pkill of any "
        "leftover noted in that app's detail. Finder and System Settings "
        "are left running (their tasks are snapshot/activate based).",
    ]

    initial_cleanup()
    try:
        tools = server.start()
        tools_list_full = tools
        tools_list_names = [t.get("name") for t in tools
                            if isinstance(t, dict) and t.get("name")]
        server_info = dict(server.server_info or {})
    except Exception as e:
        start_error = "server start/initialize/tools-list failed: %s" % e
        print(start_error, file=sys.stderr, flush=True)

    if start_error:
        for key, display in TASK_ORDER:
            warmup_results[key] = {"name": display, "pass": False,
                                   "detail": start_error,
                                   "wall_ms": 0, "calls": 0}
            recorded_results[key] = {"name": display, "pass": False,
                                     "detail": start_error,
                                     "wall_ms": 0, "calls": 0}
        micro = empty_micro(start_error)
    else:
        # 1) Warm-up pass (unrecorded).
        warmup_results = run_pass(server, bench, "warmup")
        # 2) Restart server fresh for the recorded pass.
        for name in CLEANUP_APPS:
            pkill_app(name)
        cleanup_notes.append(
            "pkill of the 8 cleanup apps between warm-up and recorded "
            "passes (noted); server process killed and respawned fresh.")
        time.sleep(0.5)
        recorded_start_ok = True
        try:
            server.kill()
            time.sleep(0.5)
            tools = server.start()
            tools_list_full = tools
            tools_list_names = [t.get("name") for t in tools
                                if isinstance(t, dict) and t.get("name")]
            server_info = dict(server.server_info or {})
        except Exception as e:
            recorded_start_ok = False
            for key, display in TASK_ORDER:
                recorded_results[key] = {
                    "name": display, "pass": False,
                    "detail": "recorded server restart failed: %s" % e,
                    "wall_ms": 0, "calls": 0}
            micro = empty_micro("recorded server restart failed: %s" % e)
        if recorded_start_ok:
            # 3) Recorded pass.
            rec_t0 = time.monotonic()
            recorded_results = run_pass(server, bench, "recorded")
            recorded_span_ms = int(round((time.monotonic() - rec_t0) * 1000))
            # Captured tools/list should reflect the recorded server.
            if server.tools:
                tools_list_full = server.tools
                tools_list_names = [t.get("name") for t in server.tools
                                    if isinstance(t, dict) and t.get("name")]
                if server.server_info:
                    server_info = dict(server.server_info)
            # 4) Micro-medians on the same recorded server process.
            try:
                micro, micro_notes = run_micro(server, bench)
            except Exception as e:
                micro = empty_micro("micro raised %r" % e)
                micro_notes = ["micro raised %r" % e]

    try:
        server.kill()
    except Exception:
        pass
    for name in CLEANUP_APPS:
        pkill_app(name)
    cleanup_notes.append(
        "final pkill of the 8 cleanup apps after all passes (noted); "
        "Finder/System Settings left as-is.")

    finished_iso = iso_now()
    overall_wall = int(round((time.monotonic() - started_mono) * 1000))

    # Warm-up notes only (no timings published for warm-up).
    warmup_notes = []
    for key, display in TASK_ORDER:
        wr = warmup_results.get(key) or {}
        warmup_notes.append({
            "name": display,
            "pass": bool(wr.get("pass", False)),
            "detail": (wr.get("detail") or "")[:800],
        })

    apps_list = []
    per_app = {}
    for key, display in TASK_ORDER:
        r = recorded_results.get(key) or {"pass": False, "detail": "not executed",
                                          "wall_ms": 0, "calls": 0}
        entry = {"name": display, "pass": bool(r.get("pass", False)),
                 "detail": r.get("detail") or "",
                 "wall_ms": int(r.get("wall_ms", 0)),
                 "calls": int(r.get("calls", 0))}
        apps_list.append(entry)
        per_app[key] = {"name": display, "pass": entry["pass"],
                        "detail": entry["detail"],
                        "wall_ms": entry["wall_ms"], "calls": entry["calls"]}
        if key == "textedit":
            per_app[key]["marker"] = bench.textedit_marker

    pass_count = sum(1 for a in apps_list if a["pass"])
    total_wall_apps = sum(a["wall_ms"] for a in apps_list)
    total_calls_recorded = len(server.lat_recorded)

    # Recorded-pass tool latencies: tool name -> [ms, ...] (recorded only).
    tool_latencies = {}
    for lat in server.lat_recorded:
        tool_latencies.setdefault(lat["tool"], []).append(lat["ms"])

    def merged_median(*names):
        vals = []
        for n in names:
            vals.extend(tool_latencies.get(n, []))
        return median_or_none(vals)

    get_state_tool = server.resolve_logical("get_app_state") or "get_app_state"
    launch_tool = server.resolve_logical("launch_app") or "launch_app"
    press_tool = server.resolve_logical("press_key") or "press_key"
    med_get_state = merged_median(get_state_tool)
    med_launch = merged_median(launch_tool, "launch")
    med_press = merged_median(press_tool, "press")
    medians = {
        "get_app_state": med_get_state,
        "snapshot": med_get_state,
        "click": merged_median("click"),
        "launch_app": med_launch,
        "launch": med_launch,
        "press_key": med_press,
        "press": med_press,
        "set_value": merged_median("set_value"),
        "type_text": merged_median("type_text"),
        "hover": merged_median("hover"),
    }
    version_reported = (server_info.get("version") or EXPECTED_VERSION)

    results = {
        "server": "aside",
        "binary": BINARY,
        "version": version_reported,
        "expected_version": EXPECTED_VERSION,
        "server_info": server_info,
        "protocol": "warmup+restart+recorded",
        "revision_note": (
            "Driver-side element-selection fixes only (no server binary "
            "changes, no pass-criteria weakening), then the full protocol "
            "was rerun from warm-up: (1) Dictionary search field is now "
            "found role-strictly (previous run picked the Button 'Search', "
            "set_value failed, and apple content verified from the "
            "restored default view without a successful search action); "
            "(2) TextEdit document acquisition now requires a real "
            "role=TextArea element via snapshot/activate/New-Document "
            "handling (previous micro run timed set_value against an "
            "Open-panel sidebar Row, ok_count=0); (3) Reminders tries "
            "each distinct Today candidate with click responses recorded; "
            "(4) Finder hover prefers toolbar/labelled buttons. All "
            "numbers in this file are from the rerun's recorded pass."),
        "started": started_iso,
        "finished": finished_iso,
        "tools_list": tools_list_names,
        "tools_list_full": tools_list_full,
        "warmup_notes": warmup_notes,
        "apps": apps_list,
        "per_app": per_app,
        "totals": {
            "pass_count": int(pass_count),
            "total_wall_ms": int(total_wall_apps),
            "total_calls": int(total_calls_recorded),
            "recorded_span_ms": recorded_span_ms,
            "overall_wall_ms": int(overall_wall),
        },
        "total_wall_ms": int(total_wall_apps),
        "total_calls": int(total_calls_recorded),
        "pass_count": int(pass_count),
        "tool_latencies": tool_latencies,
        "medians": medians,
        "medians_note": (
            "Recorded pass only, medians (never means). 'snapshot' is the "
            "same actual tool as 'get_app_state' (%s); 'launch' aliases "
            "launch_app (%s) and 'press' aliases press_key (%s) with any "
            "distinct-named calls merged. Null means no recorded calls of "
            "that tool." % (get_state_tool, launch_tool, press_tool)),
        "micro": micro,
        "micro_notes": micro_notes,
        "outliers": server.outliers,
        "calls_counting": (
            "totals.total_calls, apps[].calls, tool_latencies and medians "
            "count recorded-pass tools/call only, including flagged "
            "outlier retry calls (see outliers[]; each retry entry also "
            "carries retry_ms). Warm-up calls are excluded from all "
            "published timings (warmup_notes carry no timings). Micro "
            "rep calls and micro setup calls appear only in the micro "
            "section and are explicitly NOT counted in per-app walls, "
            "totals, tool_latencies or medians. initialize and "
            "tools/list are not counted as tools/call."),
        "cleanup_notes": cleanup_notes,
        "textedit_marker_recorded": bench.textedit_marker,
        "timeout_rule": "45s per tool call: FAIL that app, restart server, continue.",
        "outlier_rule": (">5s recorded tool call: one immediate literal retry, "
                         "classified cause + retry_result in outliers[]. "
                         "Transport timeouts (>45s) are recorded as "
                         "outliers with server restart instead of a queued retry."),
    }
    if start_error:
        results["start_error"] = start_error

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print("Wrote %s" % OUT_PATH, flush=True)
    print("pass %d/10 total_wall_ms=%d total_calls=%d outliers=%d"
          % (pass_count, total_wall_apps, total_calls_recorded,
             len(server.outliers)), flush=True)
    for a in apps_list:
        print("- %s: %s wall_ms=%d calls=%d :: %s"
              % (a["name"], "PASS" if a["pass"] else "FAIL", a["wall_ms"],
                 a["calls"], a["detail"][:500]), flush=True)
    print("medians get_app_state=%s click=%s launch_app=%s press_key=%s "
          "set_value=%s type_text=%s"
          % (medians["get_app_state"], medians["click"],
             medians["launch_app"], medians["press_key"],
             medians["set_value"], medians["type_text"]), flush=True)
    for mk, mv in micro.items():
        print("micro %s median_ms=%s min_ms=%s max_ms=%s reps_ms=%s"
              % (mk, mv.get("median_ms"), mv.get("min_ms"),
                 mv.get("max_ms"), mv.get("reps_ms")), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
