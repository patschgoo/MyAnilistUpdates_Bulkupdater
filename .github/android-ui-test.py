"""Checks the Android app's layout on the emulator (run by android-smoke-test.sh).

The app is started with "--es diag 1": the page then posts its measurements to
/api/diag, which prints them to the log as "DIAG {json}".
Checks: the page fits the screen without zoom, text keeps its size at a large
font setting, the system bars match the page in light and dark mode, and Back
steps back through the page before it closes the app.
"""
import json
import re
import struct
import subprocess
import sys
import time

PKG = "io.github.patschgoo.onhold_android"
ACTIVITY = PKG + "/org.beeware.android.MainActivity"
LIGHT, DARK = (0xE8, 0xEC, 0xF2), (0x12, 0x16, 0x1F)
failures = []


def adb(*args, binary=False):
    out = subprocess.run(["adb", *args], capture_output=True)
    return out.stdout if binary else out.stdout.decode(errors="replace")


def check(ok, what):
    print(("ok    " if ok else "FAIL  ") + what, flush=True)
    if not ok:
        failures.append(what)
        print(f"::error title=Android UI::{what}")


def start():
    adb("shell", "am", "force-stop", PKG)
    adb("logcat", "-c")
    adb("shell", "am", "start", "-n", ACTIVITY, "--es", "diag", "1")
    return diag(lambda d: True)


def diag(until, timeout=60):
    """The page's latest measurements, once until(measurements) is true."""
    end, last = time.time() + timeout, None
    while time.time() < end:
        lines = re.findall(r"DIAG (\{.*\})", adb("logcat", "-d"))
        if lines:
            last = json.loads(lines[-1])
            if until(last):
                time.sleep(1.5)  # let it settle, then take the newest
                return json.loads(re.findall(r"DIAG (\{.*\})", adb("logcat", "-d"))[-1])
        time.sleep(1)
    return last


def pixel(x, y):
    raw = adb("exec-out", "screencap", binary=True)
    w, h = struct.unpack("<II", raw[:8])
    head = len(raw) - w * h * 4
    off = head + (y * w + x) * 4
    return tuple(raw[off:off + 3]), w, h


def close(a, b, tol=8):
    return all(abs(p - q) <= tol for p, q in zip(a, b))


def foreground():
    out = adb("shell", "dumpsys", "activity", "activities")
    return any(PKG in l for l in out.splitlines() if "ResumedActivity" in l)


size = re.findall(r"(\d+)x(\d+)", adb("shell", "wm", "size"))[-1]
density = int(re.findall(r"(\d+)", adb("shell", "wm", "density"))[-1])
width_dp = round(int(size[0]) * 160 / density)
print(f"screen {size[0]}x{size[1]} px, density {density}, {width_dp} dp wide")

adb("shell", "settings", "put", "system", "font_scale", "1.0")
adb("shell", "cmd", "uimode", "night", "no")

# 1. fits the screen, no zoom, phone layout
d = start()
print("light:", d)
check(d is not None, "page reported its layout")
if d:
    check(d["scale"] == 1, f"page is not zoomed (scale {d['scale']})")
    check(abs(d["iw"] - width_dp) <= 1, f"page is as wide as the screen ({d['iw']} css px vs {width_dp} dp)")
    check(d["sw"] <= d["iw"], f"nothing sticks out sideways (scrollWidth {d['sw']})")
    check(d["font"] == "15px", f"text at its own size ({d['font']})")
    check(d["tabs"], "bottom tab bar shown")
    check(not d["dark"], "light page in light mode")
    px, w, h = pixel(int(size[0]) // 4, 3)
    check(close(px, LIGHT), f"status bar matches the light page ({px})")

# 2. large font setting: same layout and text size
adb("shell", "settings", "put", "system", "font_scale", "1.3")
d = start()
print("font 1.3:", d)
if d:
    check(d["scale"] == 1, f"not zoomed at font size 130% (scale {d['scale']})")
    check(d["font"] == "15px", f"text keeps its size at font size 130% ({d['font']})")
adb("shell", "settings", "put", "system", "font_scale", "1.0")

# 3. dark mode
adb("shell", "cmd", "uimode", "night", "yes")
time.sleep(2)
d = start()
print("dark:", d)
if d:
    check(d["dark"], "page is dark when the phone is in dark mode")
    px, _, _ = pixel(int(size[0]) // 4, 3)
    check(close(px, DARK), f"status bar matches the dark page ({px})")
adb("shell", "cmd", "uimode", "night", "no")
time.sleep(2)

# 4. Back steps back inside the page, then closes the app
d = start()
first = d["view"] if d else None
target, label = "review", "Review"
ui = adb("shell", "uiautomator", "dump", "/sdcard/ui.xml") and adb("shell", "cat", "/sdcard/ui.xml")
m = re.search(r'text="%s"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"' % label, ui)
if m:
    x1, y1, x2, y2 = map(int, m.groups())
    x, y = (x1 + x2) // 2, (y1 + y2) // 2
else:  # fall back to the page's own numbers (css px), below a 24 dp status bar
    x, y = (round(v * density / 160) for v in (d["tab3"][0], d["tab3"][1] + 24))
print(f"start view {first}, tapping {label} at {x},{y}")
adb("shell", "input", "tap", str(x), str(y))
d = diag(lambda d: d["view"] == target, timeout=15)
check(d and d["view"] == target, f"tab bar opens {target} (view {d and d['view']})")
adb("shell", "input", "keyevent", "KEYCODE_BACK")
d = diag(lambda d: d["view"] == first, timeout=15)
check(d and d["view"] == first and foreground(), f"Back returns to {first} and keeps the app open")
adb("shell", "input", "keyevent", "KEYCODE_BACK")
time.sleep(3)
check(not foreground(), "Back on the first screen closes the app")
log = adb("logcat", "-d")
check("FATAL EXCEPTION" not in log, "no crash")

if failures:
    print(f"{len(failures)} Android UI checks failed")
    sys.exit(1)
print("android UI OK")
