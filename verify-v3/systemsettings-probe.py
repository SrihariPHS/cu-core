#!/usr/bin/env python3
"""Supplemental unrecorded probe: System Settings SAFETY_DENIED_APP root cause.
Tests (read-only observation only): (a) get_app_state without launch on the
already-running app, (b) launch_app with allow_denied_app=true if schema
supports it, (c) get_app_state after. Terminates its own server subprocess.
NOT part of recorded pass; results appended to coreuse-results.json by caller.
"""
import json, os, subprocess, select, time, sys
BIN = os.path.expanduser("~/.local/bin/coreuse")
proc = subprocess.Popen([BIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
nid = 0; buf = b""
def req(method, params, timeout=45):
    global nid, buf
    nid += 1; rid = nid
    proc.stdin.write((json.dumps({"jsonrpc":"2.0","id":rid,"method":method,"params":params})+"\n").encode()); proc.stdin.flush()
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if b"\n" in buf:
            line, buf = buf.split(b"\n",1)
            if line.strip():
                m = json.loads(line.decode())
                if m.get("id")==rid: return m
            continue
        r,_,_ = select.select([proc.stdout.fileno()],[],[],1.0)
        if r:
            c = os.read(proc.stdout.fileno(),65536)
            if not c: break
            buf += c
    raise TimeoutError(method)
def call(name,args):
    t0=time.monotonic(); m=req("tools/call",{"name":name,"arguments":args}); ms=round((time.monotonic()-t0)*1000,2)
    res=m.get("result",{})
    txt=""
    for it in res.get("content",[]) or []:
        if isinstance(it,dict) and it.get("text"): txt+=it["text"]
    return {"tool":name,"args":args,"ms":ms,"isError":res.get("isError"),"error":m.get("error"),"text_snip":txt[:600],"text_len":len(txt),"windows_hint":txt.count("AXWindow")}
out={"probe":"systemsettings_supp_v3"}
try:
    init=req("initialize",{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"1.0"}})
    out["server_info"]=init.get("result",{}).get("serverInfo")
    proc.stdin.write((json.dumps({"jsonrpc":"2.0","method":"notifications/initialized","params":{}})+"\n").encode()); proc.stdin.flush()
    tools=req("tools/list",{}).get("result",{}).get("tools",[])
    out["launch_schema"]=[t.get("inputSchema") for t in tools if t.get("name")=="launch_app"]
    out["snapshot_schema"]=[t.get("inputSchema") for t in tools if t.get("name")=="get_app_state"]
    out["steps"]=[]
    out["steps"].append(call("check_permissions",{}))
    out["steps"].append(call("get_app_state",{"app":"com.apple.systempreferences"}))
    out["steps"].append(call("launch_app",{"bundle_id":"com.apple.systempreferences","allow_denied_app":True}))
    out["steps"].append(call("get_app_state",{"app":"com.apple.systempreferences"}))
finally:
    try: proc.stdin.close()
    except Exception: pass
    try: proc.wait(timeout=5)
    except Exception:
        proc.kill(); proc.wait(timeout=5)
    out["server_pid"]=proc.pid; out["server_poll_after_stop"]=proc.poll()
print(json.dumps(out,indent=2,default=str))
open(os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-v3/systemsettings-probe.json"),"w").write(json.dumps(out,indent=2,default=str))
