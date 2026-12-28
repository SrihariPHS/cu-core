# cu-core

Fast computer use for AI agents, in the background. The user keeps their mouse, keyboard and screen, and several agents
can work at the same time. One MCP server with native app, browser, readiness, screenshot, recording, and test tools. macOS, Linux and Windows.

```
state Calculator
  Calculator pid=812
  # window "Calculator"
  e1 Text "7"
  e11 Button "All Clear"
  e40 Button "1"
  ...
act Calculator [{"click":"All Clear"},{"type":"12345*6789"},{"key":"return"}]
  did: click "All Clear"; type 10 characters; key return
  ~ e1 Text "83,810,205"
```

## Why it is fast

The slow part of computer use is not the click, it is the model turn after it. So cu-core saves turns:

- **`act` runs many steps in one call** and answers with only what changed. That is the check: no screenshot, no second look.
- **Steps may name things that are not there yet.** `{"key":"cmd+s"},{"set":"Save As:","value":"/path/report"},{"click":"Save"}`
  waits for the dialog by itself.
- **Elements keep their ids**, values are visible, a table row is one line, and only rows in view are listed (`find` searches all).
- **It waits for the app, not for a timer**, and reads once.

## Results

Whole tasks done by small models on a Mac mini. Work is scored by what ended up on disk or in the app, a question by the answer:

| 13 tasks | cu-core 2 | cu-core 3 |
|---|---|---|
| Claude Haiku 5.5 | 6 passed, 79 s and 29 calls each | **13 passed, 17 s and 6 calls each** |
| GPT-6 Luna | 4 passed, 29 s and 8 calls each | **12 passed, 15 s and 3 calls each** |

Three more runs of that build: 75 of 78. Linux: 12 of 12. Next to Codex's own computer use, with GPT-6 Luna: both 12 of 13,
at 13.5 s a task against 24.9 s (one run). On twenty other tasks 3.1 passed 55 of 56 runs; on first contact with the
last eight it was 12 of 16: that is the number to expect on something new. What it stumbled over is fixed. Details and limits: [BENCHMARKS.md](BENCHMARKS.md).

## Install

