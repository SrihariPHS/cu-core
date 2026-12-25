#!/usr/bin/env python3
"""Micro-benchmarks: clean per-op medians for state / set_value(id) / click(id) / press_key / wait overhead."""
import os
import importlib.util, json, statistics, time, subprocess, sys
spec = importlib.util.spec_from_file_location("benchmod", "bench/bench.py")
B = importlib.util.module_from_spec(spec); spec.loader.exec_module(B)

def median(xs): return round(statistics.median(xs), 1) if xs else None

def run_server(name, binary):
    B.quit_apps()
    srv = B.Server(name, binary)
    A = B.Munim(srv) if name == "munim" else B.Coreuse(srv)
    out = {}
    # launch apps once (not timed here)
    for bundle in ["com.apple.calculator", "com.apple.Safari", "com.apple.systempreferences", "com.apple.TextEdit"]:
        A.launch(bundle)
    A.wait(1.0)
    # default state x5 per app
    for bundle in ["com.apple.calculator", "com.apple.finder", "com.apple.Safari", "com.apple.systempreferences", "com.apple.TextEdit"]:
        dts = []
        for _ in range(5):
            if name == "munim":
                _, _, dt = srv.tool("get_app_state", {"app": bundle})
            else:
                _, _, dt = srv.tool("get_app_state", {"app": bundle})
            dts.append(dt)
        out[f"state:{bundle.rsplit('.',1)[-1]}"] = median(dts)
        out[f"state_cold:{bundle.rsplit('.',1)[-1]}"] = round(dts[0], 1) if dts else None
    # set_value id-only on TextEdit textarea x5
    A.press("cmd+n"); A.wait(0.5)
    dts = []
    for i in range(15):
        st = A.state("com.apple.TextEdit")
        el = B.find_role(st["elements"], "TextArea") or B.find_role(st["elements"], "TextField")
        if not el: break
        _, _, dt = srv.tool("set_value", {"element_id": el["id"], "value": f"micro-{i}"})
        dts.append(dt)
    out["set_value(id)"] = median(dts)
    # click id-only on Calculator "7" x5
    A.activate("com.apple.calculator"); A.wait(0.4)
    dts = []
    for _ in range(5):
        st = A.state("com.apple.calculator", query="7")
        el = B.find_label(st["elements"], "7", "Button") or B.find_label(st["elements"], "7")
        if not el: break
        _, _, dt = srv.tool("click", {"element_id": el["id"]})
        dts.append(dt)
    out["click(id)"] = median(dts)
    # press_key Return to Calculator x7
    A.activate("com.apple.calculator")
    dts = []
    for _ in range(7):
        _, _, dt = srv.tool("press_key", {"key": "Return"} if name == "coreuse" else {"key": "return"})
        dts.append(dt)
    out["press_key"] = median(dts)
    # wait overhead: wait 0.1s x7 -> median(elapsed) - 100ms
    dts = []
    for _ in range(15):
        _, _, dt = srv.tool("wait", {"seconds": 0.1})
        dts.append(dt - 100)
    out["wait_overhead_ms"] = median(dts)
    # cleanup textedit dialog best effort
    try:
        A.quit("com.apple.TextEdit"); A.wait(0.5)
        st = A.state("com.apple.TextEdit", query="Save")
        el = B.find_label(st["elements"], "Don't Save")
        if el: A.click_id(el["id"])
    except Exception:
        pass
    srv.stop()
    subprocess.run(["pkill", "-x", "TextEdit"], capture_output=True)
    return out

if __name__ == "__main__":
    results = {}
    for name, binary in [("munim", os.path.expanduser("~/.local/bin/munim-computer-use")),
                         ("coreuse", os.path.expanduser("~/.local/bin/coreuse"))]:
        results[name] = run_server(name, binary)
        print(name, json.dumps(results[name], indent=1), flush=True)
    keys = sorted(set(results["munim"]) | set(results["coreuse"]))
    print(f"\n{'benchmark':28} {'munim':>10} {'coreuse':>10}  winner")
    for k in keys:
        a, b = results["munim"].get(k), results["coreuse"].get(k)
        w = "coreuse" if (a is not None and b is not None and b < a) else ("munim" if a is not None and b is not None else "-")
        print(f"{k:28} {str(a):>10} {str(b):>10}  {w}")
    json.dump(results, open("bench/micro-results.json", "w"), indent=1)
