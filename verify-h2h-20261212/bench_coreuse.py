#!/usr/bin/env python3
"""Two-way re-audit v3 test driver for coreuse MCP server only (subagent A).

Adapted from verify-final/bench_coreuse_final.py (original untouched, copied
then modified). Preserves: ONE persistent stdio MCP subprocess (tools/call),
warm-up pass (unrecorded, fresh server) -> kill/respawn fresh server ->
recorded pass (10 tasks timed per-call via time.monotonic/time.perf_counter
equivalent, every call counted) -> >5s outlier investigation (one immediate
retry each, classified cold launch/load/server-internal/dialog) ->
micro-medians (7 reps each, excluded from walls).
Spawns ~/.local/bin/coreuse as a persistent stdio MCP subprocess,
tools/list for schemas, first tool call check_permissions.
45s per-call timeout; on timeout the current app is marked FAIL, the server
is restarted, and the run continues. TEST-ONLY: no clipboard/passwords/sends;
System Settings read-only.
"""
import hashlib
import json
import os
import random
import re
import secrets
import select
import statistics
import string
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

SERVER_BIN = os.path.expanduser("~/.local/bin/coreuse")
OUT_DIR = Path(os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verifier-mini/h2h-20261212/run1-cu"))
RESULTS_PATH = OUT_DIR / "coreuse-results.json"
CALL_TIMEOUT = 45.0

PKILL_NAMES = ["Calculator", "TextEdit", "Safari", "Terminal", "Calendar",
               "Clock", "Dictionary", "Reminders"]


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def snippet(text, limit=900):
    s = str(text).replace("\n", " \\n ")
    return s[:limit]


def pkill(name, exact=False):
    try:
        if exact:
            subprocess.run(["pkill", "-x", name], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10)
        else:
            subprocess.run(["pkill", name], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10)
    except Exception:
        pass


def cleanup_all():
    # v2 spec: pkill only Calculator/TextEdit/Safari/Terminal/Calendar/Clock/
    # Dictionary/Reminders at start; Finder and System Settings left alone
    # except via their own tasks (System Settings cleanup is cmd+q, no pkill).
    for n in PKILL_NAMES:
        pkill(n)


class CallTimeout(Exception):
    pass


class ToolError(Exception):
    def __init__(self, tool, message):
        super().__init__(f"{tool}: {message}")
        self.tool = tool
        self.message = message


class CoreuseServer:
    def __init__(self):
        self.proc = None
        self.buf = b""
        self.next_id = 1
        self.tools = {}          # name -> tool dict from tools/list
        self.server_info = {}
        self.initialize_response = None
        self.call_count = 0
        self.recorded_call_count = 0
        self.phase = "warmup"     # warmup | setup | recorded | outlier_retry | micro
        self.tool_latencies = {}  # tool -> [ms,...] RECORDED PHASE ONLY
        self.call_log = []        # all phases {tool, ms, ok, app, error, phase, args}
        self.stderr_lines = []
        self.restarts = 0
        self.notifications = 0

    # ---------- transport ----------
    def start(self):
        self.buf = b""
        self.proc = subprocess.Popen(
            [SERVER_BIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE)
        t = threading.Thread(target=self._drain_stderr, daemon=True)
        t.start()
        init = self._request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "bench-coreuse", "version": "1.0"},
        }, timeout=CALL_TIMEOUT)
        self.initialize_response = init
        if isinstance(init, dict):
            self.server_info = init.get("result", {}).get("serverInfo", {}) if isinstance(init.get("result"), dict) else {}
        self._notify("notifications/initialized", {})
        listed = self._request("tools/list", {}, timeout=CALL_TIMEOUT)
        result = listed.get("result", {}) if isinstance(listed, dict) else {}
        tools_list = result.get("tools", []) if isinstance(result, dict) else []
        self.tools = {}
        for tool in tools_list:
            if isinstance(tool, dict) and tool.get("name"):
                self.tools[tool["name"]] = tool
        print(f"[server] started pid={self.proc.pid} tools={len(self.tools)}: {sorted(self.tools)}", flush=True)
        for name in sorted(self.tools):
            print(f"[tool] {name} schema={snippet(json.dumps(self.tools[name].get('inputSchema', {})), 700)}", flush=True)
        return self.tools

    def _drain_stderr(self):
        try:
            while self.proc and self.proc.stderr:
                line = self.proc.stderr.readline()
                if not line:
                    break
                try:
                    self.stderr_lines.append(line.decode("utf-8", "replace").rstrip())
                except Exception:
                    pass
                if len(self.stderr_lines) > 2000:
                    self.stderr_lines = self.stderr_lines[-1000:]
        except Exception:
            pass

    def stop(self, kill=False):
        if not self.proc:
            return
        try:
            if kill:
                self.proc.kill()
            else:
                try:
                    if self.proc.stdin:
                        self.proc.stdin.close()
                except Exception:
                    pass
                try:
                    self.proc.wait(timeout=5)
                    return
                except Exception:
                    self.proc.kill()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                pass
        except Exception:
            pass
        finally:
            self.proc = None

    def restart(self):
        self.restarts += 1
        print(f"[server] restarting (#{self.restarts})", flush=True)
        self.stop(kill=True)
        time.sleep(0.5)
        self.start()

    def _send(self, obj):
        if not self.proc or not self.proc.stdin:
            raise ToolError("transport", "server process not running")
        data = (json.dumps(obj) + "\n").encode("utf-8")
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def _notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _readline_deadline(self, deadline):
        """Return one newline-terminated line (bytes) or raise CallTimeout."""
        fd = self.proc.stdout.fileno()
        while True:
            idx = self.buf.find(b"\n")
            if idx >= 0:
                line = self.buf[:idx]
                self.buf = self.buf[idx + 1:]
                return line
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CallTimeout("timed out waiting for response line")
            r, _, _ = select.select([fd], [], [], min(remaining, 1.0))
            if r:
                chunk = os.read(fd, 65536)
                if not chunk:
                    raise ToolError("transport", f"server stdout EOF; stderr tail: {snippet(self.stderr_lines[-5:], 500)}")
                self.buf += chunk

    def _request(self, method, params, timeout=CALL_TIMEOUT):
        req_id = self.next_id
        self.next_id += 1
        deadline = time.monotonic() + timeout
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        while True:
            line = self._readline_deadline(deadline)
            if not line.strip():
                continue
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except Exception:
                continue
            if isinstance(msg, dict) and msg.get("id") == req_id:
                return msg
            # notification or unrelated message: count and keep waiting
            self.notifications += 1

    # ---------- tools/call ----------
    def call_tool(self, tool, args, app_label=None, timeout=CALL_TIMEOUT):
        started = time.monotonic()
        self.call_count += 1
        if self.phase == "recorded":
            self.recorded_call_count += 1
        ms = None
        try:
            resp = self._request("tools/call", {"name": tool, "arguments": args}, timeout=timeout)
            ms = (time.monotonic() - started) * 1000.0
            (self.tool_latencies.setdefault(tool, []).append(round(ms, 2)) if self.phase == "recorded" else None)
            if isinstance(resp, dict) and resp.get("error"):
                err = snippet(json.dumps(resp["error"]), 800)
                self.call_log.append({"tool": tool, "app": app_label, "ms": round(ms, 2), "ok": False, "error": err, "phase": self.phase, "args": args})
                raise ToolError(tool, err)
            result = resp.get("result", {}) if isinstance(resp, dict) else {}
            if isinstance(result, dict) and result.get("isError"):
                err = snippet(extract_text(result), 800)
                self.call_log.append({"tool": tool, "app": app_label, "ms": round(ms, 2), "ok": False, "error": err, "phase": self.phase, "args": args})
                raise ToolError(tool, err)
            self.call_log.append({"tool": tool, "app": app_label, "ms": round(ms, 2), "ok": True, "phase": self.phase, "args": args})
            return parse_payload(result), result
        except CallTimeout:
            ms = (time.monotonic() - started) * 1000.0
            (self.tool_latencies.setdefault(tool, []).append(round(ms, 2)) if self.phase == "recorded" else None)
            self.call_log.append({"tool": tool, "app": app_label, "ms": round(ms, 2), "ok": False,
                                  "phase": self.phase, "args": args,
                                  "error": f"TIMEOUT after {timeout}s"})
            # kill wedged server immediately; caller marks app FAIL then restarts
            try:
                self.stop(kill=True)
            except Exception:
                pass
            raise
        except ToolError:
            if ms is None:
                ms = (time.monotonic() - started) * 1000.0
                # error-path latency may already be recorded; avoid double count check
                # (ToolError raised above already appended latency; transport errors not)
                if not self.call_log or self.call_log[-1].get("tool") != tool or self.call_log[-1].get("ms") != round(ms, 2):
                    pass
            raise


def extract_text(result):
    if not isinstance(result, dict):
        return str(result)
    parts = []
    for item in result.get("content", []) or []:
        if isinstance(item, dict):
            if item.get("type") == "text" and "text" in item:
                parts.append(str(item["text"]))
            elif "text" in item:
                parts.append(str(item["text"]))
            else:
                parts.append(json.dumps(item))
        else:
            parts.append(str(item))
    if parts:
        return "\n".join(parts)
    if "structuredContent" in result:
        return json.dumps(result["structuredContent"])
    return json.dumps(result)


def parse_payload(result):
    if isinstance(result, dict) and "structuredContent" in result and result["structuredContent"] is not None:
        sc = result["structuredContent"]
        # prefer structured, but if text carries a richer JSON snapshot, merge info via text fallback later
        text = extract_text(result)
        parsed_text = try_json(text)
        if isinstance(parsed_text, dict) and parsed_text and isinstance(sc, dict):
            # if structured is thin (e.g. just ok), prefer parsed text payload
            if len(str(sc)) < len(text) and ("elements" in parsed_text or "windows" in parsed_text):
                return parsed_text
        return sc
    text = extract_text(result)
    parsed = try_json(text)
    if parsed is not None:
        return parsed
    return {"_text": text}


def try_json(text):
    if not isinstance(text, str):
        return None
    t = text.strip()
    if not t:
        return None
    try:
        return json.loads(t)
    except Exception:
        return None


def flatten(payload):
    if isinstance(payload, str):
        return payload
    try:
        return json.dumps(payload, ensure_ascii=False)
    except Exception:
        return str(payload)


