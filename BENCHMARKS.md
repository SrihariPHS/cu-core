# Benchmarks

## cu-core 3.3.0 beside Cua Driver 0.87.0 (2026-12-27)

Eight tasks from Cua's own Mac benchmark, three tries each, in one macOS VM: the same model (Claude Sonnet 5.5), the same words, turns taken in
who goes first. A window of somebody who types lies in front, and is watched every 50 ms. This was cu-core 3.3.0 as it was before the browser
tools and before the fix below.

| | cu-core | Cua Driver |
|---|---|---|
| done, all 8 tasks | **18/24** | 15/24 |
| done, 5 short tasks | 15/15 | 15/15 |
| time, 5 short tasks | **10.4 s** | 15.2 s |
| calls, 5 short tasks | **5.3** | 8.7 |
| cost, all 24 tries | **$3.75** | $5.49 |
| tries in which the user was disturbed | 8 | **3** |

Of the three long tasks cu-core did one every time and Cua none; neither did the other two. Eight tasks on one machine are few, and cu-core had been
run on this set before, so read it as a sign and not as proof.

**What disturbed the user.** Of the 8, 6 were a window that came up, one an app that took the front, and one a changed clipboard. In one try a window
stayed over the user's for 6.5 s: the question it asked came after cu-core had stopped looking. And once a window had stayed up, the next act took that
for the user's own order and left it so. Both are fixed. The longest time a window lay over the user's, on a test app looked at about once a millisecond:

| | before | now |
|---|---|---|
| typing in a box (10 times) | 1327 ms | 0 ms |
| choosing in a drop-down (10) | 1135 ms | 34 ms |
| a question that comes late | 1020 ms | 0 ms |
| a click at a place (10) | 47 ms | 49 ms |

"Now" is one run each of `tests/behind.py`, which fails above 150 ms; other runs of clicks and drop-downs gave 15 to 46 ms. So a click at a place or a
drop-down can still show the window for a picture or two of the screen. Cua Driver shows nothing there: it types the option instead of
opening the menu.

**The five short tasks once more, with the fix** (2026-12-28, 15 tries each, same VM and model):

| | cu-core 3.3.0 | Cua Driver 0.87.0 |
|---|---|---|
| done | 15/15 | 15/15 |
| time | **12.1 s** | 17.5 s |
| calls | **5.5** | 8.8 |
| cost, all 15 | **$0.58** | $1.03 |
| tries in which the user was disturbed | 0 | 0 |

The day before, three of cu-core's 15 disturbed the user. On one of the five (a sign-up page read from a picture) Cua was a little quicker, 13.6 s to
14.3 s. The window is looked at every 50 ms, so a flash of one picture can be missed. The three long tasks were not run again.

## The Mac side after 3.2: faster, and fewer false "did" (2026-12-26)

A MacBook Air (M5, macOS 27.2.1), Chrome behind other windows, every outcome checked by what the app or page itself logged or saved.

**22 fixed tasks, 4 rounds**, medians added up:

| | 3.1 | 3.2 | now |
|---|---|---|---|
| time | 6.2 s | 9.3 s | **6.4 s** |
| right | 84/88 | 88/88 | **88/88** |

3.1 is still faster at small things (one box filled: 87 ms, now 223, 3.2 289; a web form: 216, now 570, 3.2 2225; 8 rounds). It looks
less at what came of them: on hidden pages it could not choose in a drop-down in 5 of 8 rounds.

**318 turns on pages made up from a seed** (`tests/fuzz.py` with English words only; the same pages for both, two browsers at once):

| | right | wrong | a step | letters the agent reads |
|---|---|---|---|---|
| 3.2 | 314 | 4 | 506 ms | 92,604 |
| **now** | **316** | **2** | **209 ms** | **81,171** |

These seeds were chosen while the work went on, with more pages of the kinds that had been slow or wrong (text on stalling pages, sliders,
drop-downs), so they show what was fixed and not how a new page will go. On mixed pages alone it was 321 against 164 ms.

**13 whole tasks by a real model** (GPT-6.1 Terra, low effort, one run each): 3.2 12/13 in 320 s with 64 calls, now 13/13 in 232 s with 44.
Nearly all of that is one task, drawing on a canvas, where 3.2 took 114 s and failed. The other twelve took 206 and 196 s: most of
the time is the model thinking, and one run does not tell the two apart. (The script counts one more miss for both: it expects an M4, and this Mac has an M5.)

