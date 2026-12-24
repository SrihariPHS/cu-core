"""Who has the front of the Mac, looked at all the while by a thread of its own."""
import ctypes, subprocess, threading, time

class Front:
    """Who is in front, from the window server itself. `away`: for how many of the looks it was not the user's app."""
    sky = ctypes.CDLL("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight"); services = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    def now(self):
        psn, pid = (ctypes.c_uint32 * 2)(), ctypes.c_int32(); self.sky._SLPSGetFrontProcess(psn); self.services.GetProcessPID(psn, ctypes.byref(pid)); return pid.value
    def __enter__(self):
        self.user, self.away, self.who, self.on = self.now(), 0, set(), True
        def look():
            while self.on:
                now = self.now(); time.sleep(0.02)
                if now != self.user: self.away += 1; self.who.add(subprocess.run(["ps", "-o", "comm=", "-p", str(now)], capture_output=True, text=True).stdout.strip().split("/")[-1])
        self.t = threading.Thread(target=look); self.t.start(); return self
    def __exit__(self, *_): self.on = False; self.t.join()
