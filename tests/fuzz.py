#!/usr/bin/env python3
"""Pages nobody wrote by hand: random controls with random names, in a random mood (slow, stalling, redrawing itself, moving about),
and random steps on them. After every act the page's own events say what really happened, and that is held against what was claimed.

    CU=build/cu CU_SOCK=~/.cu/dev.sock python3 tests/fuzz.py --app <name or pid> [--pages 20] [--seed 1] [--mood slow] [--open 'command {url}']

wrong    done was said, and the page knows something else. This must never happen.
refused  an error was given for something that can be done.
FRONT    the user's window lost the front, or got text that was meant for the app. Only with --user: a window that writes
         {"lost": times, "name": its text} to the file named by CU_USER_LOG (cross/tests/win_app.c, user_app.py).
--front: the app is brought to the front for every act, and the user's window must have it again after. --typing (Mac): the user
types all the while, in a window of their own. --branches: what folds is a branch of a tree, where one click only chooses it.
Any page can be repeated with --seed N --pages 1."""
import argparse, collections, http.server, json, os, random, re, shlex, subprocess, sys, threading, time
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(here, "..", "cross", "tests"))
from client import Agent
p = argparse.ArgumentParser(); p.add_argument("--app", default=""); p.add_argument("--open"); p.add_argument("--pages", type=int, default=20); p.add_argument("--seed", type=int, default=1); p.add_argument("--acts", type=int, default=6)
p.add_argument("--mood"); p.add_argument("--kind"); p.add_argument("--port", type=int, default=8941); p.add_argument("--seconds", type=float, default=1e9); p.add_argument("--out"); p.add_argument("--user"); p.add_argument("--typing", action="store_true"); p.add_argument("--tabs", action="store_true"); p.add_argument("--front", action="store_true"); p.add_argument("--branches", action="store_true"); p.add_argument("-v", action="store_true"); o = p.parse_args()
MOODS = ["calm", "slow", "redraw", "stall", "shift"]; ALL = "cmd+a" if sys.platform == "darwin" else "ctrl+a"
THINGS = "Amber Birch Cedar Delta Ember Fjord Grove Hazel Iris Jade Kelp Lilac Maple North Ocean Pearl Quartz River Stone Tulip Umber Violet Willow Yarrow Zephyr".split()
ENDS = ["", "", " name", " of guest", " (optional)", " No. 2", " & more", " über", " – total"]
WORDS = ["Grace Höpper", "42", "O'Neil", "a, b; c", "50% off", "日本語", "two  spaces", "UPPER lower", "x", "https://example.com/?q=1&r=2", "The quick brown fox jumps over the lazy dog", "¡olé!", "-3.5", "C:\\temp\\new", "“quoted”", "tab-separated"]
OPTIONS = [["Java", "JavaScript", "Python"], ["Dark red", "Red", "Light red", "Blue"], ["1", "10", "100"], ["Small", "Medium", "Large", "Extra Large"], ["Australia", "Austria", "Brazil", "Japan"], ["Yes", "No", "Not sure"], ["Économie", "Première", "Affaires"]]

def page(seed):
    r = random.Random(seed); names = r.sample(THINGS, len(THINGS)); controls = []; used = set()
    kinds = ["text", "text", "area", "number", "range", "date", "select", "check", "radio", "toggle", "count", "rich", "list", "tabs", "cells", "fold", "late", "ask", "menu"]
    kinds = [o.kind] * 4 if o.kind else r.sample(kinds, r.randint(6, 13))
    for i, k in enumerate(kinds):
        c = dict(id=i, kind=k, name=names.pop() + r.choice(ENDS), style=r.randrange(4), on=r.choice(["input", "change"]), gap=r.random() < 0.15, value="", after=r.choice([0, 150, 600]))
        if r.random() < 0.15 and controls:  # one name begins like another
            like = controls[-1]["name"].split(" ")[0] + " " + r.choice(["again", "two", "of host"])
            if all(x["name"] != like for x in controls): c["name"] = like
        if k in ("number", "range"): c["step"] = r.choice([1, 5, 10] if k == "range" else [1, 1, 5]); c["min"] = 0; c["max"] = c["step"] * r.choice([10, 20, 100]); c["value"] = str(c["step"] * 2)
        if k in ("select", "radio", "list", "tabs", "menu"):
            free = [x for x in OPTIONS if not set(x) & used]
            if not free: continue
            c["options"] = r.choice(free); used |= set(c["options"]); c["value"] = "" if k in ("menu", "list") else c["options"][0]
        if k in ("check", "toggle", "fold"): c["value"] = r.random() < 0.3
        if k in ("count", "ask"): c["value"] = 0
        if k == "date": c["value"] = "2026-05-04"
        if k == "cells": c["rows"] = [names.pop() for _ in range(3)]; c["cols"] = r.sample(["January", "February", "March", "April"], 3); c["value"] = {f"{a}, {b}": str(r.randrange(90)) for a in c["rows"] for b in c["cols"]}
        controls.append(c)
    return dict(seed=seed, mood=o.mood or MOODS[seed % 5], controls=controls)