## cu-core 3.2 beside 3.1: pages made up from a seed (2026-12-25)

`tests/fuzz.py` makes up pages and windows from a number: which controls, what they are called, how the app behaves (calm, slow,
drawing itself anew after every change, freezing for up to 0.65 s, moving about). Each act is judged by what the page itself heard, not by
what cu-core says. The numbers below were never used before, and both versions got the same pages. "Wrong" is the bad one: cu-core said
"did", and it was not so. "Front lost" counts acts during which the user's window was not in front for a moment.

| | 3.1: right | wrong | refused | front lost | 3.2: right | wrong | refused | front lost |
|---|---|---|---|---|---|---|---|---|
| **Windows**, WPF (2 runs) | 54/144 | 43 | 47 | 98 | **144/144** | 0 | 0 | 0 |
| **Windows**, Windows Forms (2 runs) | 44/144 | 19 | 47 | 60 | **143/144** | 1 | 0 | 0 |
| **Windows**, Edge (1 run; the other ran out of time with 3.1) | 36/72 | 4 | 32 | 0 | **72/72** | 0 | 0 | 0 |
| **Linux**, Chromium, Firefox, GTK 3, GTK 4 (3 runs) | 143/432 | 35 | 254 | 8 | **432/432** | 0 | 0 | 0 |
| **Mac**, AppKit, SwiftUI, WebKit, Chrome (2 runs) | 52/144 | 26 | 66 | 0 | **144/144** | 0 | 0 | 0 |

(One Windows Forms page of 3.1 never came up, which is why its row does not add up. Half the runs asked for the app to be brought to the front for every act.)

Read it with care. 3.2 was made better with the help of this very test (other numbers, the same generator), so it shows what was
fixed and not how a new app will go. Many of the refusals of 3.1 on Linux and Windows are kinds of control it did not know, such as dates and sliders.

Much longer runs of 3.2 alone, on Windows, nine kinds of window and mood, each on every push. The last three: 2,081 right, 1 wrong, 0 refused;
1,966 right, 2 wrong, 0 refused; 2,188 right, 1 wrong, 1 refused. So about 1 act in 1,500 goes wrong unnoticed there, nearly always on a page that answers slowly.

## cu-core 3.1: the final build (2026-12-23)

After an independent review made cu-core stricter (it refuses steps it does not understand, does not guess between two buttons of
one name, and says so when a field did not take the text), all 33 tasks were run once more, to see whether small models cope:

| | first 13 | 12 harder | 8 written last | time | calls | tokens read |
|---|---|---|---|---|---|---|
| **Haiku** | **12/13** | **12/12** | **8/8** | **12.1 s** | **5.4** | **61k** |
| **Luna** | **12/13** | **12/12** | **7/8** | **16.1 s** | **3.6** | **110k** |

They cope, at the speed of the build before it. The misses: Dictionary found no dictionary entry on this Mac that day, and both
models answered from what they know. The script only looks at the answer and calls that a pass; it is counted as a miss here, and
the same may be hidden in the earlier runs of that one task. Luna once said what it was about to do and stopped. The slowest task
is moving files in Finder (69 s and 55 s): the models drag them instead of copying and moving, and took from 12 to 137 s in
earlier runs.

## cu-core 3.1: tasks it was not made for (2026-12-23)

The thirteen tasks below had been used to improve cu-core, so more were written. Same Mac, same models, same scoring by what is
on disk or on the page afterwards. Averages are per task and include the model's own time.

**Eight tasks written last** (`bench/models/third.py`: copy a file, delete a line, convert a picture, a sum, a board with cards,
a filtered table, a settings page, a form that says no first). The first row is the honest one for "never seen before":

| | passed | time | calls | tokens read |
|---|---|---|---|---|
| Haiku, first contact | 6/8 | 24.5 s | 9.9 | 126k |
| Luna, first contact | 6/8 | 16.8 s | 3.6 | 103k |
| **Haiku, after the fixes** (two runs) | **16/16** | **13.6 s** | **5.4** | **50k** |
| **Luna, after the fixes** (two runs) | **15/16** | **15.7 s** | **3.1** | **92k** |

**Twelve harder tasks** (`bench/models/second.py`: a long PDF, Activity Monitor, Font Book, Disk Utility, moving and zipping files,
replacing, bold, PDF export, a booking wizard, paged invoices, a rich editor), one run each:

| | passed | time | calls | tokens read |
|---|---|---|---|---|
| Haiku, first contact | 11/12 | 19.1 s | 9.1 | 95k |
| Luna, first contact | 7/12 | 24.9 s | 6.2 | 167k |
| Haiku, morning | 10/12 | 22.1 s | 9.0 | 138k |
| Luna, morning | 9/12 | 15.1 s | 3.8 | 112k |
| **Haiku, 3.1** | **12/12** | **12.2 s** | **5.8** | **50k** |
| **Luna, 3.1** | **12/12** | **14.9 s** | **3.4** | **104k** |

The one miss at the end: Luna wrote what it was about to do and stopped. The scores after the fixes are on tasks the fixes came
from, so they show that the faults are gone, not how an unknown task will go; for that take the first contact. What went wrong and
is fixed: menus of an app behind read as greyed out; a full path only worked in panels labelled "Save As:"; cards on web pages
could not be carried; opening a folder was reported as an error; `⏎` was not understood; a drag that moved nothing passed as done.
One of Luna's morning runs was first counted wrong by the test and is counted right here (the raw file still says 8). In between,
at midday, the same tasks gave 22/24 and 29/32. The invoice task only looked at the last reminder that was sent; it now wants
exactly one. The final build is above.

## cu-core 3: whole tasks by real models (2026-12-22)

Mac mini M4, macOS 26.6.2, other work running. Models: Claude Haiku 5.5 at medium effort and GPT-6 Luna, chosen because small
models show a tool's faults first. Each got a task in plain words and only the cu tools. Scoring looks at the file, the page or
the app afterwards; tasks that ask something (a sum, a definition, a setting) are scored by the answer. Averages are per task and include the model's own time.

**Before and after, macOS** (13 tasks, one run each):

| | passed | time | calls | tokens read |
|---|---|---|---|---|
| cu-core 2, Haiku | 6/13 | 79.1 s | 29.0 | 488k |
| **cu-core 3, Haiku** | **13/13** | **16.7 s** | **6.2** | **67k** |
| cu-core 2, Luna | 4/13 | 28.8 s | 7.6 | 218k |
| **cu-core 3, Luna** | **12/13** | **14.6 s** | **3.1** | **101k** |

**The last build, macOS** (same tasks, three runs each):

| | passed | time | calls | tokens read |
|---|---|---|---|---|
| Haiku | 38/39 | 10.6 s | 4.1 | 38k |
| Luna | 37/39 | 14.0 s | 3.2 | 96k |

The three misses: Luna twice typed `renamed.txt` over the part before the extension in Finder and got `renamed.txt.txt`, which it
reported. `set` on a file now renames it properly in one step, but in three more runs Luna kept to its habit and missed each time.
Haiku once got no definition out of Dictionary. After these runs only that rename step was added.

**Against Codex's own computer use, macOS** (the same 13 tasks, one run each, later the same day, in one session; every model
worked through its tasks in a single conversation, so the times cannot be compared with the tables above):

| | passed | time | calls |
|---|---|---|---|
| Luna, Codex computer use | 12/13 | 24.9 s | |
| Luna, cu-core 3 | 11/13 | 15.2 s | 3.1 |
| **Luna, cu-core 3.1** | **12/13** | **13.5 s** | **2.4** |
| Haiku, cu-core 2 | 3/13 | 28.2 s | 9.0 |
| Haiku, cu-core 3 | 13/13 | 8.3 s | 2.9 |
| **Haiku, cu-core 3.1** | **13/13** | **7.6 s** | **2.7** |

What went wrong: with Codex computer use, Luna sent the web form without its gift wrap tick and called it done. With cu-core 3 it
missed a rename in Finder, and its web task did not count for the tool (the test browser had been closed). With 3.1 it gave up on
System Settings, which was not running, because the error did not say to open it; the error now does. An earlier 3.1 build scored
11/13 with Luna: "×" was not found on a Calculator button called Multiply, which was then fixed, and a wrong spot on the canvas.
Haiku's row is the first 3.1 build. The web task of Codex computer use was run again on its own, after two attempts that failed
because of the test setup and not the tool. The raw records of this table were not kept, so unlike the others it cannot be recounted.

**Linux** (6 tasks, one run each: Mousepad, Galculator, Firefox, Chromium, and one across three apps):

