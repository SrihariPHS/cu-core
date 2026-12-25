#!/usr/bin/env python3
"""The generated page as a native app: python3 gtk.py <3|4> <url of fuzz.py>. The same controls, moods and rules as page.html, made of
GTK's own widgets. It reports what its widgets told it by signals, not what they show."""
import collections, json, random, sys, threading, time, urllib.request
import gi
four = sys.argv[1] == "4"; url = sys.argv[2].rstrip("/"); gi.require_version("Gtk", sys.argv[1] + ".0")
from gi.repository import Gio, GLib, Gtk
GLib.set_prgname("fuzzgtk")

spec, state, opened, n = None, {}, {}, 0; heard = collections.deque(maxlen=24); quiet = 0; dialogs = []; last = {}
def ask(path, body=None): return json.loads(urllib.request.urlopen(url + path, None if body is None else json.dumps(body).encode(), timeout=5).read() or b"{}")
outbox = collections.deque(); wake = threading.Semaphore(0)
def post():
    while True:
        wake.acquire(); body = outbox.popleft()
        try: ask("/log", body)
        except OSError: pass
threading.Thread(target=post, daemon=True).start()
def send(): global n; n += 1; outbox.append(json.loads(json.dumps(dict(n=n, seed=spec["seed"], state=state, open=opened, heard=list(heard))))); wake.release()

def commit(c, v, redraw=True):
    if quiet: return
    at, i = spec["seed"], c["id"]; heard.append(f"{time.monotonic() * 1000 % 1e6:.0f} {c['kind']} c{i} {v if not callable(v) else '+'!r}")
    def go():
        if spec["seed"] != at: return
        state[i] = v(state[i]) if callable(v) else v; send()
        if redraw and spec["mood"] == "redraw": GLib.idle_add(draw)
    if spec["mood"] != "slow": return go()
    # Slow, but in order.
    now = time.monotonic(); last[i] = max(now + .12 + random.random() * .5, last.get(i, 0) + .003); GLib.timeout_add(int((last[i] - now) * 1000), go)

# ---- where the two versions of GTK differ
def add(box, w, wide=False): box.append(w) if four else box.pack_start(w, wide, wide, 0)
def put(w, child): w.set_child(child) if four else w.add(child)
def box(across=False): return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL if across else Gtk.Orientation.VERTICAL, spacing=6)
def empty(b):
    if four:
        while b.get_first_child(): b.remove(b.get_first_child())
    else:
        for w in b.get_children(): w.destroy()
def call(w, name): w.update_property([Gtk.AccessibleProperty.LABEL], [name]) if four else w.get_accessible().set_name(name)
def left(w, f):
    if four: k = Gtk.EventControllerFocus(); k.connect("leave", lambda *_: f()); w.add_controller(k)
    else: w.connect("focus-out-event", lambda *_: f() and False)

def named(c, w):
    """The ways apps say what a box is called."""
    row = box(True)
    if c["style"] in (0, 1):
        l = Gtk.Label(label=c["name"] + (":" if c["style"] else "")); add(row, l)
        if not c["style"]: l.set_mnemonic_widget(w)
    elif c["style"] == 3 and isinstance(w, Gtk.Entry): w.set_placeholder_text(c["name"])
    else: call(w, c["name"])
    add(row, w); return row

def written(c, w, text, whole=True):
    """Tells of every letter, or only when it is left or Return is pressed."""
    if c["on"] == "input": return text[1].connect("changed", lambda *_: commit(c, text[0](), False))
    done = lambda *_: text[0]() != state[c["id"]] and commit(c, text[0]())
    left(w, done)
    if isinstance(w, Gtk.Entry): w.connect("activate", done)

def text(c):
    w = Gtk.Entry(); w.set_text(str(state[c["id"]])); written(c, w, (w.get_text, w)); return named(c, w)
def area(c):
    w = Gtk.TextView(); w.set_size_request(300, 50); b = w.get_buffer(); b.set_text(state[c["id"]]); written(c, w, (lambda: b.get_text(*b.get_bounds(), True), b)); w.set_accepts_tab(False); return named(c, w)
def number(c):
    w = Gtk.SpinButton.new_with_range(c["min"], c["max"], c["step"]); w.set_value(float(state[c["id"]])); w.connect("value-changed", lambda *_: commit(c, str(int(w.get_value())))); return named(c, w)
def slider(c):
    w = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, c["min"], c["max"], c["step"]); w.set_size_request(260, -1); w.set_value(float(state[c["id"]]))
    w.connect("value-changed", lambda *_: str(round(w.get_value())) != state[c["id"]] and commit(c, str(round(w.get_value())), False)); return named(c, w)
