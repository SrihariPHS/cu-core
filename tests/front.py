"""Who has the front of the Mac, and who gets what the user types: looked at all the while by a thread of its own."""
import ctypes, json, os, random, subprocess, threading, time

class Front:
    """From the window server itself, every 10 ms. `away`: for how many of the looks the front was not the user's app.
    `keys`: for how many of them the user's typing would have gone to another app than the one in front."""
    sky = ctypes.CDLL("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight"); services = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    def ask(self, what):
        psn, pid = (ctypes.c_uint32 * 2)(), ctypes.c_int32(); getattr(self.sky, what)(psn, ctypes.byref(ctypes.c_uint64())); self.services.GetProcessPID(psn, ctypes.byref(pid)); return pid.value
    def now(self): return self.ask("_SLPSGetFrontProcess")
    def name(self, pid): return subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True).stdout.strip().split("/")[-1]
    def __enter__(self):
        self.user, self.away, self.keys, self.who, self.on = self.now(), 0, 0, set(), True
        def look():
            while self.on:
                now, keys = self.now(), self.ask("SLPSGetKeyFocusProcess"); time.sleep(0.01)
                if now != self.user: self.away += 1; self.who.add(self.name(now))
                elif keys != now and keys: self.keys += 1; self.who.add("keys: " + self.name(keys))
        self.t = threading.Thread(target=look, daemon=True); self.t.start(); return self
    def __exit__(self, *_): self.on = False; self.t.join()

class Typist:
    """A user who types all the while, with real key presses, into a window of their own in front (CuFuzz as "user")."""
    KEYS = dict(zip("asdfhgzxcvbqweryt", [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17]))
    def __init__(self, app, log, pause=0.045):
        g = self.g = Front.services; g.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p; g.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]; g.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]; g.CFRelease.argtypes = [ctypes.c_void_p]; g.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        self.front, self.stopped = Front(), False
        self.log, self.sent, self.busy, self.on, self.pause, self.total = log, "", threading.Lock(), True, pause, 0
        self.p = subprocess.Popen([app], env={**os.environ, "CU_FUZZ_LOOK": "user", "CU_USER_LOG": log}); time.sleep(1.5); threading.Thread(target=self.run, daemon=True).start()
    def run(self):
        r = random.Random(1)
        while self.on:
            with self.busy:
                # These are real key presses, and go to whatever is in front. If that is not this window, somebody is using the Mac.
                if self.front.now() != self.p.pid: self.on = False; self.stopped = True; break
                k = r.choice(list(self.KEYS))
                for d in (True, False): e = self.g.CGEventCreateKeyboardEvent(None, self.KEYS[k], d); self.g.CGEventSetFlags(e, 0); self.g.CGEventPost(0, e); self.g.CFRelease(e); time.sleep(0.008)
                self.sent += k; self.total += 1
            time.sleep(self.pause)
    def got(self):
        try: return json.load(open(self.log))["text"]
        except (OSError, ValueError): return ""
    def wrong(self):
        """What is not in the user's window as it was typed. Starts anew from what is there."""
        with self.busy:
            end = time.time() + 1.5
            while self.got() != self.sent and time.time() < end: time.sleep(0.02)
            got, sent = self.got(), self.sent; self.sent = got
            if got == sent: return ""
            i = next((i for i, (x, y) in enumerate(zip(got, sent)) if x != y), min(len(got), len(sent))); return f"the user typed {len(sent)} letters, {len(got)} arrived; from letter {i}: typed {sent[i:i + 12]!r}, there is {got[i:i + 12]!r}"
    def stop(self): self.on = False; self.p.kill()
