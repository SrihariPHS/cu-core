# Design

Goal: the fewest, shortest model turns, without disturbing the person at the computer. A 5 ms click that makes the model look
again costs a 2 to 10 s turn, so turns come first and milliseconds second.

1. **The answer is the check.** Every act returns the difference between before and after. If nothing changed in the tree but the
   picture did, it says so and shows the picture.
2. **Batches that survive reality.** Steps are resolved when they run. A label that is not there yet is waited for; an element
   that was rebuilt is found again; an ambiguous label stops the batch with the choices listed, because pressing the wrong
   button is worse than asking. The first failure stops the batch and says what was on screen.
3. **Read little.** One line per useful element. Rows out of view are counted, not listed. Text that repeats its parent is dropped.
4. **Ask the element first.** Accessibility actions and values where they exist, then keys and mouse sent to that window only,
   then reading the picture.
5. **Never guess that it worked.** Values are read back. A press on a disabled item is not a success, even where the system says so.

## macOS (`mac/`, `cu.c`)

One daemon holds the permissions and the warm state; `cu` is a small C client that pipes MCP to its socket
(`$CU_SOCK` or `~/.cu/core.sock`).

- `Snapshot.swift` reads a level of the tree at a time with several requests in flight; the app answers them in one go.
- `KeyFocus.swift` makes a window key without raising it, with the window-server records yabai found. The user's app is told
  nothing, so it keeps the keyboard.
- macOS cannot stop an app from putting itself in front as it starts, so `FrontGuard` watches for a few seconds after `open` and
  gives the front back, unless the user clicked or used cmd+tab, or an agent asked for the front.
- `Sessions.swift`: one session per connection, with its own window per app. Agents take turns in an app; a turn is given up while
  waiting. Before any key, the caret must be in this agent's own window, or nothing is typed.
- Save and Open panels of sandboxed apps belong to another process. Keys for them go to whoever really owns the window.
- An app only takes note that a document has changed when it is done with an event. Text written through accessibility is none, so
  an event that means nothing follows it; without one the document closes without a question and the text is lost.
- Posted keys are on their way for a while, and a press through accessibility would overtake them. Typing ends when the field shows
  the text, not when the keys are sent.
- Rows out of view cost an app milliseconds each. What they said is remembered as a hint where to look, never as an answer: a hit is
  read again, and a search that ran out of time goes on where it stopped. "Gone" says so when not every row was looked at.
- A long page (more than 5000 elements, or more than there is time for) is not walked: the browser is asked what is in view and
  where a name is, with the search it has for screen readers (`Page.swift`). That is quicker than a walk and covers the whole page.
  What was left out leaves a gap, and nothing takes its name or its id from across one. What the steps used is always read again,
  in view or not. That search does not look at the hint in an empty box, so those are looked through too.
- Nothing goes by an app's name. What a control is follows from what it can do (it has an on and an off, it opens, it holds text),
  and `tests/strange.py` drives apps built to be unfamiliar. What cannot be told that way is per toolkit, not per app: Chromium
  describes its pages only when asked, and has to be asked again when another program switched that off.
- An open native menu takes the whole keyboard, whoever opened it. While an agent works, a tap on real key presses hands them to the
  app in front (`UserKeys` in `KeyFocus.swift`), so the user can go on writing with an agent's menu open.
  What is pressed in the last instant before a menu opens would still end up in it, so for that long every plain key is handed over.
- An app that opens a menu or carries something takes the keyboard and brings its window up. `Quiet.swift` keeps word of that from the
  user's app, gives the keyboard back and puts the windows back in order. What is carried is dropped on what lies on top, whoever
  it belongs to, so the agent's window first goes out from under it.
- Many boxes are only taken note of when they are left. After writing in one, the caret goes somewhere else before the next press or
  at the end of the act, and comes back. A page may draw itself anew for that, so what is pressed next is looked up again: a press on
  a control that has just been replaced succeeds and nobody hears of it.
- Saying yes is no proof. A web slider in Chromium accepts a value and stays where it is, a number box says it gave up the caret and
  keeps it, and the option that is chosen already is un-chosen by a press. So what a step was to change is looked at afterwards.
- Buttons that open and close say `open` or `closed`, and a cell of a table is found as "row, column".
- Parts of a window that no element covers are compared with the picture once, so a canvas is pointed out instead of missed.

`tests/fuzz.py` looks for the faults nobody thought of: it makes up windows and pages, with controls, names, moods (slow, frozen for
moments, drawing themselves anew) and orders of steps from a seed, and compares what cu reports with what the app itself says it was
told. The same seeds run on every system; see `tests/fuzz/README.md`.

## Linux and Windows (`cross/`)

No daemon: every agent runs its own `cu mcp`. `engine.rs` (batches, waiting, diffs), `screen.rs` (the printed form) and `steps.rs`
are shared, and answer in the same form as the Mac. `platform.rs` is all a system has to provide.

**Linux.** `dbus.rs` is a small D-Bus client that sends a whole level of questions at once; that is why a window reads in about
10 ms. `x11.rs` gives each agent its own pointer and keyboard (X calls it MPX) and, while it acts, makes them the app's main ones,
so menus and grabs use the agent's and not the user's. `guard.rs` watches for windows that take the user's keyboard because of
something an agent did and gives it back within about 2 ms, unless the user clicked or used a shortcut, or started the app
themselves. `space.rs` is `--space`: Xvfb, a window manager and a session bus of its own, all of which end with it.

Per toolkit, found the hard way: GTK 3 raises a window when asked for focus (so it is clicked instead), counts inserted text in
bytes, and GTK 4 knows places only inside a window. Firefox answers "none" to the first question of each kind, so each is asked
once in advance. Chromium describes its pages only when started with a switch, which `open` adds.

**Windows.** `windows.rs` asks UI Automation for a window in one call, with the filter for rows in view evaluated by the app.
Input is posted to the control at that point. For shortcuts, the app's own view of which keys are held is set while it handles
them; the real keyboard is not touched. "The app is done" means it stopped using processor time. Standard controls are also read
without UI Automation, as a fallback.