def select(c):
    if four: c = {**c, "style": c["style"] % 2}  # GTK 4 gives a drop-down no other name than that of a label
    if four: w = Gtk.DropDown.new_from_strings(c["options"]); w.set_selected(c["options"].index(state[c["id"]])); w.connect("notify::selected", lambda *_: commit(c, c["options"][w.get_selected()]))
    else:
        w = Gtk.ComboBoxText(); [w.append_text(x) for x in c["options"]]; w.set_active(c["options"].index(state[c["id"]])); w.connect("changed", lambda *_: commit(c, w.get_active_text()))
    return named(c, w)
def check(c): w = Gtk.CheckButton(label=c["name"]); w.set_active(state[c["id"]]); w.connect("toggled", lambda *_: commit(c, w.get_active())); return w
def radio(c):
    f = Gtk.Frame(label=c["name"]); b = box(True); put(f, b); first = None
    for x in c["options"]:
        if four: w = Gtk.CheckButton(label=x); first and w.set_group(first)
        else: w = Gtk.RadioButton.new_with_label_from_widget(first, x)
        first = first or w; w.set_active(state[c["id"]] == x); w.connect("toggled", lambda w, x=x: w.get_active() and commit(c, x)); add(b, w)
    return f
def toggle(c): w = Gtk.Switch(); w.set_active(state[c["id"]]); w.connect("notify::active", lambda *_: commit(c, w.get_active())); return named({**c, "style": c["style"] % 3}, w)
def count(c): w = Gtk.Button(label=c["name"]); w.connect("clicked", lambda *_: commit(c, lambda v: v + 1)); return w
def listed(c):
    w = Gtk.ListBox(); call(w, c["name"])
    for x in c["options"]:
        r = Gtk.ListBoxRow(); r.name = x; put(r, Gtk.Label(label=x, xalign=0)); w.append(r) if four else w.add(r)
        if state[c["id"]] == x: w.select_row(r)
    # Some apps answer to the choice, some to the press.
    w.connect("row-selected" if c["on"] == "input" else "row-activated", lambda _, r: r and (c["on"] != "input" or r.name != state[c["id"]]) and commit(c, r.name)); return w
def tabs(c):
    w = Gtk.Notebook(); call(w, c["name"])
    for x in c["options"]: w.append_page(Gtk.Label(label="What is on " + x), Gtk.Label(label=x))
    if not four: w.show_all()
    w.set_current_page(c["options"].index(state[c["id"]])); w.connect("switch-page", lambda _, p, i: c["options"][i] != state[c["id"]] and commit(c, c["options"][i])); return w
def cells(c):
    def edited(row, k, to): commit(c, lambda v: {**v, f"{row}, {k}": to})
    if four:  # a table of GTK 4: every cell is a widget
        rows = Gtk.StringList.new(c["rows"]); w = Gtk.ColumnView(model=Gtk.NoSelection(model=rows))
        for k in ["Name"] + c["cols"]:
            f = Gtk.SignalListItemFactory()
            def bind(_, item, k=k):
                row = item.get_item().get_string()
                if k == "Name": return item.set_child(Gtk.Label(label=row))
                e = Gtk.Entry(width_chars=6); e.set_text(state[c["id"]][f"{row}, {k}"]); item.set_child(e)
                done = lambda *_: e.get_text() != state[c["id"]][f"{row}, {k}"] and edited(row, k, e.get_text())
                left(e, done); e.connect("activate", done)
            f.connect("bind", bind); w.append_column(Gtk.ColumnViewColumn(title=k, factory=f))
        return w
    m = Gtk.ListStore(*[str] * (len(c["cols"]) + 1)); w = Gtk.TreeView(model=m)
    for r in c["rows"]: m.append([r] + [state[c["id"]][f"{r}, {k}"] for k in c["cols"]])
    def took(_, at, to, i): m[int(at)][i] = to; edited(m[int(at)][0], c["cols"][i - 1], to)
    for i, k in enumerate(["Name"] + c["cols"]):
        d = Gtk.CellRendererText(); w.append_column(Gtk.TreeViewColumn(k, d, text=i))
        if i: d.set_property("editable", True); d.connect("edited", took, i)
    return w