def walk_dicts(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk_dicts(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk_dicts(item)


LABEL_KEYS = ["label", "name", "title", "value", "text", "description",
              "ax_label", "axLabel", "accessibility_label", "identifier"]
ID_KEYS = ["id", "element_id", "elementId", "ref", "ax_id", "axId"]
ROLE_KEYS = ["role", "type", "kind", "ax_role", "axRole"]


def elem_label(d):
    for k in LABEL_KEYS:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def elem_role(d):
    for k in ROLE_KEYS:
        v = d.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def elem_id_of(d):
    for k in ID_KEYS:
        v = d.get(k)
        if isinstance(v, (str, int)) and str(v).strip():
            return v
    return None


def parse_elements(payload):
    """Return list of {id, role, label, raw} dicts found in payload trees."""
    out = []
    if isinstance(payload, str):
        return out
    for d in walk_dicts(payload):
        lab = elem_label(d)
        role = elem_role(d)
        eid = elem_id_of(d)
        if lab or role or eid:
            # heuristics: looks like an element if it has role+label or an id
            if (role and lab) or eid is not None:
                out.append({"id": eid, "role": role, "label": lab, "raw": d})
    # de-dupe by (id,label,role)
    seen = set()
    uniq = []
    for e in out:
        key = (str(e["id"]), e["label"], e["role"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(e)
    return uniq


def count_windows(payload):
    """Return (count, method)."""
    if isinstance(payload, str):
        n = len(re.findall(r"AXWindow|\bWindow\b", payload))
        return n, "text-count"
    for d in walk_dicts(payload):
        w = d.get("windows")
        if isinstance(w, list):
            return len(w), "windows-list"
    elems = parse_elements(payload)
    n = sum(1 for e in elems if "window" in e["role"].lower())
    if n:
        return n, "element-role-window"
    flat = flatten(payload)
    n = flat.count("AXWindow")
    if n:
        return n, "flat-AXWindow"
    return 0, "none-found"


def find_snippet_around(flat, needle, before=60, after=120):
    idx = flat.lower().find(needle.lower())
    if idx < 0:
        return None
    return flat[max(0, idx - before): idx + len(needle) + after]


# ---------- adaptive arg helpers ----------
class Ctx:
    def __init__(self, server, app_name, bundle):
        self.server = server
        self.app_name = app_name
        self.bundle = bundle
        self.calls_start = server.call_count
        self.mech = {
            "launch": None,
            "snapshot": None,
            "targeting": [],       # e.g. ["match", "element_id"]
            "return_state": "no",  # yes/no/mixed
            "press_key_forms": [],
            "type_text_form": None,
            "set_value_form": None,
            "quit_form": None,
            "hover": None,
            "clicks": [],
        }
        self.notes = []
        self.last_snapshot = None
        self.last_snapshot_flat = ""

    @property
    def calls(self):
        return self.server.call_count - self.calls_start

    def note(self, s):
        self.notes.append(s)
        print(f"  [{self.app_name}] {s}", flush=True)

    def schema_props(self, tool):
        t = self.server.tools.get(tool, {})
        schema = t.get("inputSchema", {}) if isinstance(t, dict) else {}
        props = schema.get("properties", {}) if isinstance(schema, dict) else {}
        return props if isinstance(props, dict) else {}

    def adapt(self, tool, candidate):
        """Filter candidate keys to schema properties when schema lists any."""
        props = self.schema_props(tool)
        if not props:
            return dict(candidate)
        return {k: v for k, v in candidate.items() if k in props}

    def match_obj(self, tool, query, role=None, subrole=None, index=None):
        props = self.schema_props(tool)
        mprops = {}
        mp = props.get("match", {})
        if isinstance(mp, dict):
            mprops = mp.get("properties", {}) if isinstance(mp.get("properties"), dict) else {}
        m = {"query": query}
        if role is not None:
            m["role"] = role
        if subrole is not None:
            m["subrole"] = subrole
        if index is not None:
            m["index"] = index
        if mprops:
            m = {k: v for k, v in m.items() if k in mprops}
            if "query" not in m and query is not None:
                # query key name may differ; keep original if schema has no query prop known
                m["query"] = query
        return m

    # ---------- primitive wrappers (record mechanisms) ----------
    def launch(self):
        tool = "launch_app"
        if tool not in self.server.tools:
            raise ToolError(tool, "tool not present in tools/list")
        props = self.schema_props(tool)
        attempts = []
        if "bundle_id" in props or "bundleId" in props:
            key = "bundle_id" if "bundle_id" in props else "bundleId"
            attempts.append((f"{key}={self.bundle}", {key: self.bundle}))
        if "app" in props:
            attempts.append((f"app={self.bundle}", {"app": self.bundle}))
            attempts.append((f"app={self.app_name}", {"app": self.app_name}))
        if "name" in props:
            attempts.append((f"name={self.app_name}", {"name": self.app_name}))
        if "bundle" in props:
            attempts.append((f"bundle={self.bundle}", {"bundle": self.bundle}))
        if not attempts:
            attempts.append((f"bundle_id={self.bundle}", {"bundle_id": self.bundle}))
            attempts.append((f"app={self.bundle}", {"app": self.bundle}))
        errors = []
        for form, args in attempts:
            try:
                payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
                self.mech["launch"] = f"launch_app({form})"
                self.note(f"launch ok via {form}; payload={snippet(flatten(payload), 300)}")
                return payload
            except ToolError as e:
                errors.append(f"{form}: {snippet(e.message, 300)}")
                continue
        raise ToolError(tool, "all launch forms failed: " + " | ".join(errors))

    def get_state(self, query=None, full=False, max_elements=1000, label="snapshot"):
        tool = "get_app_state"
        if tool not in self.server.tools:
            raise ToolError(tool, "tool not present")
        props = self.schema_props(tool)
        attempts = []
        base = {}
        if "app" in props:
            attempts.append((f"app={self.bundle}", self.bundle))
            attempts.append((f"app={self.app_name}", self.app_name))
        elif "bundle_id" in props:
            attempts.append((f"bundle_id={self.bundle}", self.bundle))
        elif "name" in props:
            attempts.append((f"name={self.app_name}", self.app_name))
        if not attempts:
            attempts.append((f"app={self.bundle}", self.bundle))
        errors = []
        for form, appval in attempts:
            cand = {"app": appval, "bundle_id": appval, "name": appval}
            if "max_elements" in props:
                cand["max_elements"] = max_elements
            if "maxElements" in props:
                cand["maxElements"] = max_elements
            if "full" in props:
                cand["full"] = full
            if full and "interactive_only" in props:
                cand["interactive_only"] = False
            if "force_fresh" in props:
                cand["force_fresh"] = True
            if query is not None and "query" in props:
                cand["query"] = query
            args = self.adapt(tool, cand)
            # adapt may drop 'app' if prop named differently; ensure primary key present
            if not args:
                args = {"app": appval}
            try:
                payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
                self.mech["snapshot"] = f"get_app_state({form}, full={full if 'full' in props else 'n/a'})"
                self.last_snapshot = payload
                self.last_snapshot_flat = flatten(payload)
                return payload
            except ToolError as e:
                errors.append(f"{form}: {snippet(e.message, 300)}")
                continue
        raise ToolError(tool, f"get_app_state failed ({label}): " + " | ".join(errors))

    def _return_state_args(self, tool, args):
        props = self.schema_props(tool)
        if "return_state" in props:
            args["return_state"] = True
            return True
        return False

    def click_match(self, queries, role=None, confirm=False):
        """queries: str or list of candidate query strings (tried in order)."""
        tool = "click"
        if tool not in self.server.tools:
            raise ToolError(tool, "tool not present")
        if isinstance(queries, str):
            queries = [queries]
        errors = []
        for q in queries:
            for role_try in ([role] if role else [None, "Button", "AXButton"]):
                idx_options = [None]
                ii = 0
                while ii < len(idx_options):
                    idx_try = idx_options[ii]
                    ii += 1
                    form = f"match.query={q!r}" + (f",role={role_try}" if role_try else "") + (f",index={idx_try}" if idx_try is not None else "") + (",confirm=true" if confirm else "")
                    cand = {"app": self.bundle, "name": self.app_name}
                    cand["match"] = self.match_obj(tool, q, role=role_try, index=idx_try)
                    if confirm:
                        cand["confirm"] = True
                    args = self.adapt(tool, cand)
                    if "match" not in args:
                        args["match"] = cand["match"]
                    if confirm and "confirm" in self.schema_props(tool):
                        args["confirm"] = True
                    used_rs = self._return_state_args(tool, args)
                    try:
                        payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
                        self.mech["clicks"].append(form)
                        if "match" not in self.mech["targeting"]:
                            self.mech["targeting"].append("match")
                        self.mech["return_state"] = "yes" if used_rs else self.mech["return_state"]
                        self.note(f"click ok via {form} return_state={used_rs}")
                        if used_rs and isinstance(payload, (dict, str)) and flatten(payload).strip('{}" '):
                            if "element" in flatten(payload).lower() or "window" in flatten(payload).lower():
                                self.last_snapshot = payload
                                self.last_snapshot_flat = flatten(payload)
                        return payload
                    except ToolError as e:
                        errors.append(f"{form}: {snippet(e.message, 200)}")
                        if "MATCH_AMBIGUOUS" in str(e.message) and idx_try is None:
                            idx_options.append(0)
                        continue
        raise ToolError(tool, "click_match failed: " + " | ".join(errors[-8:]))

    def click_element(self, element_id):
        tool = "click"
        cand = {"app": self.bundle, "name": self.app_name, "element_id": element_id}
        args = self.adapt(tool, cand)
        if "element_id" not in args and "id" in self.schema_props(tool):
            args["id"] = element_id
        used_rs = self._return_state_args(tool, args)
        payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
        self.mech["clicks"].append(f"element_id={element_id}")
        if "element_id" not in self.mech["targeting"]:
            self.mech["targeting"].append("element_id")
        self.mech["return_state"] = "yes" if used_rs else self.mech["return_state"]
        self.note(f"click ok via element_id={element_id} return_state={used_rs}")
        return payload

    def press_key_named(self, key_label, key_value, keys_list, confirm=None):
        """key_label: short name for recording; tries key-form and keys-form per schema."""
        tool = "press_key"
        if tool not in self.server.tools:
            raise ToolError(tool, "tool not present")
        props = self.schema_props(tool)
        attempts = []
        if "key" in props or not props:
            cand = {"key": key_value, "app": self.bundle, "name": self.app_name}
            if confirm is not None and "confirm" in props:
                cand["confirm"] = confirm
            attempts.append((f"key={key_value!r}" + (f",confirm={confirm}" if confirm is not None else ""), cand))
        if "keys" in props:
            cand2 = {"keys": keys_list, "app": self.bundle, "name": self.app_name}
            if confirm is not None and "confirm" in props:
                cand2["confirm"] = confirm
            attempts.append((f"keys={keys_list}", cand2))
        if not attempts:
            # fall back to both guesses
            attempts.append((f"key={key_value!r}", {"key": key_value, "app": self.bundle}))
            attempts.append((f"keys={keys_list}", {"keys": keys_list, "app": self.bundle}))
        errors = []
        for form, cand in attempts:
            args = self.adapt(tool, cand)
            if not args:
                args = cand
            try:
                payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
                self.mech["press_key_forms"].append(f"{key_label}:{form}")
                self.note(f"press_key {key_label} ok via {form}")
                return payload
            except ToolError as e:
                errors.append(f"{form}: {snippet(e.message, 250)}")
        raise ToolError(tool, f"press_key {key_label} failed: " + " | ".join(errors))

    def press_cmd_q(self):
        return self.press_key_named("cmd+q", "cmd+q", ["cmd", "q"], confirm=True)

    def press_return(self):
        errors = []
        for val, keys in [("Return", ["Return"]), ("Enter", ["Enter"]), ("return", ["return"])]:
            try:
                return self.press_key_named("Return", val, keys, confirm=False)
            except ToolError as e:
                errors.append(snippet(e.message, 200))
        raise ToolError("press_key", "Return failed: " + " | ".join(errors))

    def type_text(self, text, element_id=None):
        tool = "type_text"
        if tool not in self.server.tools:
            raise ToolError(tool, "tool not present")
        props = self.schema_props(tool)
        cand = {"app": self.bundle, "name": self.app_name}
        if "text" in props or not props:
            cand["text"] = text
        elif "string" in props:
            cand["string"] = text
        elif "value" in props:
            cand["value"] = text
        else:
            cand["text"] = text
        if element_id is not None:
            if "element_id" in props:
                cand["element_id"] = element_id
            elif "id" in props:
                cand["id"] = element_id
        args = self.adapt(tool, cand)
        if "text" not in args and "string" not in args and "value" not in args:
            args["text"] = text
        payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
        formkey = next((k for k in ("text", "string", "value") if k in args), "?")
        self.mech["type_text_form"] = f"type_text({formkey}=..., element_id={element_id is not None})"
        self.note(f"type_text ok len={len(text)}")
        return payload

    def set_value(self, value, element_id=None, match_query=None, match_role=None):
        tool = "set_value"
        if tool not in self.server.tools:
            raise ToolError(tool, "tool not present")
        props = self.schema_props(tool)
        cand = {"app": self.bundle, "name": self.app_name}
        if "value" in props or not props:
            cand["value"] = value
        elif "text" in props:
            cand["text"] = value
        if element_id is not None and "element_id" in props:
            cand["element_id"] = element_id
        elif element_id is not None and "id" in props:
            cand["id"] = element_id
        if match_query is not None and "match" in props:
            cand["match"] = self.match_obj(tool, match_query, role=match_role)
        args = self.adapt(tool, cand)
        if "value" not in args and "text" not in args:
            args["value"] = value
        payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
        via = []
        if element_id is not None:
            via.append(f"element_id={element_id}")
            if "element_id" not in self.mech["targeting"] and "element_id" not in args:
                pass
            if "element_id" in args or "id" in args:
                if "element_id" not in self.mech["targeting"]:
                    self.mech["targeting"].append("element_id")
        if match_query is not None and "match" in args:
            via.append(f"match.query={match_query!r}")
            if "match" not in self.mech["targeting"]:
                self.mech["targeting"].append("match")
        self.mech["set_value_form"] = "set_value(" + ",".join(via or ["app-level"]) + ")"
        self.note(f"set_value ok via {self.mech['set_value_form']}")
        return payload

    def close_window(self, window_index=0):
        tool = "close_window"
        if tool not in self.server.tools:
            raise ToolError(tool, "tool not present")
        props = self.schema_props(tool)
        cand = {"app": self.bundle, "name": self.app_name}
        if "window_index" in props:
            cand["window_index"] = window_index
        elif "index" in props:
            cand["index"] = window_index
        elif "window" in props:
            cand["window"] = window_index
        args = self.adapt(tool, cand)
        if not args:
            args = {"app": self.bundle}
        payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
        self.mech["quit_form"] = f"close_window({args})"
        self.note(f"close_window ok {args}")
        return payload

    def hover(self, match_query=None, element_id=None):
        # find a hover-ish tool
        tool = None
        for cand_name in ("hover", "hover_element", "move_to_element", "move_mouse"):
            if cand_name in self.server.tools:
                tool = cand_name
                break
        if tool is None:
            for name in self.server.tools:
                if "hover" in name.lower():
                    tool = name
                    break
        if tool is None:
            self.mech["hover"] = "unavailable (no hover tool in tools/list)"
            self.note("hover unavailable: no hover tool")
            return None
        props = self.schema_props(tool)
        errors = []
        attempts = []
        if match_query is not None:
            cand = {"app": self.bundle, "name": self.app_name}
            if "match" in props:
                cand["match"] = self.match_obj(tool, match_query)
            if "query" in props:
                cand["query"] = match_query
            attempts.append((f"match.query={match_query!r}", cand))
            cand0 = {"app": self.bundle, "name": self.app_name}
            if "match" in props:
                cand0["match"] = self.match_obj(tool, match_query, index=0)
            if "query" in props:
                cand0["query"] = match_query
            attempts.append((f"match.query={match_query!r},index=0", cand0))
        if element_id is not None:
            cand = {"app": self.bundle, "name": self.app_name}
            if "element_id" in props:
                cand["element_id"] = element_id
            elif "id" in props:
                cand["id"] = element_id
            attempts.append((f"element_id={element_id}", cand))
        if not attempts:
            cand = {"app": self.bundle, "name": self.app_name}
            attempts.append(("app-only", cand))
        for form, cand in attempts:
            args = self.adapt(tool, cand)
            if not args:
                args = {"app": self.bundle}
            try:
                payload, _ = self.server.call_tool(tool, args, app_label=self.app_name)
                self.mech["hover"] = f"{tool}({form}) ok"
                self.note(f"hover ok via {tool}({form})")
                return payload
            except ToolError as e:
                errors.append(f"{form}: {snippet(e.message, 250)}")
        self.mech["hover"] = f"{tool} attempted, failed: " + " | ".join(errors)
        self.note(f"hover via {tool} failed (recorded, non-fatal): {errors}")
        return None

    def quit_app(self, pkill_name=None, exact=False, dialog_candidates=None):
        """cmd+q via press_key confirm:true; fallbacks. Returns quit_form string."""
        errors = []
        if "press_key" in self.server.tools:
            try:
                self.press_cmd_q()
                self.mech["quit_form"] = "press_key key='cmd+q' confirm=true"
                time.sleep(0.8)
                if dialog_candidates:
                    self._handle_save_dialog(dialog_candidates)
                return self.mech["quit_form"]
            except ToolError as e:
                errors.append(f"press_key cmd+q: {snippet(e.message, 300)}")
        if "close_window" in self.server.tools:
            try:
                self.close_window(0)
                self.mech["quit_form"] = "close_window(window_index=0)"
                time.sleep(0.8)
                if dialog_candidates:
                    self._handle_save_dialog(dialog_candidates)
                return self.mech["quit_form"]
            except ToolError as e:
                errors.append(f"close_window: {snippet(e.message, 300)}")
        self.mech["quit_form"] = "FAILED (" + " | ".join(errors) + ")"
        self.note(f"quit via server failed: {errors}")
        return self.mech["quit_form"]

    def _handle_save_dialog(self, candidates):
        try:
            payload = self.get_state(full=True, label="post-quit dialog check")
        except Exception as e:
            self.note(f"post-quit snapshot unavailable (app may have closed): {snippet(e, 250)}")
            return
        flat = flatten(payload)
        low = flat.lower()
        hit = [c for c in candidates if c.lower() in low]
        # Prefer exact button labels actually present in the snapshot over flat substring hits
        # (e.g. a "Delete" menu item elsewhere in the tree is not the dialog button).
        elems = parse_elements(payload)
        button_labels = []
        for e in elems:
            if "button" in e["role"].lower() and e["label"]:
                button_labels.append(e["label"])
        exact = [lab for lab in button_labels if lab in candidates]
        self.note(f"post-quit button labels={button_labels[:20]} exact_dialog_candidates={exact}")
        saveish = bool(exact) or ("don’t save" in low or "don't save" in low or "discard" in low
                   or "save?" in low or "unsaved" in low)
        if exact:
            try:
                # Delete/Don't Save is destructive: server returns SAFETY_CONFIRM_REQUIRED without confirm=true.
                # Task explicitly instructs discarding, so confirm is intended here.
                self.click_match(exact, role="Button", confirm=True)
                time.sleep(0.8)
                self.mech["quit_form"] += f"; save-dialog dismissed via click match {exact[0]!r} role=Button"
            except Exception as e:
                self.note(f"save-dialog exact-button click failed: {snippet(e, 400)}")
                try:
                    self.click_match(candidates)
                    time.sleep(0.8)
                except Exception as e2:
                    self.note(f"save-dialog fallback click failed: {snippet(e2, 300)}")
        elif saveish:
            self.note(f"save dialog likely present; candidates hit={hit}")
            try:
                self.click_match(candidates)
                time.sleep(0.8)
            except Exception as e:
                self.note(f"save-dialog click failed: {snippet(e, 300)}")
        else:
            self.note("no save dialog detected in post-quit snapshot")


def find_button_label(ctx, wanted_exact, wanted_contains=None):
    """Search last snapshot elements for a button-ish element label."""
    elems = parse_elements(ctx.last_snapshot)
    wn = [w.lower() for w in wanted_exact]
    for e in elems:
        lab = (e["label"] or "").strip()
        if lab.lower() in wn:
            return lab
    if wanted_contains:
        for e in elems:
            lab = (e["label"] or "").strip()
            for wc in wanted_contains:
                if wc.lower() == lab.lower() or wc.lower() in lab.lower():
                    return lab
    return None


def calculator_display_elements(payload):
    """Text-ish (non-button) elements with their label/value, for evidence."""
    out = []
    for e in parse_elements(payload):
        role = e["role"].lower()
        if "button" in role:
            continue
        raw = e["raw"] if isinstance(e["raw"], dict) else {}
        vals = {k: str(raw.get(k, "")).strip() for k in ("value", "label", "name", "title", "text", "description")}
        vals = {k: v for k, v in vals.items() if v}
        if vals:
            out.append(f"role={e['role']} {vals}")
    return out


def calculator_display_value(payload):
    elems = parse_elements(payload)
    for e in elems:
        lab = (e["label"] or "").strip()
        role = e["role"].lower()
        raw = e["raw"] if isinstance(e["raw"], dict) else {}
        vals = [str(raw.get(k, "")).strip() for k in ("value", "label", "name", "title", "text")]
        if any(v in ("15", "15.0") for v in vals):
            return f"element role={e['role']} label={lab!r} raw={snippet(json.dumps(raw), 300)}"
        # expression/readout strings containing standalone 15, on non-button elements only
        if "button" not in role:
            for v in vals:
                if re.search(r"(?<![\d.])15(?:\.0)?(?![\d.])", v):
                    return f"text-element role={e['role']} field={v!r} raw={snippet(json.dumps(raw), 300)}"
        if lab in ("15", "15.0") and ("static" in role or "text" in role or "display" in role or role == ""):
            return f"element role={e['role']} label={lab!r}"
    flat = flatten(payload)
    # strict fallback: only a value/title/label field literally equal to 15 counts
    # (avoids false positives like element id "e15")
    m = re.search(r'"(?:value|title|label|name|text|description)"\s*:\s*"15(?:\.0)?"', flat)
    if m:
        return "flat value-field-15: " + snippet(flat[max(0, m.start()-60):m.start()+80], 300)
    return None


# ---------- per-app tasks ----------
def task_calculator(server):
    ctx = Ctx(server, "Calculator", "com.apple.calculator")
    ctx.launch()
    time.sleep(1.2)
    # bring to front if activate_app exists (launch payload showed is_active=false)
    if "activate_app" in server.tools:
        try:
            cand = server.tools.get("activate_app", {})
            args = ctx.adapt("activate_app", {"app": ctx.bundle, "bundle_id": ctx.bundle})
            if not args:
                args = {"app": ctx.bundle}
            server.call_tool("activate_app", args, app_label=ctx.app_name)
            ctx.mech["activate"] = f"activate_app(app={ctx.bundle}) ok"
            ctx.note(f"activate_app ok {args}")
            time.sleep(0.5)
        except ToolError as e:
            ctx.mech["activate"] = f"activate_app failed: {snippet(e.message, 250)}"
            ctx.note(f"activate_app failed (continuing): {snippet(e.message, 250)}")
    ctx.get_state()
    # derive button labels from snapshot where possible
    def btn(exact, contains):
        lab = find_button_label(ctx, exact, contains)
        return lab if lab else None
    seven = btn(["7"], ["7"]) or "7"
    add = btn(["Add", "+"], ["Add", "+"]) or "Add"
    eight = btn(["8"], ["8"]) or "8"
    equals = btn(["Equals", "="], ["Equals", "="]) or "Equals"
    ctx.note(f"button labels from snapshot: 7={seven!r} add={add!r} 8={eight!r} equals={equals!r}")

    def run_sequence(tag):
        ctx.note(f"sequence {tag}: {seven!r} -> {add!r} -> {eight!r} -> {equals!r}")
        ctx.click_match(seven)
        time.sleep(0.4)
        ctx.click_match([add, "Add", "+", "Plus"] if add == "Add" else [add, "Add", "+"])
        time.sleep(0.4)
        ctx.click_match(eight)
        time.sleep(0.4)
        ctx.click_match([equals, "Equals", "="] if equals == "Equals" else [equals, "="])
        time.sleep(1.0)
        # full=True (+interactive_only=False, force_fresh): default snapshot may omit/cache the static display
        p = ctx.get_state(full=True)
        d = calculator_display_value(p)
        disp_elems = calculator_display_elements(p)
        ctx.note(f"sequence {tag} display_elements(non-button text-ish, first 25): {disp_elems[:25]}")
        return d, disp_elems

    disp, disp_elems = run_sequence("attempt1")
    retried = False
    if not disp:
        retried = True
        ctx.note("attempt1 display 15 not found; clearing (All Clear/AC) and retrying sequence once")
        try:
            ctx.click_match(["All Clear", "AC", "Clear"])
            time.sleep(0.5)
        except ToolError as e:
            ctx.note(f"All Clear click failed (continuing to retry): {snippet(e.message, 250)}")
        disp, disp_elems2 = run_sequence("attempt2-after-clear")
        disp_elems = disp_elems2
    ctx.quit_app()
    if disp:
        return True, f"7+8=15 verified in read-back (retried_after_clear={retried}): {disp}; display_elements_sample={disp_elems[:6]}", ctx
    flat = ctx.last_snapshot_flat
    sn = find_snippet_around(flat, "15")
    return False, f"display 15 NOT found in fresh full read-back after retry={retried}. text-ish elements={disp_elems[:15]}; snippet around first '15': {sn}", ctx


def task_textedit(server, marker):
    ctx = Ctx(server, "TextEdit", "com.apple.TextEdit")
    ctx.launch()
    time.sleep(1.2)
    ctx.get_state()
    # new document
    new_ok = False
    if "press_key" in server.tools:
        try:
            ctx.press_key_named("cmd+n", "cmd+n", ["cmd", "n"], confirm=False)
            new_ok = True
        except ToolError as e:
            ctx.note(f"cmd+n failed ({snippet(e.message, 250)}); trying New button")
    if not new_ok:
        try:
            ctx.click_match(["New", "New Document"])
        except ToolError as e:
            ctx.note(f"New click failed: {snippet(e.message, 250)} (continuing - a doc may already be open)")
    time.sleep(0.8)
    ctx.get_state()
    # type marker
    typed = False
    type_err = None
    try:
        ctx.type_text(marker)
        typed = True
    except ToolError as e:
        type_err = snippet(e.message, 400)
        ctx.note(f"type_text(app-level) failed: {type_err}; trying element-targeted typing")
        elems = parse_elements(ctx.last_snapshot)
        target = None
        for e in elems:
            r = e["role"].lower()
            if "text" in r and ("area" in r or "field" in r or "view" in r or "AXText" in e["role"]):
                if e["id"] is not None:
                    target = e["id"]
                    break
        if target is None:
            for e in elems:
                if e["id"] is not None and ("text" in e["role"].lower()):
                    target = e["id"]
                    break
        ctx.note(f"typing target element_id={target}")
        ctx.type_text(marker, element_id=target)
        typed = True
    time.sleep(0.8)
    payload = ctx.get_state(full=True)
    flat = flatten(payload)
    found = marker in flat
    sn = find_snippet_around(flat, marker) if found else None
    ctx.quit_app(dialog_candidates=["Don't Save", "Don’t Save", "Delete", "Discard"])
    if found and typed:
        return True, f"marker {marker!r} found in fresh get_app_state(full=True): {snippet(sn, 400)}", ctx
    return False, f"marker {marker!r} typed={typed} found_in_snapshot={found}" + (f" type_err={type_err}" if type_err else "") + f"; snippet={snippet(sn,400) if sn else 'none'}", ctx


def task_finder(server):
    ctx = Ctx(server, "Finder", "com.apple.finder")
    ctx.launch()
    time.sleep(1.0)
    p1 = ctx.get_state()
    w1, m1 = count_windows(p1)
    # hover a toolbar button if hover tool exists
    elems = parse_elements(p1)
    hover_target_label = None
    for e in elems:
        if "button" in e["role"].lower() and e["label"]:
            hover_target_label = e["label"]
            break
    if hover_target_label is None:
        hover_target_label = "Back"
    ctx.hover(match_query=hover_target_label)
    if "POLICY_DENIED" in str(ctx.mech.get("hover") or ""):
        ctx.note("hover POLICY_DENIED = unsupported on this app (not a failure per protocol)")
    time.sleep(0.5)
    p2 = ctx.get_state()
    w2, m2 = count_windows(p2)
    ok = w1 >= 1 and w2 >= 1
    detail = (f"windows snapshot1={w1} ({m1}), snapshot2={w2} ({m2}); "
              f"hover={ctx.mech.get('hover')}; hover_target={hover_target_label!r}")
    return ok, detail, ctx


def task_safari(server):
    ctx = Ctx(server, "Safari", "com.apple.Safari")
    ctx.launch()
    time.sleep(2.0)
    ctx.get_state()
    url = "https://example.com"
    nav_ok = False
    nav_detail = ""
    # Preferred: cmd+l, type, Return
    try:
        ctx.press_key_named("cmd+l", "cmd+l", ["cmd", "l"], confirm=False)
        time.sleep(0.5)
        ctx.type_text(url)
        time.sleep(0.3)
        ctx.press_return()
        nav_ok = True
        nav_detail = "cmd+l + type_text(url) + Return"
    except ToolError as e:
        nav_detail = f"cmd+l/type/Return path failed: {snippet(e.message, 400)}"
        ctx.note(nav_detail)
    if not nav_ok:
        # fallback: set_value on address field then Return
        ctx.get_state()
        elems = parse_elements(ctx.last_snapshot)
        addr_id = None
        for e in elems:
            lab = e["label"].lower()
            role = e["role"].lower()
            if ("address" in lab or "url" in lab or "search" in lab) and ("field" in role or "text" in role or role == ""):
                addr_id = e["id"]
                break
        try:
            if addr_id is not None:
                ctx.set_value(url, element_id=addr_id)
            else:
                ctx.set_value(url, match_query="Address")
            ctx.press_return()
            nav_ok = True
            nav_detail += " | fallback set_value(address)+Return ok"
        except ToolError as e2:
            nav_detail += f" | fallback failed: {snippet(e2.message, 400)}"
    time.sleep(3.0)
    payload = ctx.get_state(full=True)
    flat = flatten(payload)
    has_example = "example" in flat.lower()
    sn = find_snippet_around(flat, "Example") or find_snippet_around(flat, "example.com")
    ctx.quit_app()
    if nav_ok and has_example:
        return True, f"navigated via {nav_detail}; 'Example' in read-back: {snippet(sn, 400)}", ctx
    return False, f"nav_ok={nav_ok} ({nav_detail}); has_example={has_example}; snippet={snippet(sn,400) if sn else 'none'}", ctx


def task_terminal(server):
    ctx = Ctx(server, "Terminal", "com.apple.Terminal")
    ctx.launch()
    time.sleep(1.5)
    # activate again if a launch/activate tool exists (launch_app re-call is harmless)
    p1 = ctx.get_state()
    w1, m1 = count_windows(p1)
    ctrlc_note = "not attempted"
    try:
        # try keys-form first for ctrl+c, then key-form (press_key_named tries schema-preferred order)
        try:
            ctx.press_key_named("ctrl+c(keys)", "ctrl+c", ["ctrl", "c"], confirm=False)
            ctrlc_note = "ctrl+c sent"
        except ToolError:
            ctrlc_note = "ctrl+c failed (both forms)"
    except Exception as e:
        ctrlc_note = f"ctrl+c error: {snippet(e, 200)}"
    ctx.type_text(f"echo {MARKER}")
    time.sleep(0.3)
    ctx.press_return()
    time.sleep(1.5)
    p2 = ctx.get_state(full=True)
    w2, m2 = count_windows(p2)
    flat2 = flatten(p2)
    marker_seen = MARKER in flat2
    ctx.quit_app()
    ok = (w2 >= 1)
    detail = (f"windows_before={w1}({m1}) windows_after={w2}({m2}); {ctrlc_note}; "
              f"echo {MARKER} sent via type_text+Return without server error; marker visible_in_snapshot={marker_seen}")
    return ok, detail, ctx


def task_calendar(server):
    ctx = Ctx(server, "Calendar", "com.apple.iCal")
    ctx.launch()
    time.sleep(1.5)
    p1 = ctx.get_state()
    w1, m1 = count_windows(p1)
    today_lab = find_button_label(ctx, ["Today"], ["Today"]) or "Today"
    ctx.click_match(today_lab)
    time.sleep(0.8)
    p2 = ctx.get_state(full=True)
    w2, m2 = count_windows(p2)
    flat = flatten(p2)
    today_visible = "today" in flat.lower()
    ctx.quit_app()
    ok = (w2 >= 1 and today_visible)
    return ok, f"windows_before={w1}({m1}) windows_after={w2}({m2}); Today visible={today_visible}; clicked query={today_lab!r}", ctx


def task_clock(server):
    ctx = Ctx(server, "Clock", "com.apple.clock")
    ctx.launch()
    time.sleep(1.5)
    p1 = ctx.get_state()
    w1, m1 = count_windows(p1)
    wc_lab = find_button_label(ctx, ["World Clock"], ["World Clock", "WorldClock"]) or "World Clock"
    ctx.click_match([wc_lab, "World Clock"])
    time.sleep(0.8)
    p2 = ctx.get_state(full=True)
    w2, m2 = count_windows(p2)
    flat = flatten(p2)
    wc_visible = "world clock" in flat.lower()
    ctx.quit_app()
    ok = (w2 >= 1)
    return ok, f"windows_before={w1}({m1}) windows_after={w2}({m2}); World Clock visible={wc_visible}; clicked query={wc_lab!r}", ctx


def task_dictionary(server):
    ctx = Ctx(server, "Dictionary", "com.apple.Dictionary")
    ctx.launch()
    time.sleep(1.5)
    ctx.get_state()
    searched = False
    search_detail = ""
    elems = parse_elements(ctx.last_snapshot)
    search_id = None
    search_label = None
    for e in elems:
        lab = e["label"].lower()
        role = e["role"].lower()
        if "search" in lab or "search" in role:
            if "field" in role or "text" in role or "search" in role:
                search_id = e["id"]
                search_label = e["label"]
                break
    if search_id is None:
        for e in elems:
            role = e["role"].lower()
            if "text" in role and "field" in role:
                search_id = e["id"]
                search_label = e["label"]
                break
    ctx.note(f"dictionary search field: id={search_id} label={search_label!r}")
    try:
        if search_id is not None:
            ctx.set_value("apple", element_id=search_id)
        else:
            ctx.set_value("apple", match_query="Search")
        searched = True
        search_detail = f"set_value('apple', element_id={search_id})" if search_id is not None else "set_value('apple', match='Search')"
    except ToolError as e:
        search_detail = f"set_value failed: {snippet(e.message, 300)}"
        ctx.note(search_detail + "; falling back to click+type")
        try:
            ctx.click_match(search_label or "Search")
            ctx.type_text("apple")
            searched = True
            search_detail += " | fallback click+type_text ok"
        except ToolError as e2:
            search_detail += f" | fallback failed: {snippet(e2.message, 300)}"
    if searched:
        try:
            ctx.press_return()
            search_detail += " | Return sent"
        except ToolError as e:
            search_detail += f" | Return failed: {snippet(e.message, 250)}"
    time.sleep(2.0)
    payload = ctx.get_state(full=True)
    flat = flatten(payload)
    low = flat.lower()
    apple_count = low.count("apple")
    sn = find_snippet_around(flat, "apple")
    # definition-ish evidence: apple appearing beyond the bare search field, or fruit/definition words nearby
    definition_words = ("fruit" in low or "noun" in low or "definition" in low)
    ctx.quit_app()
    ok = searched and apple_count >= 1
    detail = (f"search: {search_detail}; apple occurrences in read-back={apple_count}; "
              f"definition_words_present={definition_words}; snippet={snippet(sn, 500)}")
    return ok, detail, ctx


def task_system_settings(server):
    ctx = Ctx(server, "System Settings", "com.apple.systempreferences")
    ctx.launch()
    time.sleep(2.0)
    p = ctx.get_state()
    w, m = count_windows(p)
    # read-only: quit via cmd+q (no dialog expected) or close window; do not change settings
    ctx.quit_app()
    return (w >= 1), f"windows={w} ({m}); read-only snapshot ok; quit_form={ctx.mech.get('quit_form')}", ctx


def task_reminders(server):
    ctx = Ctx(server, "Reminders", "com.apple.reminders")
    ctx.launch()
    time.sleep(1.5)
    p1 = ctx.get_state()
    w1, m1 = count_windows(p1)
    flat1 = flatten(p1)
    today_present = "today" in flat1.lower()
    clicked = None
    if today_present:
        lab = find_button_label(ctx, ["Today"], ["Today"]) or "Today"
        try:
            ctx.click_match(lab)
            clicked = lab
            time.sleep(0.8)
        except ToolError as e:
            ctx.note(f"Today click failed: {snippet(e.message, 300)}")
    else:
        ctx.note("Today not present in first snapshot (list click skipped per spec 'if present')")
    p2 = ctx.get_state(full=True)
    w2, m2 = count_windows(p2)
    ctx.quit_app()
    ok = (w2 >= 1)
    return ok, f"windows_before={w1}({m1}) windows_after={w2}({m2}); Today_present={today_present}; clicked={clicked!r}", ctx


APP_TASKS = [
    ("Calculator", "com.apple.calculator", "Calculator", False, lambda s: task_calculator(s)),
    ("TextEdit", "com.apple.TextEdit", "TextEdit", False, lambda s: task_textedit(s, MARKER)),
    ("Finder", "com.apple.finder", None, False, lambda s: task_finder(s)),
    ("Safari", "com.apple.Safari", "Safari", False, lambda s: task_safari(s)),
    ("Terminal", "com.apple.Terminal", "Terminal", False, lambda s: task_terminal(s)),
    ("Calendar", "com.apple.iCal", "Calendar", False, lambda s: task_calendar(s)),
    ("Clock", "com.apple.clock", "Clock", False, lambda s: task_clock(s)),
    ("Dictionary", "com.apple.Dictionary", "Dictionary", False, lambda s: task_dictionary(s)),
    ("System Settings", "com.apple.systempreferences", None, False, lambda s: task_system_settings(s)),
    ("Reminders", "com.apple.reminders", "Reminders", False, lambda s: task_reminders(s)),
]

def rand_marker():
    return "COREUSE_REVIEW2_" + "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))


MARKER = rand_marker()  # reassigned per phase; APP_TASKS lambdas read the global at call time

BUNDLE_BY_APP = {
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

TOOL_NAME_MAPPING = {
    "launch_app": "launch",
    "get_app_state": "snapshot",
    "click": "click",
    "press_key": "press",
    "set_value": "set_value",
    "type_text": "type",
    "close_window": "quit",
    "hover": "hover",
    "screenshot": "screenshot",
    "activate_app": "activate",
}
# canonical median keys required by v2 spec -> source tool names (first match wins)
MEDIAN_SOURCES = {
    "snapshot": ["get_app_state"],
    "click": ["click"],
    "launch": ["launch_app"],
    "press": ["press_key"],
    "set_value": ["set_value"],
    "type": ["type_text"],
    "quit": ["close_window"],
    "hover": ["hover", "hover_element", "move_to_element", "move_mouse"],
    "screenshot": ["screenshot"],
    "activate": ["activate_app"],
    "check_permissions": ["check_permissions"],
}

RESULTS = {
    "server": "coreuse",
    "binary": SERVER_BIN,
    "binary_sha256": hashlib.sha256(open(SERVER_BIN,"rb").read()).hexdigest(),
    "server_binary": SERVER_BIN,
    "version": None,
    "protocol": "warmup+restart+recorded+outlier-retry+micro (v3)",
    "tool_name_mapping": TOOL_NAME_MAPPING,
    "started_at": now_iso(),
    "finished_at": None,
    "loadavg_samples": [],
    "loadavg": {},
    "revision_note": "v3: fresh numbers, single warmup->restart->recorded->outlier->micro run adapted from verify-v2 driver; post-fix coreuse build (poll-based launch, async warm cache, AXFrontmost guard, stamped-first press routing)",
    "superseded_runs": [],
    "marker_textedit": MARKER,
    "server_info": {},
    "tools_count": 0,
    "tools": [],
    "permissions": {},
    "warmup_notes": [],
    "apps": [],
    "tool_latencies": {},
    "medians": {},
    "micro": {},
    "outliers": [],
    "totals": {},
}


def recorded_medians(server):
    """Medians only (never mean) over RECORDED-phase tool latencies.

    Returns canonical keys (snapshot/click/launch/press/set_value/type/quit/
    hover/screenshot/activate/check_permissions) mapped per TOOL_NAME_MAPPING,
    plus raw per-tool medians. Missing canonical keys are null with a reason
    recorded in medians_missing_reasons by the caller."""
    m = {}
    lat = server.tool_latencies if server else {}
    for tool, samples in lat.items():
        if samples:
            m[tool] = round(statistics.median(samples), 2)
    for canon, sources in MEDIAN_SOURCES.items():
        if canon in m:
            continue
        for src in sources:
            if src in m:
                m[canon] = m[src]
                break
    # quit median uses close_window samples only (null + reason when quits went
    # via press_key cmd+q; see medians_missing_reasons / mechanisms).
    return m


def compute_stats_and_write():
    try:
        srv = SERVER_REF
        if srv is not None:
            RESULTS["tool_latencies"] = srv.tool_latencies
            RESULTS["call_log_recorded"] = [c for c in srv.call_log if c.get("phase") == "recorded"]
            RESULTS["medians"] = recorded_medians(srv)
            missing = {}
            for canon, sources in MEDIAN_SOURCES.items():
                if canon not in RESULTS["medians"] or RESULTS["medians"].get(canon) is None:
                    present = [s for s in sources if s in srv.tools]
                    if not present:
                        missing[canon] = f"no source tool in tools/list ({sources} absent)"
                    else:
                        missing[canon] = f"source tool(s) {sources} present but no successful recorded-phase samples"
            if "quit" in missing:
                missing["quit"] = ("no close_window recorded samples; all quits performed via press_key cmd+q "
                                   "confirm=true (counted under press median; see per-app mechanisms_used.quit_form)")
            RESULTS["medians_missing_reasons"] = missing
            # ensure canonical keys exist (null when no data, per spec)
            for canon in MEDIAN_SOURCES:
                RESULTS["medians"].setdefault(canon, None)
            RESULTS["version"] = (srv.server_info or {}).get("version") or RESULTS.get("version")
        apps = RESULTS["apps"] if isinstance(RESULTS["apps"], list) else list(RESULTS["apps"].values())
        # v2 spec: per-app entries carry both "app" and "name", plus "error"
        for a in apps:
            a.setdefault("app", a.get("name"))
            if "error" not in a:
                a["error"] = None if a.get("pass") else a.get("detail")
        RESULTS["mechanisms"] = {a.get("app") or a.get("name"): a.get("mechanisms_used") for a in apps}
        outliers_now = RESULTS.get("outliers") or []
        unexplained = [o for o in outliers_now if (o.get("classification") or "") == "unexplained"]
        RESULTS["outliers_unexplained_count"] = len(unexplained)
        RESULTS["outliers_unexplained"] = unexplained
        pass_count = sum(1 for a in apps if a.get("pass"))
        total_wall = sum(a.get("wall_ms", 0) for a in apps)
        total_calls = sum(a.get("calls", 0) for a in apps)
        RESULTS["totals"] = {
            "pass_count": pass_count,
            "total_apps": 10,
            "total_wall_ms": round(total_wall, 2),
            "total_wall_ms_apps_sum": round(total_wall, 2),
            "total_calls": total_calls,
            "recorded_server_calls": srv.recorded_call_count if srv else total_calls,
            "server_restarts_recorded_server": srv.restarts if srv else 0,
            "elapsed_s_recorded_server_lifetime": round(time.monotonic() - RUN_START, 2) if RUN_START else None,
        }
        RESULTS["pass_count"] = pass_count
        RESULTS["total_wall_ms"] = round(total_wall, 2)
        RESULTS["total_calls"] = total_calls
        RESULTS["updated_at"] = now_iso()
        tmp = RESULTS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(RESULTS, indent=2, ensure_ascii=False, default=str))
        tmp.replace(RESULTS_PATH)
    except Exception as e:
        print(f"[warn] results write failed: {e}", flush=True)
        try:
            RESULTS_PATH.write_text(json.dumps(RESULTS, indent=2, ensure_ascii=False, default=str))
        except Exception as e2:
            print(f"[warn] fallback results write failed: {e2}", flush=True)


SERVER_REF = None
RUN_START = None


def sample_loadavg(label):
    try:
        vals = [round(float(x), 2) for x in os.getloadavg()]
    except Exception as e:
        vals = None
        print(f"[loadavg:{label}] FAILED {e}", flush=True)
        return None
    RESULTS.setdefault("loadavg_samples", []).append({"label": label, "at": now_iso(), "loadavg": vals})
    RESULTS.setdefault("loadavg", {})[label] = vals
    print(f"[loadavg:{label}] {vals}", flush=True)
    return vals


def check_permissions(server, label):
    """First tool call on a fresh server. Returns payload dict."""
    try:
        payload, _ = server.call_tool("check_permissions", {}, app_label=label)
        print(f"[permissions:{label}] {snippet(flatten(payload), 500)}", flush=True)
        return payload
    except Exception as e:
        print(f"[permissions:{label}] FAILED: {snippet(e, 400)}", flush=True)
        return {"error": snippet(e, 400)}


def run_pass(server, phase_label):
    """Run the 10 tasks on `server`. Returns list of app entries (dicts).
    Caller decides whether walls are published (recorded) or only failures
    are noted (warmup). 45s timeout -> app FAIL + server restart + continue."""
    entries = []
    for app_name, bundle, pk_name, pk_exact, fn in APP_TASKS:
        print(f"\n=== [{phase_label}] {app_name} ({bundle}) ===", flush=True)
        app_start = time.monotonic()
        calls_before = server.call_count
        ctx_ref = {}
        notes = []
        try:
            ok, detail, ctx = fn(server)
            ctx_ref = ctx.mech if ctx else {}
            notes = ctx.notes if ctx else []
            wall = (time.monotonic() - app_start) * 1000.0
            entry = {
                "app": app_name,
                "name": app_name,
                "pass": bool(ok),
                "detail": detail,
                "error": None if ok else detail,
                "wall_ms": round(wall, 2),
                "calls": server.call_count - calls_before,
                "bundle_id": bundle,
                "mechanisms_used": ctx_ref,
                "notes": notes,
                "phase": phase_label,
            }
            if app_name == "TextEdit":
                entry["marker"] = MARKER
            entries.append(entry)
            print(f"  -> {'PASS' if ok else 'FAIL'} wall={wall:.1f}ms calls={entry['calls']}: {snippet(detail, 400)}", flush=True)
        except CallTimeout as e:
            wall = (time.monotonic() - app_start) * 1000.0
            detail = f"TIMEOUT (45s per-call) / server wedged: {snippet(e, 500)}; stderr tail: {snippet(server.stderr_lines[-5:], 500)}"
            entries.append({
                "app": app_name, "name": app_name, "pass": False, "detail": detail, "error": detail,
                "wall_ms": round(wall, 2), "calls": server.call_count - calls_before,
                "bundle_id": bundle, "mechanisms_used": ctx_ref, "notes": notes, "phase": phase_label,
            })
            print(f"  -> FAIL(timeout) wall={wall:.1f}ms: {snippet(detail, 400)}", flush=True)
            try:
                server.restart()
            except Exception as e2:
                print(f"[fatal] server restart failed: {e2}", flush=True)
                RESULTS["restart_error"] = snippet(e2, 800)
        except Exception as e:
            wall = (time.monotonic() - app_start) * 1000.0
            detail = f"exception: {type(e).__name__}: {snippet(e, 800)}; stderr tail: {snippet(server.stderr_lines[-3:], 400)}"
            entries.append({
                "app": app_name, "name": app_name, "pass": False, "detail": detail, "error": detail,
                "wall_ms": round(wall, 2), "calls": server.call_count - calls_before,
                "bundle_id": bundle, "mechanisms_used": ctx_ref, "notes": notes, "phase": phase_label,
            })
            print(f"  -> FAIL(exception) wall={wall:.1f}ms: {snippet(detail, 400)}", flush=True)
            if server.proc is None or server.proc.poll() is not None:
                try:
                    server.restart()
                except Exception as e2:
                    print(f"[fatal] server restart after death failed: {e2}", flush=True)
                    RESULTS["restart_error"] = snippet(e2, 800)
        finally:
            # cleanup after each app; pkill between apps is used (noted here + in JSON).
            # Finder (persistent) and System Settings (read-only task) are not pkilled.
            if pk_name:
                pkill(pk_name, exact=pk_exact)
            else:
                print(f"  [{app_name}] cleanup: not pkilled (Finder persistent / System Settings read-only, cmd+q quit only)", flush=True)
    return entries


def timed_call(server, tool, args, app_label=None):
    """Time one call with time.monotonic. Returns (ok, ms, payload_or_error_str)."""
    t0 = time.monotonic()
    try:
        payload, _ = server.call_tool(tool, args, app_label=app_label)
        return True, round((time.monotonic() - t0) * 1000.0, 2), payload
    except Exception as e:
        return False, round((time.monotonic() - t0) * 1000.0, 2), snippet(e, 500)


def investigate_outliers(server):
    """Any recorded single call >5s: one immediate retry, classify cause."""
    recorded = [c for c in server.call_log if c.get("phase") == "recorded"]
    outliers_ms = [c for c in recorded if c.get("ms", 0) > 5000]
    if not outliers_ms:
        print("[outliers] none >5000ms in recorded pass", flush=True)
        return []
    # first-touch bookkeeping: first occurrence index per (app, tool) in recorded log
    first_seen = {}
    for i, c in enumerate(recorded):
        first_seen.setdefault((c.get("app"), c.get("tool")), i)
    recorded_index = {id(c): i for i, c in enumerate(recorded)}
    try:
        load_now = [round(x, 2) for x in os.getloadavg()]
    except Exception:
        load_now = None
    results = []
    for c in outliers_ms:
        app = c.get("app") or "unknown"
        tool = c.get("tool")
        ms = c.get("ms")
        args = c.get("args") or {}
        bundle = BUNDLE_BY_APP.get(app)
        retry_ok, retry_ms, retry_payload = False, None, ""
        retry_note = ""
        try:
            # bring the app up first for non-launch tools (ephemeral refs may be stale; noted)
            if tool != "launch_app" and bundle:
                ok_l, ms_l, _p = timed_call(server, "launch_app", {"bundle_id": bundle}, app_label=app)
                retry_note += f"pre-retry launch_app ok={ok_l} ms={ms_l}; "
                time.sleep(1.0)
            retry_ok, retry_ms, retry_payload = timed_call(server, tool, args, app_label=app)
        except Exception as e:
            retry_note += f"retry-setup exception: {snippet(e, 300)}"
        if server.proc is None or (server.proc and server.proc.poll() is not None):
            try:
                server.restart()
                retry_note += "server died during retry; restarted. "
            except Exception as e:
                retry_note += f"restart failed: {snippet(e, 200)} "
        retry_text = snippet(flatten(retry_payload), 400) if retry_ok else snippet(retry_payload, 400)
        is_first = recorded_index.get(id(c)) == first_seen.get((app, tool))
        err_txt = str(c.get("error") or "")
        if "POLICY_DENIED" in err_txt or "SAFETY_CONFIRM" in err_txt or "dialog" in err_txt.lower():
            classification = "dialog"
            cause_cls = "dialog / safety-confirm"
        elif tool in ("launch_app", "activate_app"):
            classification = "cold launch"
            cause_cls = "cold launch"
        elif is_first and tool in ("get_app_state", "screenshot", "click"):
            classification = "cold launch"
            cause_cls = "cold launch / first-touch"
        elif retry_ms is not None and retry_ms > 5000:
            classification = "server-internal"
            cause_cls = "server-internal wait"
        elif retry_ok:
            classification = "load"
            cause_cls = "cold launch / system load (retry fast)"
        else:
            classification = "unexplained"
            cause_cls = "other"
        cause = (f"{cause_cls} (evidence: recorded ms={ms}; first_for_app_tool={is_first}; "
                 f"retry_ms={retry_ms}; retry_ok={retry_ok}; loadavg_at_investigation={load_now}; {retry_note})")
        entry = {
            "app": app, "tool": tool, "ms": ms,
            "classification": classification,
            "cause": cause,
            "retry_result": f"retry_ok={retry_ok} retry_ms={retry_ms} retry_text={retry_text!r} {retry_note}",
            "retry_ms": retry_ms, "retry_ok": bool(retry_ok),
            "recorded_args": snippet(json.dumps(args, default=str), 400),
            "recorded_error": snippet(err_txt, 300) if err_txt else None,
        }
        results.append(entry)
        print(f"[outlier] {app}/{tool} {ms}ms cause={cause_cls} retry_ok={retry_ok} retry_ms={retry_ms}", flush=True)
        # cleanup between retries (pkill noted)
        if app in PKILL_NAMES:
            pkill(app)
        time.sleep(0.5)
    return results


def _micro_entry(name, reps_ms, ok_count, note):
    if reps_ms:
        return {
            "median_ms": round(statistics.median(reps_ms), 2),
            "min_ms": round(min(reps_ms), 2),
            "max_ms": round(max(reps_ms), 2),
            "reps": reps_ms,
            "reps_ms": reps_ms,
            "ok_count": ok_count,
            "note": note,
        }
    return {"median_ms": None, "min_ms": None, "max_ms": None, "reps": [], "reps_ms": [], "ok_count": 0, "note": note + " (no successful reps)"}


def run_micro(server):
    """7 reps each, median/min/max. Phase=micro: NOT counted in recorded
    latencies/medians/per-app walls/totals. Setup calls are untimed."""
    server.phase = "micro"
    micro = {}
    setup_notes = []
    # --- setup Calculator ---
    pkill("Calculator"); pkill("TextEdit"); time.sleep(1.0)
    ctx_c = Ctx(server, "Calculator", "com.apple.calculator")
    try:
        ctx_c.launch(); time.sleep(1.2)
        ctx_c.get_state()
        setup_notes.append(f"Calculator launch+snapshot ok; digit labels={find_button_label(ctx_c, ['7'])}")
    except Exception as e:
        setup_notes.append(f"Calculator setup failed: {snippet(e, 400)}")

    def calc_digit_id():
        ctx_c.get_state()
        lab = find_button_label(ctx_c, ["7"], ["7"])
        for e in parse_elements(ctx_c.last_snapshot):
            if (e["label"] or "").strip() == (lab or "7") and e["id"] is not None:
                return lab, e["id"]
        return lab, None

    # (i) get_app_state default on Calculator (no force_fresh, no full)
    reps, okc = [], 0
    for _ in range(7):
        args = ctx_c.adapt("get_app_state", {"app": ctx_c.bundle})
        if not args:
            args = {"app": ctx_c.bundle}
        ok, ms, _p = timed_call(server, "get_app_state", args, app_label="Calculator")
        if ok:
            reps.append(ms); okc += 1
        else:
            setup_notes.append(f"micro(i) rep failed ms={ms} err={snippet(_p, 200)}")
    micro["get_app_state_calculator"] = _micro_entry(
        "get_app_state_calculator", reps, okc,
        "get_app_state (default: app only, no force_fresh/full) on Calculator, 7 reps")
    # (ii) click Calculator digit by ref (ref refreshed by untimed setup snapshot before each rep)
    reps, okc = [], 0
    digits_seen = []
    for _ in range(7):
        try:
            lab, did = calc_digit_id()
            digits_seen.append(f"{lab}/{did}")
            if did is None:
                setup_notes.append("micro(ii) digit id not found in snapshot")
                continue
            ok, ms, _p = timed_call(server, "click", ctx_c.adapt("click", {"app": ctx_c.bundle, "element_id": did}) or {"app": ctx_c.bundle, "element_id": did}, app_label="Calculator")
            if ok:
                reps.append(ms); okc += 1
            else:
                setup_notes.append(f"micro(ii) rep failed id={did} ms={ms} err={snippet(_p, 250)}")
        except Exception as e:
            setup_notes.append(f"micro(ii) rep exception: {snippet(e, 250)}")
    micro["click_calculator_digit"] = _micro_entry(
        "click_calculator_digit", reps, okc,
        f"click Calculator digit '7' by ref/element_id (ref refreshed by untimed setup snapshot before each rep); refs={digits_seen}")
    # (iii) press Return frontmost Calculator
    reps, okc = [], 0
    for _ in range(7):
        ok, ms, _p = timed_call(server, "press_key", {"key": "Return"}, app_label="Calculator")
        if not ok:
            ok, ms2, _p = timed_call(server, "press_key", {"key": "Return", "app": "com.apple.calculator"}, app_label="Calculator")
            ms = ms2
        if ok:
            reps.append(ms); okc += 1
        else:
            setup_notes.append(f"micro(iii) rep failed ms={ms} err={snippet(_p, 250)}")
    micro["press_return_calculator"] = _micro_entry(
        "press_return_calculator", reps, okc,
        "press_key Return with Calculator frontmost (no app arg first; app=bundle fallback on failure only)")
    # --- setup TextEdit ---
    ctx_t = Ctx(server, "TextEdit", "com.apple.TextEdit")
    text_id = None
    text_label = None
    try:
        ctx_t.launch(); time.sleep(1.2)
        try:
            ctx_t.press_key_named("cmd+n", "cmd+n", ["cmd", "n"], confirm=False)
        except Exception:
            pass
        time.sleep(0.8)
        ctx_t.get_state(full=True)
        for e in parse_elements(ctx_t.last_snapshot):
            r = e["role"].lower()
            if "text" in r and ("area" in r or "field" in r or "view" in r) and e["id"] is not None:
                text_id, text_label = e["id"], e["label"]
                break
        if text_id is None:
            for e in parse_elements(ctx_t.last_snapshot):
                if "text" in e["role"].lower() and e["id"] is not None:
                    text_id, text_label = e["id"], e["label"]
                    break
        setup_notes.append(f"TextEdit setup text area id={text_id} label={text_label!r}")
    except Exception as e:
        setup_notes.append(f"TextEdit setup failed: {snippet(e, 400)}")

    def textedit_refresh_id():
        ctx_t.get_state(full=True)
        for e in parse_elements(ctx_t.last_snapshot):
            r = e["role"].lower()
            if "text" in r and ("area" in r or "field" in r or "view" in r) and e["id"] is not None:
                return e["id"], e["label"]
        for e in parse_elements(ctx_t.last_snapshot):
            if "text" in e["role"].lower() and e["id"] is not None:
                return e["id"], e["label"]
        return None, None

    # (iv) set_value on TextEdit text area (id/ref)
    reps, okc = [], 0
    for r_i in range(7):
        value = f"micro-set-{r_i}"
        cur_id = text_id
        ok, ms, _p = timed_call(server, "set_value", {"value": value, "element_id": cur_id} if cur_id is not None else {"value": value}, app_label="TextEdit")
        if not ok and cur_id is not None:
            nid, _lab = textedit_refresh_id()
            if nid is not None:
                text_id = nid
                setup_notes.append(f"micro(iv) rep {r_i} failed id={cur_id}; refreshed id={nid}, retrying rep (timed)")
                ok, ms, _p = timed_call(server, "set_value", {"value": value, "element_id": nid}, app_label="TextEdit")
        if ok:
            reps.append(ms); okc += 1
        else:
            setup_notes.append(f"micro(iv) rep {r_i} failed ms={ms} err={snippet(_p, 250)}")
    micro["set_value_textedit"] = _micro_entry(
        "set_value_textedit", reps, okc,
        f"set_value on TextEdit text area by element_id/ref (initial id={text_id}); refreshed+retried once on stale-ref failure")
    # (v) type_text 20 chars into TextEdit
    reps, okc = [], 0
    for _ in range(7):
        ok, ms, _p = timed_call(server, "type_text", {"text": "12345678901234567890", "app": "com.apple.TextEdit"}, app_label="TextEdit")
        if ok:
            reps.append(ms); okc += 1
        else:
            setup_notes.append(f"micro(v) rep failed ms={ms} err={snippet(_p, 250)}")
    micro["type_text_textedit"] = _micro_entry(
        "type_text_textedit", reps, okc,
        "type_text 20 chars ('12345678901234567890') into TextEdit (app-level)")
    # cleanup micro apps (pkill noted)
    try:
        ctx_c.quit_app()
    except Exception:
        pass
    try:
        ctx_t.quit_app(dialog_candidates=["Don't Save", "Don’t Save", "Delete", "Discard"])
    except Exception:
        pass
    pkill("Calculator"); pkill("TextEdit")
    micro["_setup_notes"] = setup_notes
    print(f"[micro] done: " + "; ".join(f"{k} median={v.get('median_ms')} ok={v.get('ok_count')}" for k, v in micro.items() if not k.startswith("_")), flush=True)
    return micro


def main():
    global SERVER_REF, RUN_START, MARKER
    RUN_START = time.monotonic()
    sample_loadavg("start")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # preserve any superseded run of THIS driver (do not touch aside/agent-desktop files)
    if RESULTS_PATH.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        sup_dir = OUT_DIR / "superseded-coreuse"
        sup_dir.mkdir(parents=True, exist_ok=True)
        sup = sup_dir / f"coreuse-results-superseded-{stamp}.json"
        RESULTS_PATH.replace(sup)
        RESULTS["superseded_runs"].append(str(sup))
        RESULTS["revision_note"] = f"rev2: superseded prior run preserved at {sup}; numbers below are from a single complete warmup->restart->recorded->micro run of this driver revision"
        print(f"[bench] superseded prior results preserved: {sup}", flush=True)
    # start cleanup per spec: pkill at start of each pass
    cleanup_all()
    time.sleep(1.0)

    # ---------- PHASE 1: WARM-UP (unrecorded, fresh server) ----------
    print("\n========== WARM-UP PASS (unrecorded) ==========", flush=True)
    MARKER = rand_marker()
    RESULTS["warmup_marker_textedit"] = MARKER
    print(f"[bench] warmup marker={MARKER}", flush=True)
    server = CoreuseServer()
    SERVER_REF = server
    server.phase = "warmup"
    try:
        server.start()
    except Exception as e:
        print(f"[fatal] warmup server start failed: {e}", flush=True)
        RESULTS["startup_error"] = snippet(e, 1000)
        RESULTS["warmup_notes"] = [{"app": n, "pass": False, "detail": f"server startup failed: {snippet(e, 500)}"} for n, *_ in APP_TASKS]
        RESULTS["apps"] = [{"name": n, "pass": False, "detail": f"server startup failed: {snippet(e, 500)}", "wall_ms": 0.0, "calls": 0} for n, *_ in APP_TASKS]
        compute_stats_and_write()
        return 1
    RESULTS["permissions"]["warmup_first_call"] = check_permissions(server, "warmup")
    RESULTS["server_info_warmup"] = server.server_info
    warm_entries = run_pass(server, "warmup")
    warmup_notes = []
    warm_pass = 0
    for e in warm_entries:
        if e.get("pass"):
            warm_pass += 1
        else:
            # failures only, no timing publication for warmup
            warmup_notes.append({"app": e["name"], "pass": False, "detail": e.get("detail"), "notes": e.get("notes")})
    RESULTS["warmup_notes"] = warmup_notes
    RESULTS["warmup_summary"] = {"pass_count": warm_pass, "total_apps": 10, "note": "warmup timings intentionally not published; failures only in warmup_notes"}
    RESULTS["warmup_server_calls_total"] = server.call_count
    RESULTS["warmup_completed"] = True
    RESULTS["warmup_pass_count"] = warm_pass
    print(f"[warmup] pass={warm_pass}/10 failures_notified={len(warmup_notes)}", flush=True)
    try:
        server.stop(kill=True)
    except Exception:
        pass
    cleanup_all()
    time.sleep(1.0)

    # ---------- PHASE 2: RESTART fresh server, RECORDED pass ----------
    print("\n========== RESTART + RECORDED PASS ==========", flush=True)
    MARKER = rand_marker()
    RESULTS["marker_textedit"] = MARKER
    print(f"[bench] recorded marker={MARKER}", flush=True)
    server = CoreuseServer()
    SERVER_REF = server
    server.phase = "setup"
    try:
        server.start()
    except Exception as e:
        print(f"[fatal] recorded server start failed: {e}", flush=True)
        RESULTS["startup_error"] = snippet(e, 1000)
        RESULTS["apps"] = [{"name": n, "pass": False, "detail": f"recorded server startup failed: {snippet(e, 500)}", "wall_ms": 0.0, "calls": 0} for n, *_ in APP_TASKS]
        compute_stats_and_write()
        return 1
    RESULTS["permissions"]["recorded_start"] = check_permissions(server, "recorded-start")
    RESULTS["server_info"] = server.server_info
    RESULTS["version"] = (server.server_info or {}).get("version")
    RESULTS["initialize_response"] = server.initialize_response
    RESULTS["tools"] = [
        {"name": t.get("name"), "description": t.get("description"), "inputSchema": t.get("inputSchema")}
        for t in server.tools.values()
    ]
    RESULTS["tools_count"] = len(server.tools)
    RESULTS["server_restarted_after_warmup"] = True
    RESULTS["recorded_server_pid"] = server.proc.pid if server.proc else None
    RESULTS["restart_confirmation"] = ("warmup server stopped (kill) after warmup pass; fresh coreuse stdio "
                                       "subprocess started for recorded pass (new pid, re-initialize + tools/list + "
                                       "check_permissions first call)")
    server.phase = "recorded"
    compute_stats_and_write()
    rec_entries = run_pass(server, "recorded")
    RESULTS["apps"] = rec_entries
    sample_loadavg("mid_after_recorded")
    RESULTS["loadavg"]["mid"] = RESULTS["loadavg"].get("mid_after_recorded")
    compute_stats_and_write()

    # ---------- PHASE 3: outlier investigation (>5s recorded calls, one retry each) ----------
    print("\n========== OUTLIER INVESTIGATION ==========", flush=True)
    server.phase = "outlier_retry"
    RESULTS["outliers"] = investigate_outliers(server)
    compute_stats_and_write()

    # ---------- PHASE 4: micro-medians (not counted in per-app walls) ----------
    print("\n========== MICRO-MEDIANS (7 reps each) ==========", flush=True)
    micro = run_micro(server)
    RESULTS["micro_setup_notes"] = micro.pop("_setup_notes", [])
    RESULTS["micro"] = micro
    RESULTS["micro_notes"] = ("Micro calls are excluded from per-app walls, recorded tool_latencies, medians, "
                              "and recorded totals (phase=micro in call log). Setup snapshots/launches untimed. "
                              "Medians only, never mean, for all latencies.")
    RESULTS["cleanup_notes"] = ("pkill used at start of each pass and between apps (Calculator/TextEdit/Safari/Terminal/"
                                "Calendar/Clock/Dictionary/Reminders; Finder not pkilled as persistent system app; "
                                "System Settings not pkilled in v2 (read-only task, cmd+q quit attempt only, "
                                "left alone otherwise) and after outlier retries / micro segment; "
                                "server quit via press_key cmd+q where possible first.")
    RESULTS["workarounds"] = [
        "match targeting (match.query) with role/index fallbacks where element refs unavailable; return_state=true requested where schema supports it",
        "press_key cmd+q with confirm=true for quits; TextEdit save-dialog dismissed via exact Button-label match (Don't Save/Delete) with confirm=true",
        "set_value/type_text via element_id when found in snapshot, else match/app-level fallback (per-app mechanisms_used records the form that worked)",
        "Calculator display verified via full fresh snapshot (force_fresh) static/text elements, with All Clear retry once",
        "45s per-call timeout -> app FAIL + server kill/respawn + continue (driver-enforced, never hangs)",
    ]
    RESULTS["timing_note"] = ("Per-call timing via time.monotonic() (monotonic clock, equivalent to time.perf_counter "
                              "for interval measurement); every recorded-phase tools/call counted in per-app calls "
                              "and tool_latencies; medians only, never means, for headline numbers.")
    RESULTS["mechanisms_note"] = ("Per-app mechanisms_used + aggregated top-level mechanisms record launch/snapshot/"
                                  "targeting/return_state/press_key/type/set_value/quit/hover forms that actually worked; "
                                  "see also call_log_recorded for every recorded call (tool, ms, ok, args).")
    RESULTS["snapshot_note"] = ("Recorded task get_app_state calls use force_fresh=True where the driver requests it "
                                "(Ctx.get_state) for fresh read-back verification, bypassing the 4s snapshot cache; "
                                "micro (i) measures the default (app-only, cached-allowed) path separately.")
    compute_stats_and_write()

    # final cleanup
    cleanup_all()
    server.phase = "setup"
    compute_stats_and_write()
    try:
        server.stop(kill=False)
    except Exception:
        pass
    sample_loadavg("end")
    RESULTS["finished_at"] = now_iso()
    compute_stats_and_write()

    apps = RESULTS["apps"]
    pc = sum(1 for a in apps if a.get("pass"))
    tw = sum(a.get("wall_ms", 0) for a in apps)
    med = RESULTS.get("medians", {})
    print(f"\n=== SUMMARY pass={pc}/10 total_wall_ms={tw:.1f} total_calls(recorded apps)={sum(a.get('calls',0) for a in apps)} recorded_server_calls={server.recorded_call_count} restarts={server.restarts} ===", flush=True)
    for a in apps:
        print(f"  {a.get('name')}: pass={a.get('pass')} wall_ms={a.get('wall_ms')} calls={a.get('calls')}", flush=True)
    print(f"  medians: snapshot/get_app_state={med.get('get_app_state')} click={med.get('click')} launch_app={med.get('launch_app')} press_key={med.get('press_key')} set_value={med.get('set_value')} type_text={med.get('type_text')}", flush=True)
    for k, v in RESULTS.get("micro", {}).items():
        print(f"  micro {k}: median={v.get('median_ms')} min={v.get('min_ms')} max={v.get('max_ms')} ok={v.get('ok_count')}", flush=True)
    print(f"  outliers: {len(RESULTS.get('outliers', []))}", flush=True)
    print(f"[bench] results: {RESULTS_PATH}", flush=True)
    print(f"[bench] driver: {Path(__file__).resolve()}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
