"""What Windows says is on the screen, through UI Automation, the interface screen readers use.

Called directly through ctypes, so there is nothing extra to install. The numbers are the
method and property numbers from Microsoft's uiautomationclient.h.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import re
import subprocess
import threading
import time
import webbrowser
from ctypes import POINTER, byref, c_int, c_void_p, wintypes
from pathlib import Path

from .names import WEB, _plain_name, choose_program, folder, matching, web_address
from .reader import Element, Page, lay_out

log = logging.getLogger("updraft")
NAME, KIND, RECT, FOCUS, ENABLED = 30005, 30003, 30001, 30008, 30010
PASSWORD, OFFSCREEN, VALUE, READ_ONLY, RANGE, SELECTED, TOGGLED = 30019, 30022, 30045, 30046, 30047, 30079, 30086
WANTED = (NAME, KIND, RECT, FOCUS, ENABLED, PASSWORD, OFFSCREEN, VALUE, READ_ONLY, RANGE, SELECTED, TOGGLED)
KINDS = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50006: "image",
         50007: "listitem", 50011: "menuitem", 50013: "radio", 50015: "slider", 50016: "spinner", 50019: "tab",
         50020: "text", 50024: "treeitem", 50029: "listitem", 50030: "document", 50031: "splitbutton", 50035: "button"}
SCROLL_PART = re.compile(r"^(line|page|column) (up|down|left|right)$", re.I)
LIMIT = 1500         # elements looked at in one window

user32 = ctypes.WinDLL("user32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32")
oleaut32 = ctypes.WinDLL("oleaut32")
dwmapi = ctypes.WinDLL("dwmapi")
user32.GetForegroundWindow.restype = user32.GetWindow.restype = wintypes.HWND
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
for _f in ("IsWindowVisible", "IsWindowEnabled", "IsIconic", "SetForegroundWindow"):
    getattr(user32, _f).argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, c_int]
user32.GetWindowTextW.argtypes = user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, POINTER(wintypes.DWORD)]
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
user32.GetWindowRect.argtypes = [wintypes.HWND, POINTER(wintypes.RECT)]


class Variant(ctypes.Structure):
    class _Value(ctypes.Union):
        _fields_ = [("i", ctypes.c_int32), ("b", ctypes.c_int16), ("d", ctypes.c_double), ("s", c_void_p), ("pad", c_void_p * 2)]
    _fields_ = [("vt", ctypes.c_uint16), ("r", ctypes.c_uint16 * 3), ("v", _Value)]


class Com:
    """A COM object that is released when Python lets go of it."""

    def __init__(self, pointer):
        self.p = pointer

    def __del__(self):
        if self.p:
            self.call(2)

    def call(self, index, *args):
        table = ctypes.cast(self.p, POINTER(POINTER(c_void_p)))[0]
        kinds = [type(a) if isinstance(a, ctypes._SimpleCData) else c_void_p for a in args]
        return ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *kinds)(table[index])(self.p, *args)

    def get(self, index, *args) -> Com:
        out = c_void_p()
        code = self.call(index, *args, byref(out))
        if code < 0:
            raise OSError(f"UI Automation call {index} failed: {code & 0xFFFFFFFF:#x}")
        return Com(out.value)


def _guid(text: str):
    raw = (ctypes.c_byte * 16)()
    ole32.CLSIDFromString(ctypes.c_wchar_p(text), raw)
    return raw


class Reader:
    """Make and use this on one thread."""

    def __init__(self):
        ole32.CoInitializeEx(None, 0)
        out = c_void_p()
        code = ole32.CoCreateInstance(_guid("{ff48dba4-60ef-4201-aa87-54103eef594e}"), None, 1,
                                      _guid("{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"), byref(out))
        if code < 0:
            raise OSError(f"UI Automation is not available: {code & 0xFFFFFFFF:#x}")
        self.uia = Com(out.value)
        self.cache = self.uia.get(20)
        for number in WANTED:
            self.cache.call(3, c_int(number))
        self.everything = self.uia.get(18)       # the "control view": what a person would call controls

    def _prop(self, element: Com, number: int):
        v = Variant()
        if element.call(12, c_int(number), byref(v)) < 0:
            return None
        try:
            if v.vt == 8:
                return ctypes.wstring_at(v.v.s) if v.v.s else ""
            return {3: v.v.i, 11: v.v.b != 0, 5: v.v.d}.get(v.vt)
        finally:
            oleaut32.VariantClear(byref(v))

    def window(self, hwnd) -> list[Element]:
        root = self.uia.get(6, wintypes.HWND(hwnd))
        found = root.get(8, c_int(4), c_void_p(self.everything.p), c_void_p(self.cache.p))
        if not found.p:
            return []
        count = c_int()
        found.call(3, byref(count))
        frame = wintypes.RECT()
        user32.GetWindowRect(hwnd, byref(frame))
        out = []
        for i in range(min(count.value, LIMIT)):
            try:
                e = self._element(found.get(4, c_int(i)), frame)
            except OSError:
                continue            # it went away while we were reading
            if e:
                out.append(e)
        return out

    def _element(self, raw: Com, frame) -> Element | None:
        role = KINDS.get(self._prop(raw, KIND))
        if not role or self._prop(raw, OFFSCREEN):
            return None
        r = wintypes.RECT()
        if raw.call(75, byref(r)) < 0:
            return None
        box = (max(r.left, frame.left), max(r.top, frame.top), min(r.right, frame.right), min(r.bottom, frame.bottom))
        if box[2] - box[0] < 3 or box[3] - box[1] < 3:
            return None
        name = (self._prop(raw, NAME) or "").strip()
        if SCROLL_PART.match(name) or (role == "menuitem" and name == "System"):
            return None         # the pieces of a scroll bar, and the icon in the title bar
        if self._prop(raw, PASSWORD):
            return Element("text", f"{name or 'Password'} (a password box: the user must fill this in)", box)
        value = self._prop(raw, VALUE) or ""
        if role in ("document", "edit") and self._prop(raw, READ_ONLY):
            role, name = "text", name if role == "edit" and name else ""       # a web page, or text that only looks like a box
        if role in ("image", "text") and not name:
            return None
        if role == "slider":
            number = self._prop(raw, RANGE)
            value = value or (f"{number:g}" if number is not None else "")
        elif role not in ("edit", "document", "combobox", "spinner"):
            value = ""
        toggled = self._prop(raw, TOGGLED)
        if self._prop(raw, ENABLED) is False:
            return Element("text", f"{name} (not available)", box) if name else None
        state = ("on" if toggled == 1 else "off") if toggled in (0, 1) and role in ("checkbox", "button") else \
            "selected" if self._prop(raw, SELECTED) else ""
        if role in ("edit", "document", "combobox") and self._prop(raw, FOCUS):
            state = "focused"
        return Element(role, name, box, value, state)


# --- windows

def _text(hwnd, get=user32.GetWindowTextW) -> str:
    buf = ctypes.create_unicode_buffer(300)
    get(hwnd, buf, 300)
    return buf.value


def _owner(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, byref(pid))
    return pid.value


def windows() -> list[tuple[int, str]]:
    """Visible windows from the front to the back, leaving out our own."""
    out, h = [], user32.GetWindow(user32.GetDesktopWindow(), 5)
    while h:
        if user32.IsWindowVisible(h) and _owner(h) != os.getpid():
            r = wintypes.RECT()
            user32.GetWindowRect(h, byref(r))
            if r.right - r.left > 1 and r.bottom - r.top > 1:
                out.append((h, _text(h)))
        h = user32.GetWindow(h, 2)
    return out


SHELL = ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd")


def _program(hwnd) -> str:
    """The program's file name, for windows that have no title."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    process = kernel32.OpenProcess(0x1000, False, _owner(hwnd))
    if not process:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(500), wintypes.DWORD(500)
        kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, buf, byref(size))
        return Path(buf.value).stem
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(process))