def fold(c): w = Gtk.Expander(label=c["name"]); put(w, Gtk.Label(label="What is inside " + c["name"])); w.set_expanded(state[c["id"]]); w.connect("notify::expanded", lambda *_: commit(c, w.get_expanded())); return w
def late(c):
    b = box(); w = Gtk.Button(label="Add " + c["name"]); add(b, w)
    def field(): e = Gtk.Entry(); call(e, c["name"]); e.set_text(state[c["id"]]); e.connect("changed", lambda *_: commit(c, e.get_text(), False)); add(b, e); four or b.show_all()
    if str(c["id"]) in opened: field()
    def come():
        if str(c["id"]) not in opened: opened[str(c["id"])] = True; draw() if spec["mood"] == "redraw" else field(); send()
    w.connect("clicked", lambda *_: GLib.timeout_add(c["after"] or 1, come)); return b
def question(c):
    w = Gtk.Button(label="Remove " + c["name"])
    def come():
        d = Gtk.Window(title=f"Remove {c['name']}?", transient_for=window, modal=True); b = box(); put(d, b); add(b, Gtk.Label(label=f"Really remove {c['name']}?")); dialogs.append(d)
        for label, more in (("Yes, remove it", 1), ("Keep it", 0)):
            k = Gtk.Button(label=label); k.connect("clicked", lambda _, more=more: (dialogs.remove(d), d.destroy(), commit(c, lambda v: v + more))); add(b, k)
        d.present() if four else d.show_all()
    w.connect("clicked", lambda *_: GLib.timeout_add(c["after"] or 1, come)); return w
def menu(c):
    w = Gtk.MenuButton(label=c["name"])
    if four:
        m = Gio.Menu(); g = Gio.SimpleActionGroup(); w.insert_action_group("m", g); w.set_menu_model(m)
        for i, x in enumerate(c["options"]): act = Gio.SimpleAction.new(f"a{i}", None); act.connect("activate", lambda *_, x=x: commit(c, x)); g.add_action(act); m.append(x, f"m.a{i}")
    else:
        m = Gtk.Menu(); w.set_popup(m)
        for x in c["options"]: i = Gtk.MenuItem(label=x); i.connect("activate", lambda _, x=x: commit(c, x)); m.append(i)
        m.show_all()
    return w
MAKE = dict(text=text, area=area, rich=lambda c: area({**c, "on": "input"}), date=text, number=number, range=slider, select=select, check=check, radio=radio, toggle=toggle, count=count, list=listed, tabs=tabs, cells=cells, fold=fold, late=late, ask=question, menu=menu)

def held(w):
    """The control that has the caret, by its place in the form. It keeps it when all is made anew, or GTK gives it to the first one."""
    while w and w.get_parent() != form: w = w.get_parent()
    return list(form).index(w) if w else None
def draw(fresh=False):
    global quiet; quiet += 1; scroll = side.get_vadjustment().get_value(); had = None if fresh else held(window.get_focus()); window.set_focus(None); empty(form)
    for c in spec["controls"]: w = MAKE[c["kind"]](c); w.set_margin_top(500 if c["gap"] else 6); add(form, w)
    if had is not None: list(form)[had].child_focus(Gtk.DirectionType.TAB_FORWARD)
    head.set_text(f"Page {spec['seed']}"); four or window.show_all(); quiet -= 1
    if scroll: GLib.idle_add(lambda: side.get_vadjustment().set_value(scroll) and False)
def new(s):
    global spec
    while dialogs: dialogs.pop().destroy()
    spec = s; state.clear(); opened.clear(); last.clear(); [state.__setitem__(c["id"], c["value"]) for c in s["controls"]]; draw(True); send()
def follow():
    seen = None
    while True:
        try: s = ask("/spec")
        except OSError: return GLib.idle_add(loop.quit)
        if s and s["seed"] != seen: seen = s["seed"]; GLib.idle_add(new, s)
        time.sleep(.06)
def mood():
    if spec and spec["mood"] == "stall" and random.random() < .35: time.sleep(.15 + random.random() * .5)
    if spec and spec["mood"] == "shift":
        empty(banner)
        if random.random() < .5: add(banner, Gtk.Label(label=f"News of the hour: number {random.randrange(99)}")); four or banner.show_all()
    return True

if four: Gtk.init()
window = Gtk.Window(title="Fuzz GTK"); window.set_default_size(760, 820); all_ = box(); put(window, all_); banner = box(); head = Gtk.Label(); side = Gtk.ScrolledWindow(); form = box()
add(all_, banner); add(all_, head); add(all_, side, True); put(side, form); side.set_vexpand(True); loop = GLib.MainLoop(); window.connect("close-request" if four else "delete-event", lambda *_: loop.quit())
window.present() if four else window.show_all()
threading.Thread(target=follow, daemon=True).start(); GLib.timeout_add(420, mood); loop.run()
