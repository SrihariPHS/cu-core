#!/usr/bin/env python3
"""The same controls as gtk3_app.py, in GTK 4. It writes what really happened to $CU_FIXTURE_LOG."""
import json, os, sys
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk

title = sys.argv[1] if len(sys.argv) > 1 else "CuFixture"
GLib.set_prgname(title); GLib.set_application_name(title)
log = dict(name="", search="", notes="alpha beta gamma", agree=False, size="Small", volume=20.0, count=0, status="Idle", sheetText="", canvas=[], row=-1, rowDouble=-1, wheel=0, password="")
path = os.environ.get("CU_FIXTURE_LOG", "/tmp/cu-fixture.json")
def save(**k):
    log.update(k)
    with open(path + ".new", "w") as f: json.dump(log, f)
    os.replace(path + ".new", path)
def named(w, s): w.update_property([Gtk.AccessibleProperty.LABEL], [s]); return w
def add(box, *ws): [box.append(w) for w in ws]; return box
H, V = Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL

def start(app):
    w = Gtk.ApplicationWindow(application=app, title=title); left, right = Gtk.Box(orientation=V, spacing=8), Gtk.Box(orientation=V, spacing=8)
    status = Gtk.Label(label="Idle", xalign=0)
    def say(s): status.set_text(s); save(status=s)
    menus = Gio.Menu()
    def command(name): a = Gio.SimpleAction.new(name.lower().replace(" ", "-").replace("…", ""), None); a.connect("activate", lambda *_: say("Menu " + name)); app.add_action(a); return Gio.MenuItem.new(name, "app." + a.get_name())
    f, fmt, table = Gio.Menu(), Gio.Menu(), Gio.Menu(); f.append_item(command("New")); f.append_item(command("Save As…")); fmt.append_item(command("Bold")); [table.append_item(command(n)) for n in ("Insert Row", "Insert Column", "Delete Row")]
    fmt.append_submenu("Table", table); menus.append_submenu("File", f); menus.append_submenu("Format", fmt)

    def field(name, key, e=None):
        e = e or Gtk.Entry(hexpand=True); l = Gtk.Label(label=name + ":"); l.set_mnemonic_widget(e); e.connect("changed", lambda e: save(**{key: e.get_text()})); left.append(add(Gtk.Box(spacing=6), l, e)); return e
    field("Full name", "name"); search = field("Search items", "search"); field("Password", "password", Gtk.PasswordEntry(hexpand=True)); search.connect("activate", lambda e: say("Searched " + e.get_text()))
    notes = named(Gtk.TextView(), "Notes"); notes.set_size_request(280, 60); b = notes.get_buffer(); b.set_text(log["notes"]); b.connect("changed", lambda b: save(notes=b.get_text(b.get_start_iter(), b.get_end_iter(), True)))
    agree = Gtk.CheckButton(label="I agree"); agree.connect("toggled", lambda c: save(agree=c.get_active()))
    names = ["Small", "Medium", "Large", "Extra Large"]; size = Gtk.DropDown.new_from_strings(names); size.connect("notify::selected", lambda c, _: save(size=names[c.get_selected()]))
    volume = named(Gtk.Scale.new_with_range(H, 0, 100, 1), "Volume"); volume.set_value(20); volume.connect("value-changed", lambda s: save(volume=s.get_value()))
    count = named(Gtk.SpinButton.new_with_range(0, 100, 1), "Count"); count.connect("value-changed", lambda s: save(count=s.get_value_as_int()))
    def button(text, f): b = Gtk.Button(label=text); b.connect("clicked", lambda _: f()); return b
    def load(): say("Loading"); GLib.timeout_add(1500, lambda: say("Loaded 42 records"))
    def sheet():
        d = Gtk.Window(title="Sheet", transient_for=w, modal=True); e = Gtk.Entry(placeholder_text="Sheet field"); e.connect("changed", lambda e: save(sheetText=e.get_text()))
        d.set_child(add(Gtk.Box(orientation=V, spacing=8), e, button("Confirm Sheet", lambda: (say("Confirmed " + e.get_text()), d.destroy())))); d.present()
    grey = button("Greyed", lambda: None); grey.set_sensitive(False)
    area = named(Gtk.Button(label="Context Area"), "Context Area"); menu = Gio.Menu()
    for s in ("Archive", "Duplicate"): a = Gio.SimpleAction.new(s.lower(), None); a.connect("activate", lambda *_, s=s: say(s + "d")); app.add_action(a); menu.append(s, "app." + s.lower())
    pop = Gtk.PopoverMenu.new_from_model(menu); pop.set_parent(area); g = Gtk.GestureClick(button=3); g.connect("pressed", lambda *_: pop.popup()); area.add_controller(g)
    add(left, notes, agree, add(Gtk.Box(spacing=6), Gtk.Label(label="Size:"), size), volume, count, add(Gtk.Box(spacing=6), button("Load Data", load), button("Open Sheet", lambda: GLib.timeout_add(400, sheet)), grey, button("Later", lambda: GLib.timeout_add(1500, sheet))), area, status)

    canvas = Gtk.DrawingArea(); canvas.set_size_request(320, 180)
    def draw(_, c, *a): c.set_source_rgb(.3, .2, .7); c.paint(); c.set_source_rgb(1, 1, 1); c.set_font_size(24); c.move_to(20, 45); c.show_text("CANVAS TARGET")
    canvas.set_draw_func(draw)
    def event(kind, x, y, button=0, state=0, type=0): log["canvas"].append(dict(kind=kind, x=int(x), y=int(y), button=button, state=int(state), type=type)); save()
    g = Gtk.GestureClick(button=0); g.connect("pressed", lambda g, n, x, y: event("down", x, y, g.get_current_button(), g.get_current_event_state(), 5 if n == 2 else 4)); g.connect("released", lambda g, n, x, y: event("up", x, y)); canvas.add_controller(g)
    m = Gtk.EventControllerMotion(); m.connect("motion", lambda m, x, y: event("move", x, y, 0, m.get_current_event_state())); canvas.add_controller(m)
    s = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL); s.connect("scroll", lambda s, dx, dy: save(wheel=log["wheel"] - (1 if dy > 0 else -1)) or True); canvas.add_controller(s)
    model = Gtk.StringList.new([f"Item {i + 1}|{i * 7 % 1000}" for i in range(2000)]); pick = Gtk.SingleSelection(model=model, autoselect=False, can_unselect=True); pick.set_selected(Gtk.INVALID_LIST_POSITION)
    table = Gtk.ColumnView(model=pick)
    for i, n in enumerate(["Name", "Value"]):
        f = Gtk.SignalListItemFactory(); f.connect("setup", lambda _, it: it.set_child(Gtk.Label(xalign=0))); f.connect("bind", lambda _, it, i=i: it.get_child().set_text(it.get_item().get_string().split("|")[i])); c = Gtk.ColumnViewColumn(title=n, factory=f); c.set_expand(True); table.append_column(c)
    pick.connect("notify::selected", lambda s, _: save(row=s.get_selected() + 1 if s.get_selected() < 2000 else -1)); table.connect("activate", lambda _, i: save(rowDouble=i + 1))
    scroll = Gtk.ScrolledWindow(child=table, vexpand=True); scroll.set_size_request(320, 200); add(right, canvas, scroll)
    page = add(Gtk.Box(orientation=V, spacing=8), Gtk.PopoverMenuBar.new_from_model(menus), add(Gtk.Box(spacing=16), left, right)); w.set_child(page); w.present(); save()
app = Gtk.Application(application_id="dev.cu." + title, flags=Gio.ApplicationFlags.NON_UNIQUE); app.connect("activate", start); app.run()