def move(r, c, now):
    """A way to do something to this control: the steps, and what the page then knows."""
    k, name, v = c["kind"], c["name"], now
    if k in ("text", "area", "rich", "late"):
        w = r.choice(WORDS) + ("\nand a second line" if k == "area" and r.random() < 0.3 else ""); first = [{"click": "Add " + name}] if k == "late" and not c.get("shown") else []
        ways = ["set", "set", "over"] + (["type", "into"] if not v else ["replace"] if v.split(" ")[0] and v.count(v.split(" ")[0]) == 1 and k != "rich" else [])
        if o.tabs and k == "area" and c["on"] == "change": ways = ["set"]  # in a text area of a Mac app the tab key writes a tab
        way = r.choice(ways) if not first else r.choice(["set", "into"] if not v else ["set"])
        leave = [{"key": "tab"}] if c["on"] == "change" and k in ("text", "area") else []  # typing is only typing: this box tells the page when it is left
        if way == "set": return first + [{"set": name, "value": w}], w, way
        if way == "into": return first + [{"type": w, "into": name}], w, way
        if way == "type": return [{"click": name}, {"type": w}] + leave, w, way
        if way == "over": return [{"click": name}, {"key": ALL}, {"type": w}] + leave, w, way
        a = v.split(" ")[0]; return [{"replace": name, "find": a, "with": "NEW"}], v.replace(a, "NEW", 1), way
    if k in ("number", "range"): x = c["step"] * r.randint(0, c["max"] // c["step"]); return [{"set": name, "value": r.choice([x, str(x)])}], str(x), "set"
    if k == "date": x = f"{r.randint(1990, 2040)}-{r.randint(1, 12):02}-{r.randint(1, 28):02}"; return [{"set": name, "value": x}], x, "set"
    if k == "select": x = r.choice(c["options"]); return ([{"set": name, "value": x}], x, "set") if r.random() < 0.6 else ([{"click": name}, {"click": x}], x, "open")
    if k in ("radio", "list", "tabs"): x = r.choice(c["options"]); return [{"click": x}], x, "click"
    if k == "menu": x = r.choice(c["options"]); return [{"click": name}, {"click": x}], x, "open"
    if k in ("check", "toggle", "fold"):
        if r.random() < 0.5: x = r.random() < 0.5; return [{"set": name, "value": x}], x, "set"
        if k == "fold" and o.branches: return ([{"double_click": name}], not v, "double") if r.random() < 0.7 else ([{"click": name}], v, "choose")
        return [{"click": name}], not v, "click"
    if k == "count": n = r.choice([1, 1, 2, 3, 5]); return ([{"click": name, "times": n}] if r.random() < 0.5 else [{"click": name}] * n), v + n, "click"
    if k == "cells": cell = r.choice(list(v)); w = str(r.randrange(100, 999)); return [{"set": cell, "value": w}], {**v, cell: w}, "set"
    if k == "ask": yes = r.random() < 0.7; return [{"click": "Remove " + name}, {"click": "Yes, remove it" if yes else "Keep it"}], v + yes, "answer"

spec, log, lock = None, {}, threading.Lock()
html = open(os.path.join(here, "fuzz", "page.html"), "rb").read()
class H(http.server.BaseHTTPRequestHandler):
    def answer(self, body, kind="application/json"): self.send_response(200); self.send_header("Content-Type", kind); self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_GET(self): self.answer(json.dumps(spec).encode()) if self.path.startswith("/spec") else self.answer(html, "text/html; charset=utf-8")
    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with lock:  # the page before may be heard from late: it must not take the place of this one
            if d["seed"] == spec["seed"] and (d["seed"] != log.get("seed") or d["n"] > log["n"]): log.clear(); log.update(d)
        self.answer(b"{}")
    def log_message(self, *a): pass

def known(): return {int(k): v for k, v in log.get("state", {}).items()} if log.get("seed") == spec["seed"] else {}
def until(ok, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if ok(): return True
        time.sleep(0.02)
    return ok()

def judge(exp, steps, whose, t):
    """What is wrong with what the page knows, one entry for every control that does not hold what it should."""
    out = []
    for c in spec["controls"]:
        if c["id"] in exp and known().get(c["id"]) != exp[c["id"]]:
            mine = [(s, w) for s, (x, w) in zip(steps, whose) if x is c]
            out.append(("WRONG" if mine else "TOUCHED", spec["mood"], c["kind"] + ("/" + c["on"] if c["kind"] in ("text", "area") else ""), mine[0][1] if mine else "-", seed, turn, steps if not mine else [s for s, _ in mine], f"wanted {exp[c['id']]!r}, page knows {known().get(c['id'])!r}", t[:500]))
    return out

def person():
    """How often the user's window lost the front, and what is written in it."""
    if mac: return mac.away, (typist.wrong() if typist else "") + " ".join(sorted(w for w in mac.who if "keys:" not in w))  # who has the keys: see --typing
    for _ in range(40):
        try: u = json.load(open(os.environ["CU_USER_LOG"], encoding="utf-8")); return u.get("lost", 0), u.get("name") or u.get("text") or ""
        except (ValueError, OSError): time.sleep(0.02)
    return 0, ""

spec = page(o.seed); http.server.ThreadingHTTPServer.daemon_threads = True; http.server.ThreadingHTTPServer.request_queue_size = 128  # a page says a lot at once: with 5, Windows turns some of it away
server = http.server.ThreadingHTTPServer(("127.0.0.1", o.port), H); threading.Thread(target=server.serve_forever, daemon=True).start(); browser = None
a = Agent(); a.tool("apps")  # before the browser: Chromium on Linux looks once, as it starts, whether anybody wants to read it
if o.open: browser = subprocess.Popen(shlex.split(o.open.replace("{url}", f"http://127.0.0.1:{o.port}/")), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
app = o.app or str(browser.pid); done = collections.Counter(); bad = []; start = time.time(); took = []; slow = []; front = mac = typist = None
if sys.platform == "darwin":  # the user is in Finder, and it is looked at every 20 ms whether they still are
    sys.path.insert(0, here); from front import Front
    # Read once while its window can be seen: a page Chrome has hidden before anybody has read it stays unknown (a known fault, also in 3.1).
    until(lambda: known(), 25); time.sleep(1); a.tool("state", app=app); subprocess.run(["open", "-a", "Finder"]); time.sleep(1)
    if o.typing: import tempfile; from front import Typist; typist = Typist(os.path.join(here, "../build/CuFuzz.app/Contents/MacOS/CuFuzz"), os.path.join(tempfile.mkdtemp(prefix="cu-user-"), "log.json"))
    mac = Front(); until(lambda: mac.name(mac.now()) == "Finder", 10)  # not a test beside this one, which is just opening its app
    mac.__enter__(); mac.who.discard(''); o.user = "Finder"; front = person()
for seed in range(o.seed, o.seed + o.pages):
    if time.time() - start > o.seconds: break
    if browser and app == str(browser.pid) and browser.poll() is not None: print("the app has ended"); done["no page"] += 1; break
    spec = page(seed); r = random.Random(seed * 7919)
    if not until(lambda: known(), 25 if done else 60): print("the page did not come up", seed, "\n         " + "\n         ".join(a.tool("state", app=app)[0].splitlines()[:70]) if o.v and not done["no page"] else ""); done["no page"] += 1; continue
    if not done: start = time.time()  # not from when the browser was started
    a.act(app, {"wait_for": f"Page {seed}", "timeout": 10})
    if o.user and not front: a.act(o.user, {"focus": True}); time.sleep(1); front = person()
    for turn in range(o.acts):
        if browser and app == str(browser.pid) and browser.poll() is not None: break
        now = {c["id"]: c["value"] for c in spec["controls"]}; steps, whose, want = [], [], dict(now)
        for c in r.sample(spec["controls"], min(len(spec["controls"]), r.randint(1, 4))):
            s, w, way = move(r, c, want[c["id"]]); steps += s; whose += [(c, way)] * len(s); want[c["id"]] = w
        t, err, ms = a.act(app, *steps, **({"foreground": True} if o.front else {})); took.append(ms / len(steps)); slow.append((round(ms), spec["mood"], seed, turn, steps))
        if o.user and not (mac and o.front):
            back = not o.front or until(lambda: any(o.user.lower() in l.lower() and l.endswith(" front") for l in a.tool("apps")[0].splitlines()), 1); now_front = person()
            if not back or now_front[1] != front[1] or now_front[0] - front[0] > o.front: done["FRONT"] += 1; bad.append(("FRONT", spec["mood"], "-", "-", seed, turn, steps, f"{front} before, now {now_front}{'' if back else ', and it is not in front again'} {' '.join(l for l in t.splitlines() if l.startswith('note'))}"))
            front = now_front
        if err:
            m = re.search(r"step (\d+)", t); at = int(m[1]) - 1 if m else 0; c, way = whose[min(at, len(whose) - 1)]; done["refused"] += 1; done["steps"] += at
            until(lambda: False, 1.0)
            # What the steps before the refused one did is judged like any other, and the rest must be as it was. Only of the refused one's own control nothing can be said.
            first = {x["id"]: i for i, (x, _) in reversed(list(enumerate(whose)))}
            exp = {k: want[k] if m and first.get(k, at) < at else now[k] for k in now if k != c["id"] and (m or k not in first)}
            until(lambda: all(known().get(k) == v for k, v in exp.items()), 3); wrong = judge(exp, steps, whose, t)
            if wrong: done["WRONG"] += 1
            bad += wrong; bad.append(("refused", spec["mood"], c["kind"], way, seed, turn, steps[at] if at < len(steps) else None, t.split("\n")[0][:300]))
        else:
            right = until(lambda: known() == want, 3); done["steps"] += len(steps); done["right" if right else "WRONG"] += 1
            if not right: bad += judge(want, steps, whose, t)
        if bad and bad[-1][4:6] == (seed, turn):
            [print(*b[:7], "\n      ", *b[7:], flush=True) for b in bad if b[4:6] == (seed, turn)]
            if o.v: print("       the page heard", "; ".join(log.get("heard", [])), "\n       after", steps, "\n         " + "\n         ".join(a.tool("state", app=app)[0].splitlines()[:70]), flush=True)
        for c in spec["controls"]: c["value"] = known().get(c["id"], c["value"]); c["shown"] = str(c["id"]) in log.get("open", {})
        if err and re.search("dialog|Remove", t): a.act(app, {"click": "Keep it"})
table = collections.Counter((b[0], b[2], b[3], b[1]) for b in bad)
print(json.dumps(dict(done)), f"{sum(took) / max(1, len(took)):.0f} ms a step, {time.time() - start:.0f} s"); [print(f"{n:4} ", *k) for k, n in table.most_common(40)]
print("slowest:"); [print(f"{m[0]:6} ms ", *m[1:]) for m in sorted(slow, key=lambda m: -m[0])[:8]]
if done["steps"] and done["right"] == 0 and not done["no page"]:
    # A run that only refused actions can otherwise look green without testing
    # a completed act. Keep the fuzz result honest when a platform regresses
    # into rejecting every useful operation.
    print("WRONG no act completed successfully; refusal-only runs are not coverage")
    done["WRONG"] += 1
if o.out: json.dump(dict(done=done, bad=bad), open(o.out, "w"), indent=1)
a.close()
if typist: print(f'the user typed {typist.total} letters meanwhile'); typist.stop()
if browser: browser.kill()
sys.stdout.flush(); os._exit(bool(done["WRONG"] or done["FRONT"] or done["no page"]))