def _usable(hwnd) -> bool:
    if user32.IsIconic(hwnd) or _text(hwnd, user32.GetClassNameW) in SHELL:
        return False
    hidden = c_int()
    dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, byref(hidden), 4)      # on another virtual desktop, say
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, byref(r))
    return not hidden.value and r.right - r.left > 40 and r.bottom - r.top > 20


def _behind(hwnd) -> int:
    """For a bubble or tip that floats over a window without blocking it: that window."""
    owner = user32.GetWindow(hwnd, 4)
    return owner if owner and user32.IsWindowVisible(owner) and user32.IsWindowEnabled(owner) and _usable(owner) else 0


def front() -> tuple[int, str, list[int], list[str]]:
    """The window in use, its title, any menus open on top of it, and the titles of the others."""
    found = [(h, t) for h, t in windows() if _usable(h)]
    active = user32.GetForegroundWindow()
    main = active if any(h == active for h, _ in found) else next((h for h, t in found if t and not _behind(h)), 0)
    menus = []
    if main and _text(main, user32.GetClassNameW) != "#32768" and (under := _behind(main)):
        main = under
    for h, t in found:
        if h == main:
            break
        if not t and _owner(h) == _owner(main):
            menus.append(h)
    title = (_text(main) or _program(main)) if main else ""
    return main, title, menus, list(dict.fromkeys(t for h, t in found if t and h != main and not _behind(h)))[:8]


