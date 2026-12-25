"""A tree and an expander, for tree.py."""
import json, os, gi
gi.require_version("Gtk", "3.0"); from gi.repository import GLib, Gtk; GLib.set_prgname("CuTree"); GLib.set_application_name("CuTree")
log = {"leaf": "", "expander": False}
def save(**k): log.update(k); json.dump(log, open(os.environ["CU_FIXTURE_LOG"] + ".new", "w")); os.replace(os.environ["CU_FIXTURE_LOG"] + ".new", os.environ["CU_FIXTURE_LOG"])
store = Gtk.TreeStore(str)
for metal, kids in {"Metals": ["Iron", "Copper", "Zinc"], "Woods": ["Oak", "Ash"]}.items():
    top = store.append(None, [metal]); [store.append(top, [k]) for k in kids]
tree = Gtk.TreeView(model=store); tree.append_column(Gtk.TreeViewColumn("Stuff", Gtk.CellRendererText(), text=0)); tree.set_size_request(300, 260)
def chosen(s): m, i = s.get_selected(); i and save(leaf=m[i][0])
tree.get_selection().connect("changed", chosen)
more = Gtk.Expander(label="Details"); more.add(Gtk.Label(label="The small print")); more.connect("notify::expanded", lambda e, _: save(expander=e.get_expanded()))
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL); box.pack_start(tree, True, True, 0); box.pack_start(more, False, False, 0)
w = Gtk.Window(title="CuTree"); w.add(box); w.connect("destroy", Gtk.main_quit); w.show_all(); save(); Gtk.main()
