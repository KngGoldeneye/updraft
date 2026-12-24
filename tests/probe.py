import sys, time, webbrowser, ctypes
from ctypes import wintypes, byref
sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
sys.path.insert(0, '.')
from updraft import windows as w
from updraft.reader import lay_out
u = w.user32
webbrowser.open("https://example.com")
for i in range(3):
    time.sleep(6)
    print("== ", i, "foreground", u.GetForegroundWindow())
    E = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        c = w._text(h, u.GetClassNameW)
        if u.IsWindowVisible(h) or "Chrome" in c:
            r = wintypes.RECT(); u.GetWindowRect(h, byref(r)); cl = ctypes.c_int()
            ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(h), 14, byref(cl), 4)
            print(h, c, repr(w._text(h)), "vis", u.IsWindowVisible(h), "iconic", u.IsIconic(h), (r.left, r.top, r.right, r.bottom), "owner", u.GetWindow(h, 4), "cloaked", cl.value, "enabled", u.IsWindowEnabled(wintypes.HWND(h)))
        return True
    u.EnumWindows(E(each), 0)
rd = w.Reader()
for h, t in w.windows():
    if "Chrome" in w._text(h, u.GetClassNameW):
        for k in range(2):
            t0 = time.time(); e = rd.window(h); print(h, t, len(e), round(time.time() - t0, 2), "s"); time.sleep(1.5)
        print(lay_out(t, e).text)
import mss, mss.tools