def bring_forward(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    # Windows only lets a program change the front window just after input. An empty nudge of the mouse
    # counts, and unlike a key it means nothing to any program.
    user32.mouse_event(1, 0, 0, 0, 0)
    user32.SetForegroundWindow(hwnd)
    for _ in range(10):
        if user32.GetForegroundWindow() == hwnd:
            break
        time.sleep(0.02)
    else:
        # Holding Alt always works, but on its own it opens the menu bar, which then swallows whatever is
        # typed next. Another key meanwhile prevents that; this one is not on any keyboard.
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0xE8, 0, 0, 0)
        user32.keybd_event(0xE8, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0xE8, 0, 0, 0)
        user32.keybd_event(0xE8, 0, 2, 0)
        user32.keybd_event(0x12, 0, 2, 0)
    # Let it finish what it is doing, so that nothing typed is lost.
    user32.SendMessageTimeoutW(wintypes.HWND(hwnd), 0, None, None, 2, 1500, None)


def switch_to(name: str) -> bool:
    found = matching(name, windows())
    if found:
        bring_forward(found)
    return bool(found)


LIST_PROGRAMS = """[Console]::OutputEncoding = [Text.Encoding]::UTF8
foreach ($i in (New-Object -ComObject Shell.Application).NameSpace('shell:AppsFolder').Items()) {
  [Console]::WriteLine($i.Name + [char]9 + $i.Path) }"""


def programs() -> dict[str, str]:
    """Everything in the Start menu: its name, and how Windows refers to it."""
    env = {k: v for k, v in os.environ.items() if k.lower() != "psmodulepath"}
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    done = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", LIST_PROGRAMS], capture_output=True,
                          encoding="utf-8", errors="replace", timeout=40, env=env, stdin=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    found = dict(line.split("\t", 1) for line in done.stdout.splitlines() if "\t" in line)
    if not found:
        log.warning("could not list programs: %s", done.stderr[-500:])
    return found