| | passed | time | calls | tokens read |
|---|---|---|---|---|
| Haiku | 6/6 | 6.5 s | 4.2 | 34k |
| Luna | 6/6 | 12.2 s | 2.8 | 85k |

Not compared: Cua Driver and Browse in their current versions.
One run per task is little: the first table shows a large difference, not an exact one. Raw results:
[`bench/models/results/`](bench/models/results/). Again: `bench/models/run.py` (macOS), `bench/models/linux.py`.

## Older: coreuse vs agent-desktop (December 2026, before cu-core 3)

Generated from the committed result files by [`bench/make_benchmarks.py`](bench/make_benchmarks.py).
Primary evidence: **fresh Mac Mini run, 2026-12-09** ([`verify-fresh-mini/`](verify-fresh-mini/)) —
sequential (never two GUI drivers at once), warm-up pass discarded, fresh server restart,
recorded pass, 7-rep micro-medians, every >5s call investigated and classified.
coreuse binary sha256 `28bc17cfe9a4198fc674b4d2d0a7096ed7f5bbcf0819440dd14e72a88e890c40` (recorded in its JSON);
agent-desktop 1.4.0 (native binary via npm; Screen Recording was **denied** for it during
the fresh run — its AX snapshot/click paths still ran; screenshots were unavailable to it).
Earlier suites follow as context: re-audit v3 (same day, heavier load, coreuse binary sha
not recorded) and re-audit v2 (pre-fix, superseded). Aside (munim) proper-test totals from
[`verify-final/`](verify-final/) are historical only — aside is excluded from testing.

## Same-load head-to-head (2026-12-12) — read this first

