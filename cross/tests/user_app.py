#!/usr/bin/env python3
"""Stands in for the user: a window in front with a text box. Logs what reached it and every loss of focus."""
import json, os, sys
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
from gi.repository import GLib, Gtk
GLib.set_prgname("TheUser")
path = os.environ["CU_USER_LOG"]; log = dict(text="", lost=0, clicks=0)
def save(**k): log.update(k); open(path + ".new", "w").write(json.dumps(log)); os.replace(path + ".new", path)
w = Gtk.Window(title="TheUser"); w.set_default_size(1000, 760); w.move(20, 10); t = Gtk.TextView(); w.add(t); b = t.get_buffer()
b.connect("changed", lambda b: save(text=b.get_text(b.get_start_iter(), b.get_end_iter(), True)))
t.connect("focus-out-event", lambda *_: save(lost=log["lost"] + 1)); t.connect("button-press-event", lambda *_: save(clicks=log["clicks"] + 1))
w.connect("destroy", Gtk.main_quit); w.show_all(); save(); Gtk.main()
