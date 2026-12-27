"""Count presses on a page that replaces menu buttons. cu --space -- python3 tests/menu.py"""
from pathlib import Path
import shutil, subprocess, tempfile, time
from client import Agent, check, done

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    page = Path(d, "menu.html")
    page.write_text("""<!doctype html><title>Menu redraw</title>
<div id="buttons"></div><div id="popup"></div><script>
for (const name of ['Leaf', 'Closes', 'Twice', 'Hover', 'Duplicate', 'File fruit', 'Stays']) {
    let presses = 0, picks = 0;
    const row = document.createElement('div');
    buttons.append(row);
    function draw(open) {
        const button = document.createElement('button');
        button.textContent = name;
        button.role = 'menuitem';
        if (name !== 'Leaf') button.setAttribute('aria-expanded', open);
        button.onclick = () => {
            presses++;
            if (name === 'Leaf') return draw(false);
            draw(true);
            popup.innerHTML = '<div role="menu"><button role="menuitem">Pick fruit</button></div>';
            popup.querySelector('button').onclick = () => { picks++; popup.replaceChildren(); draw(false); };
            if (name === 'File fruit' && presses === 1) popup.querySelector('button').textContent = 'Loading';
            if (presses === 1 || name === 'Twice') setTimeout(() => {
                if (name !== 'Stays') popup.replaceChildren();
                draw(false);
                if (name === 'Duplicate') row.append(row.firstChild.cloneNode(true));
            }, 300);
        };
        row.replaceChildren(button, name + ' counts ' + presses + '/' + picks);
    }
    draw(false);
}
</script>""")
    log = Path(d, "browser.log")
    browser = subprocess.Popen([shutil.which("chromium") or "google-chrome", "--no-sandbox", "--user-data-dir=" + d + "/profile", "--no-first-run",
        "--force-renderer-accessibility", page.as_uri()], stderr=log.open("w"))
    a = Agent(); APP = str(browser.pid)
    def state(): return a.tool("state", app=APP)[0]
    try:
        # A build server's browser takes 8 to 14 seconds to show its first window.
        begun = time.monotonic()
        while "Leaf counts" not in (screen := state()):
            if browser.poll() is not None or time.monotonic() - begun > 60:
                check(False, "the browser shows the page", (f"exit {browser.poll()}", screen, log.read_text(errors="replace")[-1500:]))
                raise SystemExit(1)
            time.sleep(0.2)
        print(f"the browser showed the page after {time.monotonic() - begun:.1f} s", flush=True)
        def case(name, step, counts, fails=True):
            result = a.act(APP, {"click": name}, {"wait": 650}, step)
            screen = state()
            check(result[1] == fails and name + " counts " + counts in screen, name + " presses/picks " + counts, (result, screen))
        case("Leaf", {"click": "Missing command"}, "1/0")
        case("Closes", {"click": "Pick fruit"}, "2/1", False)
        case("Twice", {"click": "Missing command"}, "2/0")
        case("Hover", {"hover": "Missing command"}, "1/0")
        case("Duplicate", {"click": "Missing command"}, "1/0")
        result = a.act(APP, {"menu": "File fruit > Pick fruit"})
        check(not result[1] and "File fruit counts 2/1" in state(), "reopen an intermediate menu once", result)
        case("Stays", {"click": "Missing command"}, "1/0")
    finally:
        a.close()
        browser.terminate()
        browser.wait()
done()
