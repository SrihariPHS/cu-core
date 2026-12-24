"""Who has the front of the Mac, and who gets what the user types: looked at all the while by a thread of its own."""
import ctypes, subprocess, threading, time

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