Interleaved on the Mac Mini: agent-desktop, coreuse, agent-desktop, coreuse, agent-desktop, coreuse (3 runs each, 13 minutes,
1-min load 15–48 for both). coreuse binary sha256 `c076c3db…`; agent-desktop 1.4.0 binary `66bd2ee6…`, byte-identical to
the npm 1.4.0 tarball. Each tool uses its own driver (the review #2 drivers, only the output path changed). A metric is
called a win only if the worse tool's best run loses to the better tool's worst run.

Apps passed per run: coreuse [10, 10, 10], agent-desktop [7, 7, 7]. Total wall per run: coreuse [46.7, 47.1, 47.0]s,
agent-desktop [42.3, 49.1, 43.1]s — **overlap, no end-to-end speed win** (agent-desktop totals include three apps that fail quickly).

| Micro (median of 7, ms) | coreuse runs | agent-desktop runs | Verdict |
|---|---|---|---|
| click | 7.53–8.02 | 73.6–337.3 (ok 7/7) | coreuse faster in every run |
| state read / snapshot | 1.22–1.45 | 144–153.7 (ok 7/7) | coreuse faster in every run |
| press Return | 1.7–63.36 | 145.1–155.1 (ok 6/7) | coreuse faster in every run |
| set_value | 33.33–35.9 | n/a (0/7 ok in every run) | no comparison |
| type 20 chars | 35.53–38.05 | n/a (0/7 ok in every run) | no comparison |

| App wall (3 runs) | coreuse | agent-desktop | Verdict |
|---|---|---|---|
| Calculator | 5.3–5.8s (3/3) | 3.8–3.9s (3/3) | agent-desktop faster in every run |
| TextEdit | 4.8–5s (3/3) | 1.2–1.3s (0/3) | agent-desktop failed every run |
| Finder | 4.5s (3/3) | 7.5–7.7s (0/3) | agent-desktop failed every run |
| Safari | 7.5–7.6s (3/3) | 4.7–5s (3/3) | agent-desktop faster in every run |
| Terminal | 4.6–4.7s (3/3) | 7.1–7.7s (3/3) | coreuse faster in every run |
| Calendar | 4.4–4.5s (3/3) | 4.3–5.6s (3/3) | overlap — no winner |
| Clock | 3.9–4s (3/3) | 3.9–5.2s (3/3) | overlap — no winner |
| Dictionary | 5–5.2s (3/3) | 4.2–5.3s (3/3) | overlap — no winner |
| System Settings | 2.1s (3/3) | 3.6–4.5s (3/3) | coreuse faster in every run |
| Reminders | 4.1s (3/3) | 1.9–3.2s (0/3) | agent-desktop failed every run |

Caveats: (1) per-app wall includes fixed settle sleeps that differ between the two drivers (the coreuse driver sleeps
longer), so per-app walls compare drivers as much as tools; micro timings time the call only. (2) agent-desktop TextEdit
failed with AMBIGUOUS_TARGET (two windows) and its driver does not retry with the window id agent-desktop suggests; this
also left its set_value/type micros with no successful reps. (3) agent-desktop Reminders is its own POLICY_DENIED limit.
(4) agent-desktop Finder: no window found. Raw JSONs, logs and drivers: [`verify-h2h-20261212/`](verify-h2h-20261212/).

## Headline (fresh Mini run, same 10 tasks for both servers)

| Server | Pass | Total wall | Calls | Snapshot med | Click med | Launch med |
|---|---|---|---|---|---|---|
| **coreuse 1.0.0** | **10/10** | **50.0s** | **65** | **31.9ms** | **130.01ms** | **573.87ms** |
| agent-desktop 1.4.0 | 9/10 | 97.2s | 71 | 663.6ms | 5066.1ms\* | 1365.0ms |

\* Agent-desktop's recorded click median is inflated by TextEdit actionability timeouts
(3 outliers, all unexplained by its driver taxonomy; TextEdit wall 39.3s).
Its 7-rep micro click median (371.0ms) is the cleaner figure;
coreuse's micro click (6.37ms) uses its cached/match
fast path and is not like-for-like (see micro caveat). Loads during the fresh runs were heavy
(loadavg 1m: coreuse 15.7→29.0,
agent-desktop 28.6→39.2) — back-to-back, so within-run gaps are the trustworthy comparison.
Coreuse passes System Settings in this run; agent-desktop's fail is Reminders (same shape as v3).
Full notes: [`verify-fresh-mini/`](verify-fresh-mini/) (drivers, run logs, RE reports).

**Relative launch (alternating reps, cold each rep, 3 apps × 3 reps):** coreuse median
464ms (n=9, 369–896) vs agent-desktop
1400ms (n=9, 1141–2131) — no overlap in this sample.

## Watch it work

Live model-driven run (one continuous batch decided by the model from layouts read
earlier in the session, filmed end-to-end): foreground Calculator + Notes, then
background Safari + Terminal behind Finder. **33 seconds total.**

![coreuse live model-driven test (33s)](benchmarks-assets/coreuse-live-final.mp4)

[foreground recording](benchmarks-assets/coreuse-foreground.mp4) ·
[background recording](benchmarks-assets/coreuse-background.mp4) ·
[frame: 9876×54 = 533,304](benchmarks-assets/frame-calculator-533304.png)

_Scripted 5-app foreground/background recordings are in the same folder
(`coreuse-foreground.mp4`, `coreuse-background.mp4`); driver: [`bench/video_test.py`](bench/video_test.py)._

## Fresh Mini results (per app)

![Fresh Mini wall times](benchmarks-assets/wall-fresh.png)

| App | coreuse | calls | agent-desktop | calls |
|---|---|---|---|---|
| Calculator | ✅ 5.9s | 9 | ✅ 6.3s | 5 |
| TextEdit | ✅ 9.2s | 9 | ✅ 39.3s | 17 |
| Finder | ✅ 2.5s | 5 | ✅ 3.5s | 7 |
| Safari | ✅ 7.6s | 7 | ✅ 7.6s | 6 |
| Terminal | ✅ 5.1s | 7 | ✅ 11.2s | 9 |
| Calendar | ✅ 4.2s | 5 | ✅ 7.1s | 6 |
| Clock | ✅ 4.2s | 5 | ✅ 6.0s | 5 |
| Dictionary | ✅ 5.2s | 6 | ✅ 6.2s | 6 |
| System Settings | ✅ 2.1s | 5 | ✅ 5.9s | 4 |
| Reminders | ✅ 3.9s | 7 | ❌ 4.0s | 6 |
| **Total** | **10/10 · 50.0s** | **65** | **9/10 · 97.2s** | **71** |

## Median latencies (fresh recorded pass)

![Median latencies fresh](benchmarks-assets/medians-fresh.png)

| Operation median | coreuse | agent-desktop |
|---|---|---|
| snapshot / state | 31.9ms | 663.6ms |
| click | 130.01ms | 5066.1ms\* |
| launch | 573.87ms | 1365.0ms |
| press | 83.94ms | 389.6ms |
| set_value | 36.73ms (low-n) | 81.8ms |
| type | 44.33ms (low-n) | 64.2ms (low-n) |

## Micro-benchmarks (fresh, 7 reps each, medians in ms, excluded from walls)

| Micro | coreuse | agent-desktop |
|---|---|---|
| snapshot Calculator (default) | 1.86 | 229.9 |
| click Calculator digit (by ref/match) | 6.37 | 371.0 |
| press Return frontmost Calculator | 100.68 | 318.8 |
| set_value TextEdit text area | 37.36 | 56.4 |
| type 20 chars TextEdit | 38.35 | 52.9 |

Note: coreuse micro snapshot/click measure its default cached/match path; agent-desktop
micro takes a fresh snapshot per rep. Recorded-pass medians above are the comparable
cross-server figures; micro corroborates within-server ordering only.

## System Settings deny-gate (post-fix verification)

Re-audit v3 recorded coreuse failing System Settings because its launch deny-gate refused
the launch itself. Commit `20392fc` removed the launch gate (launch = observation;
mutating tools stay deny-gated). Verified on the fresh build/binary (sha above):
cold `launch_app` OK, cold `get_app_state` OK, then without override `press_key`,
`activate_app` and match-resolved `click` all deny with `SAFETY_DENIED_APP`, while the
same press with `allow_denied_app=true` succeeds — exact per-step timings in
[`verify-fresh-mini/settings-evidence-mini.json`](verify-fresh-mini/settings-evidence-mini.json)
and [`verify-v3/systemsettings-probe.json`](verify-v3/systemsettings-probe.json) (pre-fix build).
The fresh recorded pass above also passes System Settings end-to-end (2.1s).
The v3 recorded FAIL itself stands as measured; it is not retroactively edited.

## Re-audit v3 (earlier 2026-12-09, heavy load 15–30, coreuse binary sha not recorded)

| Server | Pass | Total wall | Calls | Snapshot med | Click med | Launch med |
|---|---|---|---|---|---|---|
| coreuse 1.0.0 | 9/10\* | 49.4s | 64 | 33.97ms | 164.29ms | 500.1ms |
| agent-desktop 1.4.0 | 9/10 | 73.1s | 67 | 550.9ms | 599.1ms | 1397.2ms |

\* v3 coreuse fail = System Settings launch deny-gate (fixed afterwards; see above).
Agent-desktop v3 fail = Reminders Today (`POLICY_DENIED` headless). Full verdict:
[`verify-v3/VERDICT_V3.md`](verify-v3/VERDICT_V3.md). Per-app walls:

| App | coreuse | calls | agent-desktop | calls |
|---|---|---|---|---|
| Calculator | ✅ 6.1s | 9 | ✅ 6.7s | 5 |
| TextEdit | ✅ 9.5s | 9 | ✅ 23.6s | 13 |
| Finder | ✅ 3.0s | 5 | ✅ 2.5s | 7 |
| Safari | ✅ 8.0s | 7 | ✅ 7.1s | 6 |
| Terminal | ✅ 5.3s | 7 | ✅ 9.4s | 9 |
| Calendar | ✅ 4.2s | 5 | ✅ 6.9s | 6 |
| Clock | ✅ 4.2s | 5 | ✅ 6.7s | 5 |
| Dictionary | ✅ 5.1s | 6 | ✅ 5.9s | 6 |
| System Settings | ❌ 15ms | 4 | ✅ 1.3s | 4 |
| Reminders | ✅ 4.0s | 7 | ❌ 3.0s | 6 |

## History: re-audit v2 (pre-fix, superseded)

Before the poll-based launch / async-warm fixes, the order on wall and launch was reversed:

| Server | Pass | Total wall | Calls | Snapshot med | Click med | Launch med |
|---|---|---|---|---|---|---|
| coreuse 1.0.0 | 10/10 | 69.5s | 64 | 58.17ms | 241.59ms | 2777.04ms |
| agent-desktop 1.4.0 | 9/10 | 46.9s | 64 | 394.6ms | 265.8ms | 793.3ms |

Full verdict: [`verify-v2/VERDICT_V2.md`](verify-v2/VERDICT_V2.md). The v2 runs were also
load-confounded (v2 coreuse run loadavg ≈44 at outlier investigation), so treat v2→v3/fresh
absolute deltas as directional only; within-run back-to-back gaps are the evidence.
Historical aside (munim) proper-test totals, for context: 9/10 · 177.1s ·
69 calls — dominated by five reproducible 26–29s first-launch-per-app
server-internal waits; steady-state primitives were fast (snapshot 40ms, press 11ms).
Aside was dropped from scope at the maintainer's request and is not installed or tested
by the suites above. Raw data: [`verify-final/`](verify-final/).

## Reverse engineering (both servers, static, 2026-12-09)

Full reports: [`verify-fresh-mini/RE_AGENTDESKTOP.md`](verify-fresh-mini/RE_AGENTDESKTOP.md),
[`verify-fresh-mini/RE_COREUSE.md`](verify-fresh-mini/RE_COREUSE.md).

- **agent-desktop 1.4.0 is a native Rust binary** (npm package is a downloader/checksum
  shim) exposing **75 MCP tools**: fresh AX walks with qualified refs, semantic-first
  click/type tier chains with a formal disposition vocabulary, NSWorkspace launch with a
  30s budget. Headless policy denies pointer-moving tools outright — its fast hover
  medians (35–78ms) are fast *refusals* (`POLICY_DENIED`), not function; background
  modifier chords fail closed. Its batch path and Finder `list_windows` route were
  genuinely competitive in v3 (Finder wall, Calculator batch elapsed).
- **coreuse** (20 tools): poll-based launch returning at first window + async warm cache;
  4s snapshot cache; no AX observers — settles are fixed sleeps (80ms settle, 200ms
  close-check). Code-confirmed improvement backlog (not yet implemented): poll
  `close_window` outcome instead of one 200ms check (Stickies-class shape), stop
  discarding the just-taken `return_state` snapshot from cache, add a stamped-cmd+w
  close tier, centralise deny checks (drag destination and denied-app screenshots are
  currently ungated), shorten launch window-wait for windowless apps.

## Background operation

Independent background audit (v2 era; tester + concurrent watcher, frontmost asserted
every ~250ms): coreuse fully background on **16/20 apps**, 19/20 tasks
([`verify-bg2/VERDICT_BG.md`](verify-bg2/VERDICT_BG.md)). Not re-run for v3/fresh.
Code RE (above) confirms window-creating chords (`cmd+n`/`cmd+o`/`cmd+t`) still go
through stamped events after which AppKit may front the app asynchronously; coreuse
polls to restore frontmost, but a brief fronting window under load remains possible —
treat chord-background claims as qualified, not absolute.

## Overnight improvements (2026-12-09 night, Mini)

Candidate built from `overnight-integrate` (installed binary sha256 in
[`verify-overnight/coreuse-results.json`](verify-overnight/coreuse-results.json)),
validated by the same 10-app driver against the fresh-run baseline above.
Loads were heavier during overnight runs (30–70) than the baseline (15–29),
so wall comparisons are load-confounded; micro medians are the cleaner signal.

| Metric (median) | Baseline (fresh rerun) | Overnight installed | Notes |
|---|---|---|---|
| Pass | 10/10 | 10/10 | both full-driver passes |
| Total wall | 50.0s | 55.5s | overnight run loadavg 43–58 vs baseline 15–29 |
| Snapshot | 31.9ms | 47.75ms | conditional settle + cache preserve |
| Click (recorded) | 130.01ms | 180.83ms | no-effect escalation: 30/120/300ms fingerprint polls; micro click 43.5ms |
| Launch | 573.87ms | 714.23ms | result now surfaces alreadyRunning/windowSeen/waitedMs |
| Press (recorded) | 83.94ms | 117.42ms | return_state snapshot preserved (was discarded); micro press 5.7ms on build run |
| Type | 44.33ms | 144.3ms | exact-text verification (changed + contains-new-occurrence); garbled inserts now fail honestly instead of silent success |

Fixes landed: slider AXIncrement path with global wrong-well verification +
rollback (honest `EVENT_NOT_DELIVERED`, no silent corruption); typing
vk-ladder with per-char checked delivery (dropped-char root cause fixed:
discarded stamp failures); close_window 1.5s outcome poll; conditional
settle; drag-destination deny check; screenshot/zoom deny gate; AXFrontmost
tier-3 restore; deterministic DFS snapshot ids + generation-pinned lookups;
click no-effect escalation (bounded, toggle-safe).

**Speed-fix loop (rounds 21-25, after the soak):** click fingerprint checks were
staged to a 0 ms first read (common-case added latency ~0-5 ms) and typing moved to
chunked stamped-vk transactions with per-chunk verification, in-order fallback and
suffix-new-landing acceptance. Independent review #3 ran the candidate build (binary sha256 `48cafaaa…`, not the installed binary): 10/10, micro click median 7.57 ms, micro type median 35.65 ms (n=7 each, 1-min load 49–55). The installed binary (`c076c3db…`) has three runs of the same sha, and all results are 10/10. Working-agent run: micro click median 15.35 ms (n=7, 1-min load 57–96), micro type median 39.52 ms (n=7). Independent review #4 (fresh reviewer; raw JSON kept on the benchmark machine, not committed): micro click median 9.32 ms (n=7, min 8.35, max 51.63, 1-min load 34→71), micro type median 44.37 ms (n=7, min 41.37, max 51.14). Independent review #5 (fresh reviewer, same protocol, raw JSON not committed): micro click median 8.48 ms (n=7, min 8.13, max 42.58, 1-min load 79→117), micro type median 43.62 ms (n=7, min 40.59, max 59.96). The <=15 ms click target was met in two of the three installed runs; the one miss was 15.35 ms at 1-min load 57–96. The <=50 ms type target was met in all three. System Settings passes on launch plus a read-only snapshot; its quit is refused by the deny-list in all runs. Exact numbers and binary shas in [`verify-overnight/speed-loop-summary.json`](verify-overnight/speed-loop-summary.json).

**Known platform limitations (measured, both servers):** macOS Clock's
SwiftUI slider wells and WhatsApp's Electron chat-list rows ignore synthetic
pid-targeted events (AX sets, increments, stamped/plain keys, drags — even
frontmost/HID-source variants from coreuse; agent-desktop's helper moved a
Clock well once with side effects). Coreuse now fails these honestly with
zero sibling corruption (wrong-well rollback) instead of baseline's silent
no-op success. Settings screenshot gate is in place but unverifiable on the
Mini until Screen Recording is granted to the Mini binary (currently denied;
AX paths unaffected). Evidence:
[`verify-overnight/`](verify-overnight/) (driver JSONs, settings probe,
bg selftest log, BEFORE/AFTER in this section).

## Methodology & caveats — open gaps, plainly

- **Warm protocol:** unrecorded warm-up pass, fresh server restart, recorded pass;
  medians only (never means); every >5s call retried once and classified.
- **Load:** all Mini headline runs were under heavy unrelated load (v3: 15–30;
  fresh: 12–31 depending on sample). No light-load head-to-head exists yet.
  Absolute ms values are load-inflated; within-run back-to-back and alternating-rep
  comparisons are the trustworthy figures. Relative-rep spreads are reported above.
- **Single machine:** fresh/v3 headline evidence is Mac Mini only.
- **Drivers differ where a server lacks a capability** (agent-desktop batch fallbacks
  for background chords, coreuse force-fresh read-backs): per-app walls are end-to-end
  task outcomes including those fallbacks. Call counts are not like-for-like where
  batch/match features exist.
- **Stickies-class close resistance** affects both servers historically; neither fresh
  suite exercises Stickies closes. Unmeasured in fresh — listed as an open gap, with
  coreuse's likely code-level cause identified in the RE report.
- **Window-creating chords** may briefly front their app under load on coreuse
  (code-confirmed mechanism; restore poll exists). Agent-desktop refuses such chords
  headless instead (fails the task step, falls back to buttons/batch).
- **agent-desktop Screen Recording** was denied during the fresh run (AX paths ran;
  capture-dependent checks unavailable to it). Permission states are in the run logs.
- **Terminal is protocol-level** (snapshot windows≥1; coreuse additionally query-matches
  scrollback text).
- Background-audit pass = task objective met **and** zero frontmost steals in the app's
  window (watcher samples every ~250ms).

## Reproduce

```bash
python3 verify-fresh-mini/bench_coreuse_freshmini.py        # coreuse (~/.local/bin/coreuse)
python3 verify-fresh-mini/bench_agentdesktop_freshmini.py   # agent-desktop 1.4.0
python3 verify-fresh-mini/relative_launch_fresh.py          # alternating launch reps
python3 bench/make_benchmarks.py                            # regenerates this file + charts
```

Superseded raw evidence retained: [`verify-v3/`](verify-v3/), [`verify-v2/`](verify-v2/),
[`verify-final/`](verify-final/) (proper 3-way), [`verify-20/`](verify-20/) (20-app),
[`verify-2way/`](verify-2way/), [`bench/`](bench/) (10-app harness + micro),
[`verify-bg2/`](verify-bg2/) (background audit).
