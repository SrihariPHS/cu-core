#!/usr/bin/env python3
import os
import subprocess, time, json, pathlib, datetime, sys

BASE = pathlib.Path(os.path.expanduser("~/.t3/scratch/2026-12-08-i-have-a-task-usig-863dc975/verify-bg2"))
FRAMES = BASE / "frames"
FRAMES.mkdir(parents=True, exist_ok=True)
LOG = BASE / "watcher-log.jsonl"
DONE = BASE / "tester.done"
SUMMARY = BASE / "watcher-summary.json"

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")

def frontmost():
    try:
        r = subprocess.run(["osascript", "-e", 'tell application "System Events" to get name of first application process whose frontmost is true'], capture_output=True, text=True, timeout=5)
        v = r.stdout.strip()
        return v if v else f"error:{r.stderr.strip()[:200]}"
    except Exception as e:
        return f"error:{e}"

def capture_frame(ts_iso):
    # file-safe ts
    safe = ts_iso.replace(":", "").replace("-", "").replace(".", "")
    # e.g. 20261209T041200123456Z
    fname = f"frame-{safe}.png"
    path = FRAMES / fname
    try:
        subprocess.run(["screencapture", "-x", str(path)], timeout=10, capture_output=True)
    except Exception as e:
        print(f"capture fail {e}", flush=True)
        return None
    if path.exists() and path.stat().st_size > 0:
        return str(path)
    return None

def activate_chrome():
    try:
        subprocess.run(["osascript", "-e", 'tell application "Google Chrome" to activate'], timeout=5, capture_output=True)
    except Exception as e:
        print(f"activate fail {e}", flush=True)
    # osascript activate from a background process only sticks ~1-2s (Finder reclaims front);
    # LaunchServices `open -a` sticks persistently (verified 2026-12-09). Use as sticky restore.
    try:
        subprocess.run(["open", "-a", "Google Chrome"], timeout=5, capture_output=True)
    except Exception as e:
        print(f"open activate fail {e}", flush=True)

def write_log(obj, fh):
    fh.write(json.dumps(obj) + "\n")
    fh.flush()

def main():
    start = time.time()
    max_duration = 30 * 60  # 30 min
    # Seed from any prior run's log/frames so summary covers whole session after a restart
    samples = 0
    frames_saved = len(list(FRAMES.glob("*.png")))
    steals = []
    if LOG.exists():
        try:
            for line in LOG.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("event") == "probe":
                    samples += 1
                elif obj.get("event") == "steal":
                    steals.append({"app": obj.get("stolen_by"), "at": obj.get("ts"), "frame": obj.get("frame_path")})
        except Exception as e:
            print(f"seed parse fail {e}", flush=True)
    last_probe_log = 0.0
    last_frame = 0.0
    last_front = None
    last_restore_by_app = {}
    last_steal_frame_at = 0.0
    last_frame_path = None
    last_steal_app = None

    # Ensure Chrome front at start
    activate_chrome()
    time.sleep(0.3)

    with open(LOG, "a", encoding="utf-8") as fh:
        write_log({"ts": now_iso(), "frontmost": frontmost(), "event": "watcher_started"}, fh)

        while True:
            if DONE.exists():
                write_log({"ts": now_iso(), "event": "tester_done_seen"}, fh)
                break
            if time.time() - start > max_duration:
                write_log({"ts": now_iso(), "event": "watcher_timeout_30m"}, fh)
                break

            loop_start = time.time()
            fm = frontmost()
            samples += 1
            ts = now_iso()

            is_steal = (fm != "Google Chrome")

            # Periodic frame every ~2s
            frame_path_this_iter = None
            if time.time() - last_frame >= 2.0:
                frame_path_this_iter = capture_frame(ts)
                if frame_path_this_iter:
                    frames_saved += 1
                    last_frame_path = frame_path_this_iter
                last_frame = time.time()

            # Log probe at ~1/sec or on change
            if time.time() - last_probe_log >= 1.0 or fm != last_front:
                write_log({"ts": ts, "frontmost": fm, "event": "probe"}, fh)
                last_probe_log = time.time()

            if is_steal:
                # Ensure a frame for this steal (capture if last steal frame >1s ago or different app)
                if frame_path_this_iter:
                    steal_frame = frame_path_this_iter
                elif time.time() - last_steal_frame_at >= 1.0 or fm != last_steal_app:
                    steal_frame = capture_frame(ts)
                    if steal_frame:
                        frames_saved += 1
                        last_frame_path = steal_frame
                    last_steal_frame_at = time.time()
                else:
                    steal_frame = last_frame_path

                # Only record steal event once per continuous steal episode per app?
                # Spec: MUST log every steal event. Log when app changes or after restore, but to avoid spam
                # we log if fm != last_front or if it's first steal in episode. However if restore fails and fm persists,
                # repeated probes will also trigger restore throttled.
                # To satisfy "every steal", log on change of frontmost to a new non-Chrome app,
                # and also log on each restore attempt cycle separated by >2s? Simpler: log on fm != last_front
                # plus if last_front was same but >5s since last steal log for this app, log again.
                should_log_steal = False
                if fm != last_front:
                    should_log_steal = True
                # also check steals list last entry
                else:
                    # if same app continuing and we haven't logged in >5 sec, log again as ongoing steal
                    if steals and steals[-1].get("app") == fm:
                        try:
                            # parse last steal at roughly; use time tracking via last_steal_frame?
                            pass
                        except Exception:
                            pass
                if should_log_steal:
                    entry = {"ts": ts, "stolen_by": fm, "frame_path": steal_frame, "event": "steal", "frontmost": fm}
                    write_log(entry, fh)
                    steals.append({"app": fm, "at": ts, "frame": steal_frame})
                    last_steal_app = fm

                # Re-front, throttled ~1/sec per app
                nowt = time.time()
                last_r = last_restore_by_app.get(fm, 0.0)
                if nowt - last_r >= 1.0:
                    activate_chrome()
                    last_restore_by_app[fm] = nowt
                    write_log({"ts": now_iso(), "event": "sentinel_restored", "restored_from": fm}, fh)
                    # small pause to let activation settle
                    time.sleep(0.2)

            last_front = fm

            # Aim ~250ms probe interval (account for subprocess time)
            elapsed = time.time() - loop_start
            sleep_for = max(0.05, 0.25 - elapsed)
            time.sleep(sleep_for)

    summary = {"steals": steals, "samples": samples, "frames_saved": frames_saved}
    SUMMARY.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary), flush=True)
    return 0

if __name__ == "__main__":
    sys.exit(main())
