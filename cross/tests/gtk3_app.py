#!/usr/bin/env python3
"""A disposable GTK 3 app with the controls computer use has to handle. It writes what really happened to $CU_FIXTURE_LOG."""
import json, os, sys
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

title = sys.argv[1] if len(sys.argv) > 1 else "CuFixture"
GLib.set_prgname(title); GLib.set_application_name(title)
log = dict(name="", search="", notes="alpha beta gamma", agree=False, size="Small", volume=20.0, count=0, status="Idle", sheetText="", canvas=[], row=-1, rowDouble=-1, wheel=0, password="")
path = os.environ.get("CU_FIXTURE_LOG", "/tmp/cu-fixture.json")
def save(**k):
    log.update(k)
    with open(path + ".new", "w") as f: json.dump(log, f)
    os.replace(path + ".new", path)

w = Gtk.Window(title=title); w.connect("destroy", Gtk.main_quit); w.set_border_width(12); w.move(60, 40)
outer = Gtk.Box(spacing=16); left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
status = Gtk.Label(label="Idle", xalign=0)
def say(s): status.set_text(s); save(status=s)

bar = Gtk.MenuBar()
def menu(parent, name, items):
    top = Gtk.MenuItem(label=name); sub = Gtk.Menu(); top.set_submenu(sub); parent.append(top)
    for i in items:
        if isinstance(i, tuple): menu(sub, *i)
        else: m = Gtk.MenuItem(label=i); m.connect("activate", lambda _, i=i: say("Menu " + i)); sub.append(m)
menu(bar, "File", ["New", "Save As…"]); menu(bar, "Format", ["Bold", ("Table", ["Insert Row", "Insert Column", "Delete Row"])])

def field(name, key, **k):
    box = Gtk.Box(spacing=6); e = Gtk.Entry(**k); l = Gtk.Label(label=name + ":"); l.set_mnemonic_widget(e); box.pack_start(l, False, False, 0); box.pack_start(e, True, True, 0)
    e.connect("changed", lambda e: save(**{key: e.get_text()})); left.pack_start(box, False, False, 0); return e
name = field("Full name", "name"); search = field("Search items", "search"); field("Password", "password", visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD)
search.connect("activate", lambda e: say("Searched " + e.get_text()))
notes = Gtk.TextView(); notes.get_accessible().set_name("Notes"); b = notes.get_buffer(); b.set_text(log["notes"]); notes.set_size_request(280, 60)
b.connect("changed", lambda b: save(notes=b.get_text(b.get_start_iter(), b.get_end_iter(), True)))
agree = Gtk.CheckButton(label="I agree"); agree.connect("toggled", lambda c: save(agree=c.get_active()))
sizes = Gtk.Box(spacing=6); size = Gtk.ComboBoxText(); [size.append_text(s) for s in ["Small", "Medium", "Large", "Extra Large"]]; size.set_active(0); size.connect("changed", lambda c: save(size=c.get_active_text()))
sizes.pack_start(Gtk.Label(label="Size:"), False, False, 0); sizes.pack_start(size, True, True, 0)
volume = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1); volume.set_value(20); volume.get_accessible().set_name("Volume"); volume.connect("value-changed", lambda s: save(volume=s.get_value()))
count = Gtk.SpinButton.new_with_range(0, 100, 1); count.get_accessible().set_name("Count"); count.connect("value-changed", lambda s: save(count=s.get_value_as_int()))
buttons = Gtk.Box(spacing=6)
def button(text, f): b = Gtk.Button(label=text); b.connect("clicked", lambda _: f()); buttons.pack_start(b, False, False, 0); return b
def load(): say("Loading"); GLib.timeout_add(1500, lambda: say("Loaded 42 records"))
def sheet():
    d = Gtk.Dialog(title="Sheet", transient_for=w, modal=True); e = Gtk.Entry(placeholder_text="Sheet field"); e.connect("changed", lambda e: save(sheetText=e.get_text()))
    d.get_content_area().add(e); d.add_button("Confirm Sheet", 1); d.show_all()
    if d.run() == 1: say("Confirmed " + e.get_text())
    d.destroy()
button("Load Data", load); button("Open Sheet", lambda: GLib.timeout_add(400, sheet)); button("Greyed", lambda: None).set_sensitive(False); button("Later", lambda: GLib.timeout_add(1500, sheet))
area = Gtk.EventBox(); area.add(Gtk.Label(label="Hold here")); area.get_accessible().set_name("Context Area")
context = Gtk.Menu(); [context.append(m) or m.connect("activate", lambda _, s=s: say(s + "d")) for s in ["Archive", "Duplicate"] for m in [Gtk.MenuItem(label=s)]]; context.show_all()
area.connect("button-press-event", lambda _, e: context.popup_at_pointer(e) if e.button == 3 else None)
for c in [notes, agree, sizes, volume, count, buttons, area, status]: left.pack_start(c, False, False, 0)

canvas = Gtk.DrawingArea(); canvas.set_size_request(320, 180)
canvas.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK)
def draw(_, c): c.set_source_rgb(.3, .2, .7); c.paint(); c.set_source_rgb(1, 1, 1); c.set_font_size(24); c.move_to(20, 45); c.show_text("CANVAS TARGET")
def event(kind):
    def f(_, e): log["canvas"].append(dict(kind=kind, x=int(e.x), y=int(e.y), button=getattr(e, "button", 0) if kind != "move" else 0, state=int(e.state), type=int(e.type))); save()
    return f
canvas.connect("draw", draw); canvas.connect("button-press-event", event("down")); canvas.connect("button-release-event", event("up")); canvas.connect("motion-notify-event", event("move"))
canvas.connect("scroll-event", lambda _, e: save(wheel=log["wheel"] + (1 if e.direction == Gdk.ScrollDirection.UP else -1)))
rows = Gtk.ListStore(str, int); [rows.append([f"Item {i + 1}", i * 7 % 1000]) for i in range(2000)]
table = Gtk.TreeView(model=rows); [table.append_column(Gtk.TreeViewColumn(n, Gtk.CellRendererText(), text=i)) for i, n in enumerate(["Name", "Value"])]
table.get_selection().connect("changed", lambda s: save(row=s.get_selected_rows()[1][0].get_indices()[0] + 1 if s.count_selected_rows() else -1)); table.connect("row-activated", lambda _, p, c: save(rowDouble=p.get_indices()[0] + 1))
scroll = Gtk.ScrolledWindow(); scroll.set_size_request(320, 200); scroll.add(table)
right.pack_start(canvas, False, False, 0); right.pack_start(scroll, True, True, 0)
all = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8); all.pack_start(bar, False, False, 0); outer.pack_start(left, True, True, 0); outer.pack_start(right, True, True, 0); all.pack_start(outer, True, True, 0)
w.add(all); w.show_all(); save(); Gtk.main()
