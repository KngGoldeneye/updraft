"""On a real Windows desktop: run the installer, use the app like a person would, uninstall."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import mss
import mss.tools
from pynput import keyboard, mouse

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from updraft import windows  # noqa: E402

home = Path(os.environ["LOCALAPPDATA"]) / "Updraft"
Path("screens").mkdir(exist_ok=True)
failures = []


def shot(name):
    with mss.MSS() as s:
        im = s.grab(s.monitors[1])
        mss.tools.to_png(im.rgb, im.size, output=f"screens/{name}.png")


def check(name, good, detail=""):
    print(("PASS " if good else "FAIL ") + name, detail)
    if not good:
        failures.append(name)


def wait(test, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if test():
            return True
        time.sleep(0.3)
    return False


def window(title="Updraft"):
    return next((h for h, t in windows.windows() if t == title), 0)


def names():
    try:
        return [e.name for e in windows.Reader().window(window())] if window() else []
    except OSError:
        return []           # it closed as we looked


def click(label, hwnd):
    e = next(e for e in windows.Reader().window(hwnd) if label.lower() in e.name.lower() and e.role != "text")
    mouse.Controller().position = tuple(map(int, e.center))
    time.sleep(0.2)
    mouse.Controller().click(mouse.Button.left)


def main():
    began = time.time()
    done = subprocess.run(["Updraft-Setup.exe", "/S"], timeout=200)
    check("installs", done.returncode == 0 and (home / "app" / "python" / "pythonw.exe").exists(), f"{time.time() - began:.0f}s")
    link = Path(os.environ["USERPROFILE"]) / "Desktop" / "Updraft.lnk"
    check("makes a desktop shortcut", link.exists())
    os.startfile(str(link))
    check("opens the picker", wait(window, 40))
    time.sleep(3)
    shot("1-picker")
    print("things in the picker:", [(e.role, e.name) for e in windows.Reader().window(window())])
    check("downloads nothing before you choose", not list((home / "models").glob("*")) if (home / "models").exists() else True)
    click("download and start", window())
    time.sleep(1.2)
    shot("2-downloading")
    check("downloads the model", wait(lambda: (home / "models" / "quick.gguf").exists(), 900))
    check("only the chosen model", [p.name for p in (home / "models").iterdir()] == ["quick.gguf"])
    check("shows the bar", wait(lambda: "Request" in names(), 60))
    time.sleep(6)
    shot("3-ready")
    subprocess.Popen(["notepad.exe"])
    time.sleep(4)
    click("request", window())
    time.sleep(0.5)
    keys = keyboard.Controller()
    keys.type("type hello in Notepad")
    time.sleep(0.5)
    shot("4-asking")
    keys.tap(keyboard.Key.enter)

    def typed():
        note = next((h for h, t in windows.windows() if t.endswith("Notepad")), 0)
        return note and any("hello" in e.value.lower() for e in windows.Reader().window(note))
    began = time.time()
    check("types in Notepad when asked", wait(typed, 60), f"{time.time() - began:.1f}s")
    time.sleep(4)
    shot("5-done")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Process llama-server | Select -Expand PriorityClass"],
                         capture_output=True, text=True).stdout.strip()
    check("engine runs at low priority", out == "BelowNormal", out)
    click("listen", window())
    check("asks before downloading speech recognition", wait(lambda: any("speech recognition" in n for n in names()), 10))
    shot("7-voice-question")
    click("download", window())
    check("downloads it", wait(lambda: list((home / "models" / "updraft").glob("*/encoder.onnx")), 300))
    time.sleep(6)
    shot("8-voice")         # these machines have no microphone, so this shows what it says then
    check("carries on without a microphone", "Request" in names() and "Settings" in names(), names())
    click("settings", window())
    time.sleep(1)
    shot("9-menu")

    def pick(label):
        """An entry in the menu, which is a window of its own."""
        for h, _ in windows.windows():
            for e in windows.Reader().window(h):
                if label.lower() in e.name.lower() and windows._program(h).startswith("python"):
                    mouse.Controller().position = tuple(map(int, e.center))
                    time.sleep(0.2)
                    mouse.Controller().click(mouse.Button.left)
                    return True
        return False
    check("has a menu", pick("Voice"))
    check("opens the voice window", wait(lambda: window("Updraft voice"), 10))
    time.sleep(1)
    shot("10-voice-window")
    windows.user32.PostMessageW(window("Updraft voice"), 0x10, 0, 0)
    time.sleep(1)
    click("settings", window())
    time.sleep(1)
    pick("AI model")
    time.sleep(5)
    shot("6-switch")
    check("can go back to the picker", "Start" in names())
    windows.user32.PostMessageW(window(), 0x10, 0, 0)       # close the picker: back to the bar
    check("closing it goes back to the bar", wait(lambda: "Request" in names(), 60))
    click("quit", window())
    check("quits with its engine", wait(lambda: "llama-server" not in subprocess.run(["tasklist"], capture_output=True, text=True).stdout, 15))
    print("settings:", json.loads((home / "settings.json").read_text()))
    for log in ("updraft.log", "output.log"):
        print(f"[{log}]", (home / log).read_text("utf-8", "replace")[-1500:])
    subprocess.run([str(home / "app" / "Uninstall.exe"), "/S"], timeout=60)
    check("uninstalls completely", wait(lambda: not home.exists() and not link.exists(), 40), [str(p) for p in home.rglob("*")][:5] if home.exists() else "")


try:
    main()
except Exception:
    import traceback
    traceback.print_exc(file=sys.stdout)
    failures.append("crashed")
    shot("error")
    for log in home.glob("*.log"):
        print(f"[{log.name}]", log.read_text("utf-8", "replace")[-2500:])
print("FAILED: " + ", ".join(failures) if failures else "ALL GOOD")
sys.stdout.flush()
os._exit(1 if failures else 0)