def physical_cores() -> int:
    try:
        out = subprocess.run(["wmic", "cpu", "get", "NumberOfCores", "/value"], capture_output=True, text=True,
                             timeout=4, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        if n := sum(int(x) for x in re.findall(r"=(\d+)", out)):
            return n
    except (OSError, subprocess.SubprocessError):
        pass
    return max(1, (os.cpu_count() or 2) // 2)


class Desktop:
    """All the monitors together. Reading windows as text needs no pictures of them, so none are taken."""

    mask = None
    changed_at = 0.0

    def __init__(self):
        self.measure()

    def measure(self):
        left, top, width, height = (user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))
        self.monitor = {"left": left, "top": top, "width": width, "height": height}

    def start(self):
        return self

    def stop(self):
        pass

    def look(self):
        return None

    def moved_under(self, seen, fx, fy) -> bool:
        return False

    def contains_mask(self, fx, fy) -> bool:
        return False


class Eyes:
    """What the text session sees and opens programs with."""

    def __init__(self):
        self.reader, self.hwnd, self.menus, self._programs = None, 0, [], None
        self._listing = threading.Thread(target=self._list, daemon=True)
        self._listing.start()

    def _list(self):
        try:
            self._programs = programs()
        except (OSError, ValueError, subprocess.SubprocessError):
            self._programs = {}

    def read(self) -> Page:
        if not self.reader:
            self.reader = Reader()
        self.hwnd, title, self.menus, others = front()
        if not self.hwnd:
            return Page("", text="Window: Desktop (no program is open)")
        if user32.GetForegroundWindow() not in (self.hwnd, *self.menus):
            bring_forward(self.hwnd)        # Start, the taskbar or our own bar had the keyboard
            time.sleep(0.25)
        before = -1
        for attempt in range(6):
            choices = []
            try:
                # An open menu covers what is behind it, so only the menu can be used.
                choices = [e for m in self.menus for e in self.reader.window(m)]
                if len(choices) < 2:
                    choices = self.reader.window(self.hwnd)
            except OSError:             # it closed while being read
                if attempt == 5:
                    raise
                self.hwnd, title, self.menus, others = front()
                continue
            # Browsers start describing a page only once somebody asks, so look again at a nearly empty
            # window. A small dialog says the same twice, and that is that.
            if len(choices) > 4 or (len(choices) == before and (choices or attempt > 2)):
                break
            before = len(choices)
            time.sleep(0.15 if choices else 0.4)
        return lay_out(title, choices, others)

    def on_top(self, x: float, y: float) -> int:
        return user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(int(x), int(y))), 2) or 0

    def reachable(self, x: float, y: float) -> bool:
        """Whether a click here would land in the window that was read, not in something on top of it."""
        top = self.on_top(x, y)
        return top in (self.hwnd, *self.menus) or _owner(top) == _owner(self.hwnd)

    def ours(self, x: float, y: float) -> bool:
        """Whether it is Updraft's own bar that is in the way."""
        return _owner(self.on_top(x, y)) == os.getpid()

    def is_open(self, name: str, title: str | None = None) -> bool:
        return bool(matching(name, windows() if title is None else [(1, title)]))

    async def knows(self, name: str) -> bool:
        """Whether `open` would find this: a window, a website or an installed program."""
        if web_address(name) or folder(name) or matching(name, windows()):
            return True
        await asyncio.to_thread(self._listing.join, 20)
        return bool(choose_program(name, self._programs or {}))

    def knows_now(self, name: str) -> bool:
        """The same, exactly by name and without waiting for the list of programs."""
        want = _plain_name(name)
        return bool(web_address(want) or folder(want)) or want in (n.lower() for n in self._programs or {})

    async def open(self, name: str) -> str:
        if not name:
            return "nothing to open"
        before = dict(windows())
        exact = name.lower().startswith("http")
        if not exact and not folder(name) and switch_to(name):
            return ""
        await asyncio.to_thread(self._listing.join, 20)
        found = "" if exact else choose_program(name, self._programs or {})
        try:
            if place := folder(name):
                os.startfile(place)
            elif found and not WEB.match(name.strip()):
                os.startfile("shell:AppsFolder\\" + self._programs[found])
            elif address := web_address(name):
                name = address
                webbrowser.open(address)
            else:
                return f"there is no program called “{name}” on this computer"
        except OSError as e:
            return f"Windows could not open {name}: {e.strerror or e}"
        for _ in range(100):                # wait for its window, up to ten seconds
            await asyncio.sleep(0.1)
            # A new window, or one that now says something else, such as a browser with a new tab.
            fresh = [h for h, t in windows() if before.get(h) != t and _usable(h) and not _behind(h)]
            if fresh:
                await asyncio.sleep(0.6)
                if user32.GetForegroundWindow() not in fresh:
                    bring_forward(fresh[0])         # Windows sometimes opens things behind what you are using
                    await asyncio.sleep(0.4)
                return ""
        return f"{name} was started but no window has appeared yet"
