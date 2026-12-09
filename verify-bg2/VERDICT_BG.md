# VERDICT_BG — coreuse background-operation audit (coreuse only)

Verdict: **coreuse operates fully in background on 16/20 apps — PARTLY**
(task objectives met on 19/20; 3 frontmost steals during tester app windows; 1 task failure with no steal).

## Headline numbers
- Background pass (task_pass AND zero steals in app window): **16/20** — Calculator, Finder, Safari, Calendar, Clock, Dictionary, System Settings, Reminders, Weather, Stocks, Maps, Mail, Contacts, Preview, Font Book, Image Capture
- Task pass: **19/20** (only Stickies failed its objective)
- Steals during tester run (04:14:59.888Z–04:16:46.957Z): **3** — TextEdit, Terminal, Notes
- Total calls: **134**; summed tool wall: **54,151 ms**; run elapsed: **107,174 ms** (gap = tester sleeps/polling between calls)
- Watcher: 438 frontmost samples, 78 frames saved; Chrome sentinel frontmost at every tester app start (frontmost_at_start=Google Chrome ×20, no "sentinel not front at app start" notes)
- Server: `~/.local/bin/coreuse` (background-operation PR build), 20 tools incl. `close_window`; check_permissions accessibility=true, screen_recording=true; `activate_app` never called (guard-asserted); no timeouts/restarts

## Per-app correlation