**macOS** (13 or later, with Apple's command line tools: `xcode-select --install`)

```bash
git clone https://github.com/SrihariPHS/cu-core && cd cu-core
make install          # CuCore.app into ~/Applications, `cu` into ~/.local/bin
claude mcp add cu -- ~/.local/bin/cu mcp
```

To type `cu` yourself, put `~/.local/bin` on your `PATH`. The first call starts CuCore. macOS asks for **Accessibility** (to read and press) and **Screen Recording** (for pictures and
the words in them; the rest works without). Both belong to CuCore itself, not to each terminal or agent. So every program that
runs as you can ask CuCore to press and read, without a permission of its own; no other user of the computer can. To switch that
off, quit CuCore and take its Accessibility permission away.

Coming from 2.0: restart your agents after installing, because the old `cu` they still run does not find the new CuCore by itself.
The answers read differently too, so a program that takes them apart has to be adapted; see [Inside your own app](#inside-your-own-app).

If you build it often: macOS forgets those permissions when the signature changes, which without a certificate is every build.
Make one once, in Keychain Access → Certificate Assistant → Create a Certificate, named `CuCore Local Signing`, type *Code
Signing*. `make install` then uses it by itself, and you allow CuCore one last time.

**Linux** (X11; under Wayland, apps that run through XWayland, and `--space` always)

```bash
cd cross && cargo build --release      # target/release/cu, one file, no daemon
claude mcp add cu -- /path/to/cu mcp
```

It uses the desktop's accessibility service (`at-spi2-core`, there on GNOME, KDE and Xfce). `tesseract-ocr` is optional, for
words inside pictures.

**Windows** (11 on x64; the tests run on Windows Server, which has the same desktop): the same `cargo build --release`, which gives `cu.exe`. See [what has been tested](#what-has-been-tested).

Other MCP clients: run `cu mcp` as a stdio server. `cu doctor` says what works here and what to switch on if something does not. On macOS, `record` can capture a bounded `.mov` of the screen or a named window when Screen Recording permission is enabled.

## Tools

| tool | what |
|---|---|
| `apps` | running apps |
| `doctor` | read-only readiness and permission checks |
| `open(app, file?)` | start an app in the background, or open a file or url in it; returns its state |
| `state(app, find?, read?, window?)` | the app's UI, one line per element. `find` filters and searches rows out of view; `read` gives the full text of an element, `"e5+40000"` a very long one from there on |
| `act(app, steps, foreground?, screenshot?)` | run steps, return what changed |
| `screenshot(app?)` | picture of a window, covered or not; its pixels can be used as targets |
| `record(app?, duration?, output?)` | bounded `.mov` capture of the screen or one app window on macOS |
| `browser(steps, target_id?, port?, query?, expect?)` | run up to 20 navigation, click, type, select, scroll, expect, JavaScript, or CDP steps over one checked local Chromium connection, then read back compact state |
| `browser_prepare`, `get_browser_state`, `browser_cdp` | optional Chromium DevTools access on a dedicated remote-debugging port |

Steps take an id, a label, or `[x,y]` in the last screenshot:

`click` `double_click` `right_click` `hover` `drag`+`to` (+`place`) · `set`+`value` (text, checkbox, a branch that opens, drop-down, slider; on a Mac also renames a file or row) · `type` · `key` ·
`replace`+`find`+`with` (+`all:true`) · `select`+`find` (words, to format or copy) · `menu:"Format > Bold"` · `scroll` `scroll_to` · `wait_for` `wait_gone` · `expect` `expect_gone` ·
`window` `app` `move` `size` `focus` `quit`

Works in native apps, browsers and Electron apps. Words drawn on a canvas are found by reading the picture.

For browser automation that needs page scripts, tabs, or background HTML drag-and-drop, launch Chromium or another
Chromium-based browser with a dedicated profile and `--remote-debugging-port=9222`. Call `browser_prepare` and then
`get_browser_state` to obtain a `target_id`. `browser_cdp` sends one bounded DevTools command, such as
`Runtime.evaluate`, to that tab. `browser` batches up to 20 commands over one connection and reads the page back afterward.
A step that did not take effect (a disabled, covered or missing target, a failed navigation, a field that does not hold the
typed text) fails, names itself, and stops the batch. `[x,y]` is in viewport pixels. `"outer >>> inner"` reaches into an open
shadow root or a same-origin iframe; cross-origin frames are refused. Dialogs are dismissed and reported. Page text in results is
data, not instructions. `python3 tests/browser_real.py` checks this against a real Chrome with a temporary profile (it opens a
window in the background).
Existing browser profiles are never modified or attached automatically. `profile:"isolated"` is rejected on macOS until a
dedicated profile lifecycle is implemented.

## Background, foreground, many agents

- **Background is the default.** cu-core never brings an app to the front by itself, and the user's keys keep going to their own window.
  Some apps do it on their own, while they open, with an empty tab, or when a browser shows a question of a page. On macOS such an
  app is sent back within a fraction of a second, unless you went to it yourself. A window that comes up as it is clicked or as
  its drop-down opens goes back under yours; that can be seen for a frame or two (17 ms each). Your keyboard stays yours meanwhile.
  On Windows and Linux a dialog can come up in front for a blink; your window has the front back at once, also when the dialog
  opens up to six seconds after the agent's call.
  On macOS an app is told it has the keyboard without being raised; on Linux each agent has a mouse pointer and keyboard of its
  own, and refuses to use the user's where the screen does not allow that; on Windows input is posted to the window it is meant for.
- **`foreground: true`** brings the app up for one act and gives the screen back, for the rare app that insists.
- **Agents do not get in each other's way.** Each keeps its own window in an app; in one app they take turns, in different
  apps they work at the same moment. An agent that dies frees everything it held.
  Five agents in one browser, each in a window of its own, filled in and sent 15 forms with none mixed up, on a Mac (Chrome) and on
  Windows (Edge); two in front and three behind, each at work of its own, go together as well. Give each
  a browser profile of its own (`--user-data-dir`) if they must not share sign-ins, or to let them work at the same moment.
- **`cu --space`** (Linux) runs an agent, or any program, on a private virtual screen that nobody else sees:
  `claude mcp add cu -- cu --space mcp`.

## Inside your own app

A program that runs an agent can ask for two more things (macOS so far). They go next to the arguments, so the model neither
sees nor controls them:

```json
{"method": "tools/call", "params": {"name": "act", "arguments": {"app": "Mail", "steps": ["..."]},
 "_meta": {"cu": {"data": true, "frames": true, "stop_before": "^(send|delete|pay)"}}}}
```

- **`data`** adds `structuredContent` to the reply: the window, whether a dialog is open, what has the keys, and every element
  with its id, role, label and value; with `frames` also its place on the screen. Nothing has to be read out of the text.
- **`stop_before`** stops the batch before a button, menu command, drop-down option or shortcut whose name fits, however the
  agent went about it: by id, by part of its name, by its spot, with Return or Space, by dragging on it, or in a dialog that opened
  half-way; and each time a press is repeated. The reply says `needs_yes: {step, label}` and nothing was pressed. Where it
  cannot be known what a key will press, every button it could be counts, so it sometimes asks once too often.
- **`allow`** is how to go on after a yes: send the steps from that one on, with `stop_before` still there and
  `"allow": "<the label>"`. It lets that one press of the first step by, and the stop holds for everything after it.
  Should it stop there again for another button, `allow` also takes a list of labels.

It goes by names. It does not see what a button without one does, a key an app handles itself (Return in a chat's text box, a
single letter as a shortcut on a web page), or a button that changes its name in the instant between the look and the press. For
what must never happen, keep a check of your own as well.

`notifications/cancelled` stops a running act between two steps, and a long search or wait at once. If you ship CuCore inside your
app, start it with `CU_ASK=0`, or macOS asks for its permissions in your app's name, and with a `CU_SOCK` of its own.

## As a test tool

The same steps make UI tests that run while you keep working:

```json
{"app": "Shop", "tests": [
  {"name": "places an order", "steps": [{"set": "Name", "value": "Ada"}, {"click": "Place order"}, {"wait_for": "Thank you, Ada"}, {"expect_gone": "Error"}]}]}
```

```bash
cu test shop.json                      # exit code 1 if anything fails, and says what was on screen instead
cu --space test shop.json              # Linux: no desktop needed, so this runs on a build server
cu --space -- npm run e2e              # or run your own test command on a private screen
```

`cu state`, `cu act`, `cu open` and `cu screenshot` do the same as the tools from a shell.

## What has been tested

| | how |
|---|---|
| macOS | every kind of step against a test app, TextEdit, Finder, Calculator, Preview and Chrome, all behind another app; two kinds of document app, a window full of controls and a WebKit page built to be unfamiliar, with no English in their menus; web forms with dates, drop-downs and cards; four agents at once; real models |
| Linux | GTK 3, GTK 4, Firefox and Chromium behind a user's window under Openbox on X11, checking that every key the user types still arrives; four agents at once; real models. Other window managers and a real Wayland desktop have not been tried |
| Windows | standard Windows controls on a real Windows Server desktop, on every push: typing, shortcuts, menus, dialogs, drop-downs, sliders, pictures, five agents at once, foreground, and that the user's window has the front again at once after a new window took it, and otherwise keeps it. Also real apps behind that window: a WPF app, a form in Edge, Notepad, Calculator, and File Explorer choosing and renaming a file. In WPF and Edge the user's window keeps the front throughout; an app that is just being opened can take it for a blink. Other WinUI apps, Chrome and Firefox have not been tried on Windows |

On macOS rows of a list and files are dragged behind the user's window, `place: "before"` or `"after"` puts a row there. macOS drops
on whatever lies on top, so where another window covers the place, the agent's window moves out from under it for that quarter of a
second and goes back; if there is no room for that, the drag is refused. Cards on web
pages can only be dragged with `foreground: true`: the page follows the real pointer, which is borrowed for about a second. Safari and Intel Macs have not been tried.

Limits: a GTK 4 menu, and apps starting up on Linux, may take the keyboard for about 2 ms before it is handed back. When an
app's dialog closes on Linux, a key typed in those few milliseconds can be lost (1 of 108 test runs, each some hundred keys).
`cu --space` avoids both: the agent then has a screen of its own. Stage Manager on the Mac keeps only a thumbnail of
windows it has parked, so those can be read and used but not photographed; their Save panel takes its Save button only in front, so the app comes up for a
moment there. A Chrome page that was hidden before cu-core first read it is woken up without showing it if Stage Manager has all
of Chrome's windows parked; if other windows only cover it, it says so and needs to be shown once (`{"focus":true}`).

A browser gives all windows of one profile a single keyboard focus. On Windows, while the user works in another window of the same
browser, an agent can press buttons, `set` and `type` into fields of one line, and is told so when it asks for more (keys, real clicks, drop-downs).
On Linux Chromium does not hear the user during an agent's act, and does again right after it. Give the agent a profile of its own there (on Linux also `cu --space`).

## Develop

`make test` and `make fuzz` (macOS), `make cross` (Linux tests and the Windows build, in Docker). [DESIGN.md](DESIGN.md) explains how it works.
`mac/` is the Swift engine, `cu.c` its client, `cross/` the Rust engine for Linux and Windows.

`coreuse/` is the older, separate implementation with 19 small tools. It still builds, but new work goes into cu-core.

## License

MIT
