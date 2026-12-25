#!/usr/bin/env python3
"""Two-way computer-use test driver for coreuse MCP server only.

Spawns ~/.local/bin/coreuse once as a persistent stdio MCP
subprocess, performs tools/list to learn schemas, then runs 10 app tasks.
45s per-call timeout; on timeout the current app is marked FAIL, the server
is restarted, and the run continues.
"""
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
OUT_DIR = Path(os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-2way"))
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
    for n in PKILL_NAMES:
        pkill(n)
    pkill("System Settings", exact=True)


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
        self.tool_latencies = {}  # tool -> [ms,...]
        self.call_log = []        # {tool, ms, ok, app, error}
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
        ms = None
        try:
            resp = self._request("tools/call", {"name": tool, "arguments": args}, timeout=timeout)
            ms = (time.monotonic() - started) * 1000.0
            self.tool_latencies.setdefault(tool, []).append(round(ms, 2))
            if isinstance(resp, dict) and resp.get("error"):
                err = snippet(json.dumps(resp["error"]), 800)
                self.call_log.append({"tool": tool, "app": app_label, "ms": round(ms, 2), "ok": False, "error": err})
                raise ToolError(tool, err)
            result = resp.get("result", {}) if isinstance(resp, dict) else {}
            if isinstance(result, dict) and result.get("isError"):
                err = snippet(extract_text(result), 800)
                self.call_log.append({"tool": tool, "app": app_label, "ms": round(ms, 2), "ok": False, "error": err})
                raise ToolError(tool, err)
            self.call_log.append({"tool": tool, "app": app_label, "ms": round(ms, 2), "ok": True})
            return parse_payload(result), result
        except CallTimeout:
            ms = (time.monotonic() - started) * 1000.0
            self.tool_latencies.setdefault(tool, []).append(round(ms, 2))
            self.call_log.append({"tool": tool, "app": app_label, "ms": round(ms, 2), "ok": False,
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
    ctx.type_text("echo twoway-marker")
    time.sleep(0.3)
    ctx.press_return()
    time.sleep(1.5)
    p2 = ctx.get_state(full=True)
    w2, m2 = count_windows(p2)
    flat2 = flatten(p2)
    marker_seen = "twoway-marker" in flat2
    ctx.quit_app()
    ok = (w2 >= 1)
    detail = (f"windows_before={w1}({m1}) windows_after={w2}({m2}); {ctrlc_note}; "
              f"echo command sent via type_text+Return without server error; twoway-marker visible_in_snapshot={marker_seen}")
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
    ("System Settings", "com.apple.systempreferences", "System Settings", True, lambda s: task_system_settings(s)),
    ("Reminders", "com.apple.reminders", "Reminders", False, lambda s: task_reminders(s)),
]

MARKER = "twoway-" + "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(4))

RESULTS = {
    "server_binary": SERVER_BIN,
    "started_at": now_iso(),
    "marker_textedit": MARKER,
    "server_info": {},
    "tools_count": 0,
    "tools": [],
    "apps": {},
    "tool_latencies": {},
    "tool_latency_stats": {},
    "call_log": [],
    "totals": {},
}


def compute_stats_and_write():
    try:
        # attach live server state
        RESULTS["call_log"] = SERVER_REF.call_log
        RESULTS["tool_latencies"] = SERVER_REF.tool_latencies
        stats = {}
        for tool, samples in SERVER_REF.tool_latencies.items():
            if samples:
                stats[tool] = {
                    "count": len(samples),
                    "median_ms": round(statistics.median(samples), 2),
                    "min_ms": round(min(samples), 2),
                    "max_ms": round(max(samples), 2),
                    "mean_ms": round(sum(samples) / len(samples), 2),
                }
        RESULTS["tool_latency_stats"] = stats
        apps = RESULTS["apps"]
        pass_count = sum(1 for a in apps.values() if a.get("pass"))
        total_wall = sum(a.get("wall_ms", 0) for a in apps.values())
        RESULTS["totals"] = {
            "pass_count": pass_count,
            "total_apps": len(apps),
            "total_wall_ms_apps_sum": round(total_wall, 2),
            "total_calls": SERVER_REF.call_count,
            "server_restarts": SERVER_REF.restarts,
            "elapsed_s": round(time.monotonic() - RUN_START, 2) if RUN_START else None,
        }
        RESULTS["updated_at"] = now_iso()
        tmp = RESULTS_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(RESULTS, indent=2, ensure_ascii=False))
        tmp.replace(RESULTS_PATH)
    except Exception as e:
        print(f"[warn] results write failed: {e}", flush=True)
        try:
            RESULTS_PATH.write_text(json.dumps(RESULTS, indent=2, ensure_ascii=False, default=str))
        except Exception as e2:
            print(f"[warn] fallback results write failed: {e2}", flush=True)


SERVER_REF = None
RUN_START = None


def main():
    global SERVER_REF, RUN_START
    RUN_START = time.monotonic()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[bench] marker={MARKER}", flush=True)
    # start cleanup per spec
    for n in PKILL_NAMES:
        pkill(n)
    time.sleep(1.0)

    server = CoreuseServer()
    SERVER_REF = server
    try:
        server.start()
    except Exception as e:
        print(f"[fatal] server start failed: {e}", flush=True)
        RESULTS["startup_error"] = snippet(e, 1000)
        for app_name, bundle, pk, exact, _ in APP_TASKS:
            RESULTS["apps"][app_name] = {"pass": False, "detail": f"server startup failed: {snippet(e,500)}",
                                         "wall_ms": 0.0, "calls": 0, "bundle_id": bundle, "mechanisms_used": {}}
        compute_stats_and_write()
        return 1

    RESULTS["server_info"] = server.server_info
    RESULTS["initialize_response"] = server.initialize_response
    RESULTS["tools"] = [
        {"name": t.get("name"), "description": t.get("description"), "inputSchema": t.get("inputSchema")}
        for t in server.tools.values()
    ]
    RESULTS["tools_count"] = len(server.tools)
    compute_stats_and_write()

    for app_name, bundle, pk_name, pk_exact, fn in APP_TASKS:
        print(f"\n=== {app_name} ({bundle}) ===", flush=True)
        app_start = time.monotonic()
        calls_before = server.call_count
        ctx_ref = {}
        try:
            ok, detail, ctx = fn(server)
            ctx_ref = ctx.mech if ctx else {}
            notes = ctx.notes if ctx else []
            wall = (time.monotonic() - app_start) * 1000.0
            entry = {
                "pass": bool(ok),
                "detail": detail,
                "wall_ms": round(wall, 2),
                "calls": server.call_count - calls_before,
                "bundle_id": bundle,
                "mechanisms_used": ctx_ref,
                "notes": notes,
            }
            if app_name == "TextEdit":
                entry["marker"] = MARKER
            RESULTS["apps"][app_name] = entry
            print(f"  -> {'PASS' if ok else 'FAIL'} wall={wall:.1f}ms calls={entry['calls']}: {snippet(detail, 400)}", flush=True)
        except CallTimeout as e:
            wall = (time.monotonic() - app_start) * 1000.0
            detail = f"TIMEOUT (45s per-call) / server wedged: {snippet(e, 500)}; stderr tail: {snippet(server.stderr_lines[-5:], 500)}"
            RESULTS["apps"][app_name] = {
                "pass": False, "detail": detail, "wall_ms": round(wall, 2),
                "calls": server.call_count - calls_before, "bundle_id": bundle,
                "mechanisms_used": ctx_ref, "notes": [],
            }
            print(f"  -> FAIL(timeout) wall={wall:.1f}ms: {snippet(detail,400)}", flush=True)
            # restart server, then continue
            try:
                server.restart()
                RESULTS["server_info"] = server.server_info
                RESULTS["tools_count"] = len(server.tools)
            except Exception as e2:
                print(f"[fatal] server restart failed: {e2}", flush=True)
                RESULTS["restart_error"] = snippet(e2, 800)
        except Exception as e:
            wall = (time.monotonic() - app_start) * 1000.0
            detail = f"exception: {type(e).__name__}: {snippet(e, 800)}; stderr tail: {snippet(server.stderr_lines[-3:], 400)}"
            RESULTS["apps"][app_name] = {
                "pass": False, "detail": detail, "wall_ms": round(wall, 2),
                "calls": server.call_count - calls_before, "bundle_id": bundle,
                "mechanisms_used": ctx_ref, "notes": [],
            }
            print(f"  -> FAIL(exception) wall={wall:.1f}ms: {snippet(detail,400)}", flush=True)
            # if server died, restart
            if server.proc is None or server.proc.poll() is not None:
                try:
                    server.restart()
                except Exception as e2:
                    print(f"[fatal] server restart after death failed: {e2}", flush=True)
                    RESULTS["restart_error"] = snippet(e2, 800)
        finally:
            # cleanup after each app
            if pk_name:
                pkill(pk_name, exact=pk_exact)
            else:
                print(f"  [{app_name}] cleanup: Finder not pkilled (persistent system app)", flush=True)
            compute_stats_and_write()

    # final cleanup
    cleanup_all()
    compute_stats_and_write()
    try:
        server.stop(kill=False)
    except Exception:
        pass
    compute_stats_and_write()

    apps = RESULTS["apps"]
    pc = sum(1 for a in apps.values() if a.get("pass"))
    tw = sum(a.get("wall_ms", 0) for a in apps.values())
    print(f"\n=== SUMMARY pass={pc}/10 total_wall_ms={tw:.1f} total_calls={server.call_count} restarts={server.restarts} ===", flush=True)
    for name, _, _, _, _ in APP_TASKS:
        a = apps.get(name, {})
        print(f"  {name}: pass={a.get('pass')} wall_ms={a.get('wall_ms')} calls={a.get('calls')}", flush=True)
    print(f"[bench] results: {RESULTS_PATH}", flush=True)
    print(f"[bench] driver: {Path(__file__).resolve()}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
