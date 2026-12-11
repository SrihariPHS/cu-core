# cu-core

Fast, small computer use for AI agents on macOS. One MCP server, five tools,
no per-app prompts, no vision model needed.

```
state Calculator
  Calculator pid=812 front
  # window "Calculator"
  e2 StaticText "Edit field" = "7"
  e11 Button "All Clear"
  e40 Button "1"
  ...
act Calculator [{click:e11},{click:e40},{click:e41},{click:e42},{click:e30},{click:e31},
                {click:e23},{click:e32},{click:e20},{click:e21},{click:e22},{click:e53}]
  - StaticText "Edit field" = "7"
  + e59 StaticText "Last Expression" = "12,345, × 6,789"
  + e60 StaticText "Edit field" = "83,810,205"
```

Two calls, ~100 ms, and the agent can see the answer: no screenshot, no second look.

## Why it is fast

The slow part of computer use is not the click, it is the model turn after it.
cu-core cuts turns:

- **`act` runs many steps in one call** and returns only what changed on screen.
- **Values are visible** (`= "83,810,205"`, text field contents, slider values,
  table cells as `[r2,c3]`), so the agent never has to screenshot to check.
- **Ids are stable**: an element that did not change keeps its id across calls.
- **Waits on the app's own change notifications**, then reads once.
- **Warm daemon + 35 KB C client**: ~2 ms per call, no process start-up.

## Benchmark

Measured on this Mac (2026-12-09), proper warm-protocol test — warm-up pass discarded,
fresh restart, recorded pass, medians only. Same 10 long tasks for every server.
Full tables, charts, methodology and filmed runs: [BENCHMARKS.md](BENCHMARKS.md).

Latest (2026-12-12, same load, interleaved 3+3 vs agent-desktop 1.4.0): coreuse passed 10/10 in every run vs 7/10, and its single actions were ~10–100x faster (click 7.5–8.0 ms vs 74–337 ms), but end-to-end wall time overlapped (47s vs 42–49s). Table and caveats: [BENCHMARKS.md](BENCHMARKS.md#same-load-head-to-head-2026-12-12--read-this-first). The table below is older.

![Proper 3-way test — wall time per app](benchmarks-assets/wall-3way.png)

| | aside (munim) | coreuse | agent-desktop |
|---|---|---|---|
| pass | 9/10 | **10/10** | 9/10 |
| total wall (10 apps) | 177.1s* | 68.0s | **54.2s** |
| snapshot median | 40ms | **33ms** | 245ms |
| click median | 643ms | **264ms** | 523ms |
| launch median | 340ms steady-state* | 2536ms | **1119ms** |

\* Aside's total includes five 26–29s first-launch-per-app waits (server-internal;
already-running retries take 18–47ms). Details, outliers and caveats:
[BENCHMARKS.md](BENCHMARKS.md), [`verify-final/VERDICT_FINAL.md`](verify-final/VERDICT_FINAL.md).

> The cu daemon's original micro-benchmarks vs Munim/Cua Driver/Peekaboo
> (Calculator 12345×6789) predate this testing and were not re-verified here.

## Install

```bash
git clone https://github.com/SrihariPHS/cu-core && cd cu-core
make install          # builds CuCore.app into ~/Applications and `cu` into ~/.local/bin
claude mcp add cu -- ~/.local/bin/cu mcp
```

The first call starts CuCore in the background. macOS asks once for
**Accessibility** (to read and press UI) and, only if you use `screenshot` or
on-screen text reading, **Screen Recording**. Both are granted to CuCore
itself, so they never come back per app, per terminal or per agent. cu-core
sends no Apple Events, so there are no "wants to control <App>" prompts.

Other MCP clients: run `cu mcp` as a stdio server.

## Tools

| tool | what |
|---|---|
| `apps` | running apps |
| `open(app)` | launch or switch to an app; returns its state |
| `state(app, find?, menu?, ocr?)` | the app's UI, one line per element. `find` filters; `menu:"Format > Table"` lists a menu with shortcuts; `ocr:true` reads on-screen text (automatic for apps with no UI tree) |
| `act(app, steps, return_state?)` | run steps, return the change |
| `screenshot(app?)` | PNG of the app's window or the screen |

Steps: `{click:id}` or `{click:[x,y]}`, `{set:id,value}`, `{type:"text"}`,
`{key:"cmd+shift+t"}`, `{replace:id,find,with}` (edit text in place, keeps
formatting), `{menu:"Format > Bold"}`, `{scroll:id,dy}`, `{wait:ms}`,
`{focus:true}`, `{move:[x,y]}`, `{size:[w,h]}`, `{quit:true}`.

Works across native apps, Electron apps (VS Code, Notion...) and Chromium
browsers (web pages, Google Docs with screen-reader support on), which cu-core
switches into accessibility mode automatically.

## CLI

The same tools from a shell, handy for scripts and tests:

```bash
cu state Calculator
cu menu Calculator "View"
cu act Calculator '[{"click":"e11"}]'
cu open Notes
```

## Develop

```bash
make                                   # build/cu-core, build/cu
CU_SOCK=/tmp/cu-dev.sock build/cu-core # run a dev daemon (from a terminal that has Accessibility)
CU_SOCK=/tmp/cu-dev.sock python3 tests/smoke.py
```

See DESIGN.md for the reasoning behind the design.

## Also in this repo: `coreuse/` (Swift MCP server)

`coreuse/` is a second, complementary implementation: a single signed Swift
binary speaking MCP over stdio with 19 fine-grained tools (`list_apps`,
`get_app_state`, `click`/`right_click`/`hover`/`drag`/`scroll`, `set_value`,
`select_text`, `type_text`, `press_key`, `screenshot`/`zoom`, `close_window`,
`launch_app`/`activate_app`, `run_steps`, server-side `match` targeting,
snapshot cache, parallel AX walks). It was benchmarked head-to-head against
aside/munim computer use on 10 apps (`bench/`) and independently verified on
20 apps (`verify-20/VERDICT.md`): ~4x total wall time, ~5-7x click latency,
fewer tool calls. See `coreuse/README.md` for install and safety model, and
`coreuse/SYNTHESIS.md` for the architecture mapping. Background-operation
hardening (window-key acts, menu-routed shortcuts) lands on the
`background-operation` branch/PR.

## License

MIT