| App | task_pass | background_pass | Steal evidence | Detail (tester) |
|---|---|---|---|---|
| Calculator | yes | yes | none in window | clicked ["7='7'", "Add='Add'", "8='8'", "Equals='Equals'"]; display15=True (None); quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| TextEdit | yes | no | TextEdit steal 2026-12-09T04:15:07.386160Z ([frame](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/frames/frame-20261209T041507386160Z.png)) | marker=bg2-cvpx typed_ok=True verified=True quit_ok=False [press_key cmd+q ok; close_window err:{"details":{"title":"Untitled 5","window_index":0},"error":"ACTION_UNSUPPORTED","message":"Window 0 of TextEdit did not ; os |
| Finder | yes | yes | none in window | windows1=4 hover_target=Group hover_ok=True snapshot2_ok=True |
| Safari | yes | yes | none in window | set_value addr id=e23 ok=True; Example_found=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Terminal | yes | no | Terminal steal 2026-12-09T04:15:20.508317Z ([frame](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/frames/frame-20261209T041520508317Z.png)) | marker=bg2-a6pe cmd+n_ok=True type 'echo bg2-a6pe' ok=True return_ok=True snapshot_ok=True marker_seen=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Calendar | yes | yes | none in window | Today clicked=True label=Today err=; post_snapshot_ok=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Clock | yes | yes | none in window | World Clock clicked=True label=World Clock err=; post_snapshot_ok=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Dictionary | yes | yes | none in window | set_value search id=e26 ok=True; apple_outside_field=True post_snapshot_ok=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| System Settings | yes | yes | none in window | read-only snapshot ok=True windows=1 quit_ok=True [press_key cmd+q err:{"details":{"bundle_id":"com.apple.systempreferences"},"error":"SAFETY_DENIED_APP","message":"Refusing to drive 'com.app; quit via coreuse] |
| Reminders | yes | yes | none in window | Today clicked=True label=Today  err=; post_snapshot_ok=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Notes | yes | no | Notes steal 2026-12-09T04:15:51.925818Z ([frame](/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/frames/frame-20261209T041551925818Z.png)) | title=bg2-note-4edi marker=bg2-674y type_title_ok=True type_marker_ok=True created=True marker_seen=True; delete[row click ok=True id=e28; cmd+delete ok=True] del_ok=True title_after=True marker_after=False; quit_ok=True |
| Stickies | no | no | none in window | marker=bg2-eadw cmd+n ok=True; type ok=True; verified=True windows_before=13 windows_typed=14 marker_window_idx=0; close_window[0] ok=False err:{"message":"Window 0 of Stickies did not close: AXClose\/close-button presse |
| Weather | yes | yes | none in window | city/control clicked=True label=Pemulwuy, My Location, Home, 33°, Severe weather, Fire Weather, Low: 14°, High: ; post_snapshot_ok=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Stocks | yes | yes | none in window | watchlist/item clicked=False label=None; post_snapshot_ok=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Maps | yes | yes | none in window | set_value search id=e50 ok=True; pre_sydney_outside_field=True sydney_outside_field_after=True sydney_anywhere_after=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Mail | yes | yes | none in window | read-only snapshot ok=True windows=2 quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Contacts | yes | yes | none in window | contact row clicked=False label=None; post_snapshot_ok=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Preview | yes | yes | none in window | snapshot ok=True windows=1 quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Font Book | yes | yes | none in window | family clicked=False label=None; post_snapshot_ok=True quit_ok=True [press_key cmd+q ok; quit via coreuse] |
| Image Capture | yes | yes | none in window | snapshot ok=True windows=1 dismiss[no dialog] quit_ok=True [press_key cmd+q ok; quit via coreuse] |

## Stealing calls/apps (during tester windows)

1. **TextEdit — steal 2026-12-09T04:15:07.386Z** (window 04:15:03.396–04:15:09.077Z). The preceding coreuse call is `close_window` (recorded 04:15:07.421Z, wall 1,089 ms, ok=false, `ACTION_UNSUPPORTED` — interval ≈04:15:06.33–07.42Z contains the steal). `close_window`'s own error describes a "key-window session"; correlation implicates the close_window quit-fallback (after `press_key` cmd+q at 04:15:05.704Z) in fronting TextEdit. Marker typing itself (type_text 04:15:05.138Z) produced no steal.
2. **Terminal — steal 2026-12-09T04:15:20.508Z** (window 04:15:16.961–04:15:22.576Z). Follows `launch_app` completion (04:15:19.410Z, 2,448 ms) and `press_key` cmd+n (recorded 04:15:20.332Z, 17 ms) by ~176 ms, in the gap before the next `get_app_state` (04:15:21.072Z). Correlates with the app-targeted `press_key` cmd+n (new-window key delivery).
3. **Notes — steal 2026-12-09T04:15:51.925Z** (window 04:15:48.135–04:15:56.228Z). Follows `launch_app` (04:15:50.867Z, 2,731 ms) and `press_key` cmd+n (04:15:51.693Z, 21 ms) by ~232 ms, in the gap before `get_app_state` (04:15:52.527Z). Same pattern as Terminal: app-targeted `press_key` cmd+n.

No other app window (17 apps) shows a steal. In particular `launch_app`, `get_app_state`, `click`, `set_value`, `type_text` (element-targeted), and quit `press_key` cmd+q on the remaining apps did **not** front their targets. `get_app_state`/`click`/`set_value` were background-clean across all 20.

## Excluded pre-tester steals (not counted)
5 steals precede the tester start (04:14:59.888Z) and fall in no tester app window: Finder 2026-12-09T04:12:09.741204Z, Finder 2026-12-09T04:12:19.789000Z, Stickies 2026-12-09T04:12:21.977017Z, Finder 2026-12-09T04:12:24.088180Z, TextEdit 2026-12-09T04:14:22.519082Z. Per watcher/tester reports these belong to (a) a concurrent `bench_coreuse_bg.py` driving the same apps until ~04:13:40Z (tester waited for it), (b) watcher setup/restore artifacts (osascript-only Chrome activation flipping back to Finder), and (c) a 04:14:22Z TextEdit activation test during bench-leftover settling, before the tester started. They are evidence about the bench window, not about coreuse under this tester, so they do not reduce the 16/20 count — but see Caveats.

## Speed summary (coreuse, this run)
| Tool | median | calls |
|---|---|---|
| get_app_state | 37 ms | 48 |
| click | 29 ms | 9 |
| launch_app | 2570 ms | 19 |
| press_key | 14 ms | 25 |
| type_text | 83 ms | 5 |
| set_value | 14 ms | 3 |
| list_apps | 1 ms | 20 |
| hover | 14 ms | 1 |
| close_window | 1073 ms | 3 |
| check_permissions | 22 ms | 1 |

Totals: 134 calls, summed tool wall 54,151 ms, run elapsed 107,174 ms over 20 apps (~5.4 s/app elapsed, ~2.7 s/app summed tool wall). launch_app dominates (median 2,570 ms ×19); interactive tools are fast (get_app_state median 37 ms, click 29 ms).

## Caveats / discrepancies (material)
- **Watcher continuity**: the first watcher process died/staled (log gap from 04:12:26Z despite watcher-ready.json at 04:11:59Z). The tester relaunched the unmodified `watcher.py` (append-mode log) before its run; the relaunch watcher ran 04:14:5x–04:16:47Z and exited on tester.done. The 3 counted steals are from that relaunched, continuously-running watcher. Pre-relaunch steals are excluded above.
- **TextEdit quit**: tester marked task_pass=true on the marker objective, but quit failed — cmd+q did not dismiss the Don't Save dialog, `close_window` → ACTION_UNSUPPORTED, osascript cleanup also failed; TextEdit still running post-run with untitled docs. This does not change its background_pass (already false due to the steal), but strict quit-inclusive scoring would make it 18/20 task_pass.
- **System Settings cleanup**: read-only snapshot passed and no steal, but cmd+q → SAFETY_DENIED_APP and the app was still running afterwards (tester's list_apps check wrongly reported not-running; ps showed it running). Background count unaffected (snapshot-only objective).
- **Stickies (sole task failure, no steal)**: marker typed+verified (windows 13→14), but `close_window[0]` failed ("AXClose/close-button presses were ignored even in a key-window session") and `close_window[13]` → ACTION_UNSUPPORTED; window count did not drop (13→15 incl. a bench probe sticky). Matches the earlier bench finding.
- **Snapshot-only passes**: Stocks, Contacts, Font Book passed at snapshot/protocol level (no watchlist/contact/family item matched the tester's candidate filter to click). Their background_pass means: snapshot+quit completed with Chrome frontmost throughout.
- **Notes deletion**: body marker gone after delete; title still present (presumably Recently Deleted) — counted pass by tester.

## Evidence files
- Results: `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/coreuse-bg-results.json`
- Tester progress (start+done+frontmost_at_start per app): `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/tester-progress.jsonl`
- Per-call timings: `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/tester-calls.jsonl` (134 calls)
- Watcher log/summary/frames: `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/watcher-log.jsonl`, `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/watcher-summary.json`, `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/frames/` (78 frames)
- Scripts: `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/tester.py`, `/Users/srihari/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2/watcher.py`

## Explicit verdict
**"coreuse operates fully in background on 16/20 apps" — PARTLY CONFIRMED.** The universal claim (20/20) is refuted: TextEdit, Terminal, and Notes each stole frontmost exactly once during their tester windows (correlates above), and Stickies failed its close_window objective (without stealing). For the other 16 apps — including element clicks, typing, search/set_value, navigation (Safari/Maps), and most quit-via-cmd+q paths — coreuse completed the full long task with zero frontmost steals, Chrome sentinel undisturbed.
