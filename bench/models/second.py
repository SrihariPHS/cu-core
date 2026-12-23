"""Twelve tasks written after the first thirteen, through the same runner as bench/models/run.py."""
import os, sys
ROOT_ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); HERE = os.path.dirname(os.path.abspath(__file__))
src = open(ROOT_ + "/bench/models/run.py").read()
a, b = src.index("digits = lambda"), src.index("RULE = ")
new = r'''
digits = lambda s: re.sub(r"[,\s‎]", "", s)
OURS = ("Preview", "Activity Monitor", "Font Book", "Disk Utility")
def page(name):
    def go():
        subprocess.Popen(["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--user-data-dir=/tmp/cu-bench-chrome", "--no-first-run", "--no-default-browser-check", "--new-window", f"http://127.0.0.1:{PORT}/{name}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3); subprocess.run(["open", "-a", "Finder"]); time.sleep(0.8)
    return go
def pdf():
    open(WORK + "/plan.txt", "w").write("".join(f"Section {i}: code {(i * 7919) % 10007}\n" for i in range(1, 221)))
    open(WORK + "/plan.pdf", "wb").write(subprocess.run(["/usr/sbin/cupsfilter", WORK + "/plan.txt"], capture_output=True).stdout); os.remove(WORK + "/plan.txt")
def many():
    os.makedirs(WORK + "/old")
    for i in range(3): open(f"{WORK}/files/run{i}.log", "w").write("x")
def text(): open(WORK + "/colours.txt", "w").write("".join(f"Line {i}: the colour of box {i} is colour {i % 4}.\n" for i in range(1, 41)))
def rich():
    open(WORK + "/t.txt", "w").write("Minutes\nThe budget was approved today.\nNext meeting in March.\n"); sh("textutil", "-convert", "rtf", "-output", WORK + "/minutes.rtf", WORK + "/t.txt"); os.remove(WORK + "/t.txt")
def bold():
    h = sh("textutil", "-convert", "html", "-stdout", WORK + "/minutes.rtf").stdout; return re.findall(r"<b>(.*?)</b>", h, re.S)
posts = lambda: load(WEB).get("log", [])
TASKS = {
 "pdf": ("Open WORK/plan.pdf in Preview and tell me the code of section 187.", pdf, lambda a: str(187 * 7919 % 10007) in digits(a)),
 "process": ("Use Activity Monitor to find the process ID (PID) of the process WindowServer.", None, lambda a: sh("pgrep", "-x", "WindowServer").stdout.strip() in digits(a)),
 "font": ("Use Font Book to find out how many styles the font Menlo has, and name them.", None, lambda a: ("4" in a or "four" in a.lower()) and "bold" in a.lower() and "italic" in a.lower()),
 "disk": ("Use Disk Utility to tell me the total capacity of this Mac's internal disk or its main container.", None, lambda a: "245" in digits(a) or "251" in digits(a)),
 "move": ("In Finder, move all the .log files from WORK/files into the folder WORK/old. Leave the other files where they are.", many,
          lambda a: sorted(x for x in os.listdir(WORK + "/old") if x[0] != ".") == ["run0.log", "run1.log", "run2.log"] and sorted(x for x in os.listdir(WORK + "/files") if x[0] != ".") == ["a.txt", "b.txt"]),
 "zip": ("In Finder, compress the file WORK/letter.txt into a zip archive in the same folder.", None, lambda a: any("letter" in p for p in glob.glob(WORK + "/*.zip")) and os.path.exists(WORK + "/letter.txt")),
 "replace": ("Open WORK/colours.txt in CuTextEdit, replace every colour with color, and save it.", text, lambda a: (lambda t: "colour" not in t and t.count("color") == 80 and t.count("\n") == 40)(open(WORK + "/colours.txt").read())),
 "bold": ("Open WORK/minutes.rtf in CuTextEdit, make only the word approved bold, and save it.", rich, lambda a: [x.strip() for x in bold()] == ["approved"]),
 "export": ("Open WORK/letter.txt in CuTextEdit and export it as a PDF named letter-final into the folder WORK/files.", None, lambda a: any(open(p, "rb").read(4) == b"%PDF" for p in glob.glob(WORK + "/files/letter-final*"))),
 "wizard": ("In Google Chrome a page to book a trip is open. Book a trip to Lisbon for 3 travellers in Premium class on 14 March 2027, and tell me the reference.", page("wizard"),
            lambda a: "5521" in a and posts()[-1] == {"city": "Lisbon", "n": 3, "cls": "Premium", "date": "2027-03-14"}),
 "invoices": ("In Google Chrome a list of invoices is open. Find invoice INV-1073, tell me its amount and its status, and send a reminder for it.", page("invoices"), lambda a: str(37 * 73 % 900 + 12) in digits(a) and "overdue" in a.lower() and posts() == [{"remind": "INV-1073"}]),
 "post": ("In Google Chrome a page for a new post is open. Write a post with the title Soup and the body Boil the water first. Give it the tag Recipes and publish it for the Team only.", page("post"),
          lambda a: (lambda d: d["title"] == "Soup" and d["body"].strip().rstrip(".") == "Boil the water first" and d["who"] == "Team" and d["tag"] == "Recipes")(posts()[-1])),
}
_reset = reset
def reset(n):
    _reset(n)
    for app in OURS: sh("pkill", "-x", app)
'''
src = (src[:a] + new + src[b:]).replace('ROOT + "/tests/web/serve.py"', repr(HERE + "/second_pages.py")).replace("8918", "8921").replace('web.terminate();', 'web.terminate(); [sh("pkill", "-x", x) for x in OURS];')
src = src.replace('sh("pkill", "-x", "System Settings"); sh("pkill", "-x", "Dictionary"); ', '')
src = src.replace('("Calculator", "System Settings", "Dictionary")', '("Calculator",)')  # these tasks leave the other two alone
import subprocess
busy = [x for x in ("Preview", "Activity Monitor", "Font Book", "Disk Utility", "Calculator") if subprocess.run(["pgrep", "-x", x], capture_output=True).returncode == 0]
if busy: sys.exit("not started: the owner has open: " + ", ".join(busy))
g = {"__file__": ROOT_ + "/bench/models/run.py", "__name__": "__main__"}
exec(compile(src, "heldout", "exec"), g)
