# Independent verification verdict — ASIDE (munim-computer-use) vs COREUSE, 20 apps

Method: two sequential subagents (same model/variant, never parallel, shared desktop), each with its own
subprocess-stdio driver spawning ONE server process, monotonic per-call timing, every `tools/call` counted.
A = ASIDE-only (`bench_aside.py`), B = COREUSE-only (`bench_coreuse.py`). Parent re-derived every number below
from `aside-results.json` / `coreuse-results.json` (wall sums check out: 417.7s / 110.6s). Prior bench numbers
were not used. Drivers differ in polling/wait strategy — see caveats; wall comparisons carry that confound.

## Scoreboard (20 apps)

| App | ASIDE | s | calls | COREUSE | s | calls |
|---|---|---|---|---|---|---|
| Calculator | ✅ | 6.5 | 17 | ✅ | 3.4 | 12 |
| TextEdit | ✅ | 30.4 | 14 | ✅ | 4.8 | 14 |
| Finder | ✅ | 1.9 | 5 | ✅ | 0.9 | 5 |
| Safari | ✅ | 37.4 | 11 | ✅ | 7.3 | 11 |
| Terminal | ✅* | 4.7 | 13 | ✅* | 3.5 | 13 |
| Calendar | ✅ | 5.3 | 9 | ✅ | 4.4 | 9 |
| Clock | ✅ | 31.9 | 9 | ✅ | 3.7 | 9 |
| Dictionary | ✅ | 31.8 | 10 | ✅ | 3.7 | 10 |
| System Settings | ✅ | 2.2 | 6 | ✅ | 2.0 | 6 |
| Reminders | ✅ | 5.4 | 14 | ✅ | 3.7 | 10 |
| Notes | ❌ delete | 39.6 | 29 | ❌ delete† | 10.8 | 27 |
| Stickies | ❌ close | 34.6 | 27 | ❌ close | 5.9 | 27 |
| Weather | ✅ | 30.9 | 9 | ✅ | 5.9 | 9 |
| Stocks | ✅ | 34.4 | 10 | ✅ | 5.3 | 10 |
| Maps | ✅ | 7.4 | 10 | ✅ | 5.6 | 10 |
| Mail | ✅ | 12.8 | 12 | ✅ | 21.0 | 8 |
| Contacts | ✅ | 33.5 | 13 | ✅ | 6.7 | 8 |
| Preview | ✅ | 30.5 | 7 | ✅ | 4.6 | 9 |
| Font Book | ✅ | 5.8 | 10 | ✅ | 5.1 | 9 |
| Image Capture | ✅ | 30.6 | 8 | ❌‡ | 2.3 | 10 |
| **Total** | **18/20** | **417.7** | **243** | **17/20** | **110.6** | **226** |

\* Terminal = protocol-level pass on both (AX cannot read terminal output; snapshot windows≥1 only).
† COREUSE Notes: create+verify OK, its own marker deleted (marker_gone=True on retry); fail is `title_gone=False`
because ASIDE's failed delete left a pre-existing "verify-20-note" — contaminated, not a clean COREUSE failure.
‡ COREUSE Image Capture: driver bug (launched `com.apple.Image_Capture` fallback but kept snapshotting
`com.apple.ImageCapture` → APP_NOT_FOUND). Not a clean COREUSE failure; measured run left unaltered per brief.
Shared clean failures on BOTH servers: Notes delete-to-trash, Stickies window close (create/verify/empty OK on both).

Medians (re-derived from per-call data; all-20 / original-10):
- get_app_state: ASIDE 145ms / 117ms — COREUSE 139ms all-calls (158ms ok-only) / 155ms. Parity, COREUSE not faster.
- click: ASIDE 730ms / 555ms — COREUSE 102ms / 104ms. COREUSE ~5–7× faster.
- launch_app: ASIDE 25,711ms / 1,220ms — COREUSE 1,500ms / 1,413ms. ASIDE all-20 median is corrupted by
  eleven ~25–31s launches on later apps (driver first-window polling, not seen on the original 10);
  on the original 10 launches are at parity.

## Claim-by-claim verdicts (prior claims, original 10 apps)

a) "coreuse 10/10 vs aside 9/10" — **REFUTED.** Measured: COREUSE 10/10, ASIDE 10/10. ASIDE passed
   Calculator (display==15), TextEdit (marker read back), Finder, Safari (example.com), Terminal,
   Calendar, Clock, Dictionary (apple), System Settings, Reminders. The 9/10 did not reproduce.
b) "coreuse ~21–23s vs aside ~143s (~6.5×) total wall" — **PARTLY.** Direction confirmed, magnitude not:
   measured 37.4s vs 157.4s = **4.2×**. COREUSE is 37s, not 21–23s; ASIDE 157s is near the claimed 143s.
   (Caveat: ASIDE's TextEdit/Clock/Dictionary/Safari each took ~30–37s under its driver's polling;
   wall includes driver waits, so treat the ratio as driver+server, not pure server.)
c) "coreuse fewer calls, 67 vs 74" — **PARTLY.** Direction confirmed, absolutes not: measured original-10
   99 vs 108 calls (all-20: 226 vs 243), ratio ~0.92× either way. These drivers make ≥5 calls/app by design,
   so 67/74 does not reproduce as an absolute.
d) "coreuse median get_app_state ~47–56ms vs aside ~59–79ms" — **REFUTED.** Measured original-10:
   COREUSE 155ms vs ASIDE 117ms (COREUSE slower); all-20: 139–158ms vs 145ms (parity). No get_app_state
   advantage for COREUSE in this run; both are far above the claimed ranges.
e) "coreuse click ~104–111ms vs aside ~497ms; launch ~666–1140ms vs aside ~1495ms" — **PARTLY.**
   Click **CONFIRMED** (104ms vs 555ms original-10; 102 vs 730 all-20 — ASIDE slower than claimed).
   Launch **not reproduced**: original-10 COREUSE 1,413ms vs ASIDE 1,220ms (parity, both above claimed
   COREUSE range); the all-20 ASIDE launch median (25.7s) is a driver-polling artifact, not server cost.

## Bottom line

On the original 10: tie 10/10–10/10. COREUSE's real, reproduced advantages are click latency (~5–7×) and
total wall (~4.2×, driver-confounded). Its claimed get_app_state and launch advantages did not reproduce.
On the expanded 20: ASIDE 18/20 vs COREUSE 17/20 nominally, but COREUSE's extra fail is its own driver bug
and its Notes fail is contaminated by ASIDE's leftover; the only clean failures (Notes delete, Stickies
close) hit both servers identically. Claims (a) and (d) fail; (b), (c), (e-click) hold in direction only.

Files: aside-results.json, aside-log.txt, bench_aside.py, coreuse-results.json, coreuse-log.txt,
bench_coreuse.py — all under verify-20/. Leftover desktop artifacts from ASIDE's failed cleanups
(Notes "Verify-20-note", blank Stickies windows) may remain; System Settings left running as required.
