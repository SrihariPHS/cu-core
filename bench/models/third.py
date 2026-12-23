"""Eight tasks written after the last change to cu-core, so nothing in it was made for them."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
s = open(HERE + "/second.py").read()
a, b = s.index(' "pdf": ("Open WORK/plan.pdf'), s.index("}\n_reset = reset")
s = s[:a] + r'''
 "dup": ("In Finder, make a copy of the file WORK/letter.txt in the same folder and name the copy letter-backup.txt.", None,
         lambda a: open(WORK + "/letter-backup.txt").read() == open(WORK + "/letter.txt").read() and not [x for x in os.listdir(WORK) if "copy" in x]),
 "line": ("Open WORK/list.txt in CuTextEdit, delete the whole line about milk, and save it.", lambda: open(WORK + "/list.txt", "w").write("bread\neggs\nmilk, two litres\nrice\ntea\n"),
          lambda a: open(WORK + "/list.txt").read().split() == ["bread", "eggs", "rice", "tea"]),
 "convert": ("Open WORK/pic.png in Preview and export it as a JPEG file named photo into the folder WORK/files.", png, lambda a: any(open(p, "rb").read(2) == b"\xff\xd8" for p in glob.glob(WORK + "/files/photo.jp*"))),
 "percent": ("Use Calculator to work out 17 percent of 86.40, then add 12.55. Tell me the result.", None, lambda a: ("27.24" in a or "27.238" in a) and sh("pgrep", "-x", "Calculator").returncode == 0),
 "board": ("In Google Chrome a board with cards is open. Move the card Fix tap to Doing and the card Paint fence to Done.", page("board"),
           lambda a: {p["card"]: p["to"] for p in posts()} == {"Fix tap": "Doing", "Paint fence": "Done"}),
 "tickets": ("In Google Chrome a list of tickets is open. How many open tickets does Mia have, and which of those is the oldest?", page("tickets"),
             lambda a: (lambda m: str(len(m)) in re.findall(r"\d+", re.sub(r"T-\d+", "", a)) and max(m, key=lambda x: x[4])[0] in a)([x for x in third_pages.T if x[2] == "Mia" and x[3] == "open"])),
 "settings": ("In Google Chrome a preferences page is open. Turn on the dark theme, set the text size to 24, change the start page to https://example.com/work, turn off beta features, and save.", page("settings"),
              lambda a: posts()[-1] == {"dark": "true", "size": 24, "start": "https://example.com/work", "beta": False}),
 "order": ("In Google Chrome a delivery form is open. Fill it in with the Australian phone number 0412 345 678, postcode 3056 and the note Leave it at the door, confirm it, and tell me the number it gives.", page("order"),
           lambda a: "8841" in a and posts()[-1]["ph"] == "+61412345678" and posts()[-1]["pc"] == "3056" and posts()[-1]["no"].strip().rstrip(".") == "Leave it at the door"),
''' + s[b:]
s = s.replace("posts = lambda", r'''def png():
    import struct, zlib
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d)); w, h = 240, 160
    open(WORK + "/pic.png", "wb").write(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(b"".join(b"\0" + b"".join(bytes((x, y, 120)) for x in range(w)) for y in range(h)))) + ch(b"IEND", b""))
sys.path.insert(0, HERE_); import third_pages
posts = lambda''', 1).replace("new = r'''", "new = 'HERE_ = ' + repr(HERE) + r'''", 1).replace('HERE + "/second_pages.py"', 'HERE + "/third_pages.py"').replace("8921", "8922")
# A tool given as a path to a program, not a socket, is started as that program (`<program> mcp`).
s = s.replace("posts = lambda", 'PROG = lambda t: ROOT + "/build/cu" if t.endswith(".sock") else t\nposts = lambda', 1)
s = s.replace('exec(compile(src,', "for x, y in SWAPS: assert x in src; src = src.replace(x, y)\nexec(compile(src,")
SWAPS = [('{"command": ROOT + "/build/cu"', '{"command": PROG(sock)'), ('mcp_servers.cu.command="{ROOT}/build/cu"', 'mcp_servers.cu.command="{PROG(sock)}"'),
         ("close_finder(os.path.expanduser(sock))", "close_finder(os.path.expanduser('~/.cu/dev.sock'))")]
exec(compile(s, HERE + "/second.py", "exec"), {"__file__": HERE + "/second.py", "__name__": "__main__", "SWAPS": SWAPS})
