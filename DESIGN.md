# cu-core v2 design

Goal: the fastest, smallest macOS computer use for agents. What matters is
**agent turns**, not tool milliseconds: a 5 ms click that forces the model to
re-read the screen costs a 2-10 s model turn. So v2 optimizes, in order:

1. **No verification turns.** Every action returns what changed (a diff of the
   compact state). Values are visible (`= "421"`), so the agent never needs a
   screenshot to read a result.
2. **Many actions per turn.** `act` takes a list of steps.
3. **Native MCP, zero startup.** The daemon speaks MCP JSON-RPC on its socket;
   `cu mcp` is a ~1 ms C shim piping stdio to it.
4. **Few tokens.** Flat state: only actionable or valued elements, short ids that
   reset every snapshot, no layout-only lines.
5. **Never steal the user's input.** AX press / set value first; keys and typing
   go to the target pid (`CGEventPostToPid`), not the global HID stream.
6. **Own permissions.** Shipped as `CuCore.app` (LSUIElement), started through
   LaunchServices so macOS grants Accessibility to CuCore itself, not to
   whichever terminal or agent launched it.

## Pieces

| file | what |
|---|---|
| `main.swift` | daemon `cu-core`: socket server, MCP + legacy line protocol, AX engine |
| `cu.c` | client `cu`: `cu mcp` (stdio <-> socket pipe) and `cu <op> args...` CLI |
| `Makefile` | builds both, bundles `CuCore.app`, ad-hoc signs, installs |

Socket: `$CU_SOCK` or `~/.cu/core.sock`.

## MCP tools (keep descriptions short: they cost tokens every session)

- `apps()` running regular apps: `Name [bundle.id]`.
- `state(app, find?)` compact state of the app's windows. Header line
  `App "Window title"`, then one line per element:
  `e7 Button "7"`, `e2 StaticText = "421"`, `e9 TextField "Search" = "abc" *focused`.
  Label = title || description || placeholder; value printed separately when it
  is a string/number and differs from the label. Layout-only roles (Group,
  SplitGroup, Splitter, ScrollArea, Toolbar without label...) are skipped but
  their children are walked. `find` filters lines case-insensitively.
  Ids are `e1..eN`, reset on every `state` call for that app (old map discarded).
- `act(app, steps, return_state=true)` runs steps in order and stops at the first
  error (reporting which step). Steps:
  `{"click":"e7"}` (AXPress; fallback: post a mouse click at the element center
  to the pid), `{"set":"e9","value":"abc"}` (AXValue), `{"type":"hello"}`
  (types into the focused element: CGEventPostToPid unicode events),
  `{"key":"cmd+shift+t"}` (modifiers cmd/shift/alt/ctrl, letters, digits,
  return/tab/escape/space/delete/arrows/home/end/pageup/pagedown/f1-f12),
  `{"scroll":"e3","dy":-5}`, `{"wait":100}` (ms), `{"focus":true}` (raise app),
  `{"move":[x,y]}` / `{"size":[w,h]}` (front window).
  After the steps, settle (re-read every 20 ms until two reads match, cap
  250 ms) and return only the lines that changed vs. the state before the act
  (`+ line` / `- line`), or `(no visible change)`. Ids in the returned diff
  come from a fresh snapshot, so they are valid for the next act.
- `screenshot(app?)` capture the app's front window (or the screen) to a PNG
  path, returned with its origin and scale.
- `safari_js(code)` run JavaScript in Safari's current tab.

## Legacy CLI

`cu ping | apps | state <app> [find] | act <app> '<json steps>' | shot [app] |
js <code>` maps onto the same functions (tab-separated line protocol), so shell
use and benchmarks keep working.

## Benchmark (tests/bench.sh)

Calculator, 12345 x 6789 = 83,810,205:
- v1: 1 state + 12 clicks + screenshot to read the result = 14 tool calls.
- v2 target: 1 `state` + 1 `act` whose diff shows `= "83,810,205"` = 2 calls.
Also median ms of state/act, bytes per state, bogus-id error, window shake
(`act` move x20, then a click still lands).
