#!/usr/bin/env python3
"""Branches of a tree and other things that open and close.   cu --space -- python3 tests/tree.py"""
import json, os, subprocess, sys, tempfile, time
from client import Agent, check, done
LOG = tempfile.mkdtemp() + "/tree.json"
app = subprocess.Popen([sys.executable, os.path.dirname(os.path.abspath(__file__)) + "/tree_app.py"], env={**os.environ, "CU_FIXTURE_LOG": LOG}, stderr=subprocess.DEVNULL); time.sleep(2)
a = Agent(); act = lambda *s: a.act("CuTree", *s)
def log(): time.sleep(0.15); return json.load(open(LOG))
out = a.tool("state", app="CuTree")[0]; check("(collapsed)" in out and "Copper" not in out, "a closed branch says so", out)
o = act({"set": "Metals", "value": True}, {"click": "Copper"}); check(not o[1] and log()["leaf"] == "Copper", f"open it and choose a leaf ({o[2]:.0f} ms)", (o, log()))
o = act({"set": "Metals", "value": True}); check(not o[1] and "Copper" in a.tool("state", app="CuTree")[0], "open stays open", o)
o = act({"set": "Metals", "value": False}); check(not o[1] and "Copper" not in a.tool("state", app="CuTree")[0], "and close it", o)
o = act({"set": "Details", "value": True}); check(not o[1] and log()["expander"] is True, "an expander", (o, log(), out))
app.kill(); done()
