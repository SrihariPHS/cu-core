#!/usr/bin/env python3
"""A web form in a browser the user's window covers, judged by what the page itself reports.
    cu --space -- python3 tests/web.py chromium|firefox-esr"""
import json, os, subprocess, sys, tempfile, time
from client import Agent, check, done

here = os.path.dirname(os.path.abspath(__file__)); d = tempfile.mkdtemp(); LOG, USER = d + "/web.json", d + "/user.json"
browser = sys.argv[1] if len(sys.argv) > 1 else "chromium"; port = "8931"; url = f"http://127.0.0.1:{port}/"
server = subprocess.Popen([sys.executable, here + "/../../tests/web/serve.py", port, LOG])
os.environ.update(HOME=d) # a fresh profile
a = Agent(); app = "chrom" if "chrom" in browser else "firefox"; print(a.tool("open", app=browser, file=url)[0].splitlines()[0])
for _ in range(60):
    time.sleep(0.5)
    if "Order form" in a.tool("state", app=app)[0]: break
person = subprocess.Popen([sys.executable, here + "/user_app.py"], env={**os.environ, "CU_USER_LOG": USER}, stderr=subprocess.DEVNULL); time.sleep(1.2)
subprocess.run(["wmctrl", "-a", "TheUser"]); time.sleep(0.5); start = json.load(open(USER))["lost"]
log = lambda: (time.sleep(0.2), json.load(open(LOG)))[1]; act = lambda *s: a.act(app, *s)
out, _, ms = a.tool("state", app=app); check('TextField "Name"' in out and 'CheckBox "Gift wrap"' in out and 'Button "Place order"' in out, f"the page reads as a form ({ms:.0f} ms, {len(out)} characters)", out[:3000])
o = act({"set": "Name", "value": "Grace"}, {"set": "Email", "value": "grace@example.com"}); l = log(); check(l.get("name") == "Grace" and l.get("email") == "grace@example.com", "set text fields; the page sees real input", (o, l))
o = act({"click": "Comments"}, {"type": "leave at dörr"}); check(log().get("comments") == "leave at dörr", "type into a text area", (o, log().get("comments")))
o = act({"set": "Country", "value": "Brazil"}); check(log().get("country") == "Brazil", f"choose from a drop-down ({o[2]:.0f} ms)", o)
o = act({"set": "Gift wrap", "value": True}, {"click": "Fast"}); l = log(); check(l.get("gift") is True and l.get("speed") == "fast", "checkbox and radio button", (o, l))
o = act({"set": "Quantity", "value": 5}); check(log().get("qty") == "5", "slider", (o, log().get("qty")))
o = act({"click": "Load price"}, {"wait_for": "Price is"}); check("Price is $37" in o[0], f"wait for a slow result ({o[2]:.0f} ms)", o)
o = act({"click": "HIT ME"}); e = log()["events"]; check(any(x[0] == "mousedown" and 80 < x[1] < 200 for x in e), "click words drawn on a canvas", (o, e))
o = act({"set": "Water, February", "value": "31"}); t = [l for l in a.tool("state", app=app)[0].splitlines() if any(w in l for w in ("January", "Water", "Gas"))]; print("\n".join(t)); check(log().get("bill") == "2=31" and any('"Gas | 7 | 7 | 9"' in l for l in t), "a box in a table of the page, known by its row and column, and saved", (o, log().get("bill"), t))
o = act({"click": "Add a candle"}, {"click": "Add a candle"}, {"click": "Add a candle"}); check(log().get("candles") == 3, "press a button three times that the page draws anew each time", (o, log().get("candles")))
o = act({"click": "Place order"}, {"wait_for": "Order placed"}); check(log().get("submitted") and "Order placed for Grace" in o[0], "press a button far below the fold", o)
u = json.load(open(USER)); check(u["lost"] == start and u["clicks"] == 0 and not u["text"], "the user's window kept its focus throughout", u)
a.close(); [p.kill() for p in (server, person)]; done()
