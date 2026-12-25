"""Run on a real Windows desktop (GitHub Actions): reads real programs through UI Automation
and carries out requests with the real quick model. Prints everything; exits 1 on failure."""
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import zipfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
sys.stderr = sys.stdout
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
root = Path(__file__).resolve().parent.parent
work = Path(os.environ.get("RUNNER_TEMP", ".")) / "updraft"
(root / "screens").mkdir(exist_ok=True)
work.mkdir(exist_ok=True)
subprocess.run(["reg", "add", r"HKLM\Software\Policies\Microsoft\Edge", "/v", "HideFirstRunExperience", "/t", "REG_DWORD",
                "/d", "1", "/f"], capture_output=True)       # no welcome tour in the way

from updraft import app as application  # noqa: E402
from updraft import launch, models, windows  # noqa: E402
from updraft.config import Config  # noqa: E402

failures = []


def shot(name):
    import mss
    import mss.tools
    with mss.mss() as s:
        im = s.grab(s.monitors[1])
        mss.tools.to_png(im.rgb, im.size, output=str(root / "screens" / f"{name}.png"))


def check(name, good, detail=""):
    print(("PASS " if good else "FAIL ") + name, detail)
    if not good:
        failures.append(name)


def look(tag):
    started = time.time()
    page = windows.Eyes().read()
    print(f"--- {tag}: {len(page.items)} things in {time.time() - started:.2f}s\n{page.text}\n---")
    return page


class App:
    """Updraft without its window: the engine, the session and a real model."""

    def __init__(self, model):
        self.events = []
        self.engine = application.Engine(Config(backend="custom", base_url=model.url + "/v1", model="quick", read=True,
                                                fps=5, hotkey=""), lambda k, **d: self.events.append((k, d))).start()

    def ask(self, text, limit=90, allow=True):
        self.events.clear()
        began = time.time()
        self.engine.submit(text)
        while time.time() - began < limit:
            names = [k for k, _ in self.events]
            if "review" in names and "review_over" not in names:
                self.engine.answer(allow)
            if "busy" in names and names[-1] == "idle":
                break
            time.sleep(0.05)
        did = [d["action"].brief() for k, d in self.events if k == "act"]
        said = [d["action"].text for k, d in self.events if k == "say"] + [d["text"] for k, d in self.events if k == "error"]
        print(f"ASK {text!r}: {time.time() - began:.1f}s did={did} said={said}")
        return did


def everyday(updraft):
    """What people do all day, and the ways it could go wrong."""
    def note():
        windows.switch_to("Notepad")
        time.sleep(0.6)
        page = windows.Eyes().read()
        return next((e.value.replace("\r", "\n") for e in page.items.values() if "Text Editor" in e.name or e.role == "document"), "?")
    windows.switch_to("Notepad")
    before = note()
    updraft.ask("type second line")
    after = note()
    check("typing keeps what was there", "hello from Updraft" in after and "second line" in after, repr(after))
    windows.switch_to("Target")
    time.sleep(0.5)
    windows.switch_to("Notepad")
    updraft.ask("add the words third line to the end of the note")
    after = note()
    check("so does the model", "hello from Updraft" in after and "third line" in after, repr(after))
    check("adds it once", after.count("third line") == 1, repr(after))
    long = "The quick brown fox (aged 7) jumps over 12 lazy dogs; it's £3.50 & \"free\" — naïve, no? " * 4
    windows.switch_to("Target")
    windows.switch_to("Notepad")
    updraft.ask("type " + long.strip())
    check("types every letter", long.strip() in note(), repr(note()))
    updraft.ask("select all")
    updraft.ask("copy that")
    updraft.ask("press backspace")
    check("shortcuts reach the program", note().strip() == "", repr(note()))
    updraft.ask("undo that")
    check("undo brings it back", "hello from Updraft" in note(), repr(note()))
    updraft.ask("open the Format menu")
    time.sleep(0.8)
    page = look("Format menu")
    check("reads an open menu", any("word wrap" in n.lower() for n in page.items))
    updraft.ask("press escape")
    updraft.ask("press escape")
    updraft.ask("close Notepad")
    time.sleep(1.5)
    page = look("closing with unsaved work")
    check("is asked about unsaved work", any("save" in n.lower() for n in page.items))
    updraft.ask("cancel")
    time.sleep(0.5)
    check("and nothing was lost", "hello from Updraft" in note())

    updraft.ask("open my downloads")
    time.sleep(2)
    page = look("downloads")
    check("opens a folder", "downloads" in page.title.lower(), page.title)
    updraft.ask("close this window")
    time.sleep(1)
    check("closes it", "downloads" not in windows.front()[1].lower(), windows.front()[1])
    updraft.ask("search the web for tallest building")
    time.sleep(6)
    check("searches the web", "tallest building" in look("web search").text.lower())
    updraft.ask("open Paint")
    time.sleep(3)
    page = look("Paint")
    check("opens Paint", "paint" in page.title.lower(), page.title)
    updraft.ask("close Paint")
    time.sleep(1.5)
    check("closes a program by name", "paint" not in windows.front()[1].lower(), windows.front()[1])
    updraft.ask("open Flibbertigibbet")
    said = [d["action"].text for k, d in updraft.events if k == "say"]
    check("says so when there is no such program", said and "Flibbertigibbet" in " ".join(said), said)
    windows.switch_to("Target")
    time.sleep(0.5)
    shot("9-everyday")
    for request in ("scroll down", "turn up the volume", "mute the sound", "show the desktop"):
        updraft.ask(request, limit=20)
        said = [d["action"].text for k, d in updraft.events if k == "say"]
        check(request, len(said) == 1 and not any(w in said[0] for w in ("could not", "stuck")), said)
    time.sleep(1)
    check("the desktop is showing", all(windows.user32.IsIconic(h) or not windows._usable(h) for h, t in windows.windows() if t == "Target"))
    windows.switch_to("Target")
    time.sleep(0.5)


def voice_checks(updraft):
    """Windows' own voices speak to Updraft, through everything but the microphone itself."""
    import wave

    import numpy as np

    from updraft import voice
    began = time.time()
    folder = voice.ensure_model(print)
    size = sum(f.stat().st_size for f in folder.iterdir()) / 1e6
    print(f"speech model: {time.time() - began:.0f}s, {size:.0f} MB on disk")
    heard = []
    engine = updraft.engine

    def phrase(text):
        heard.append(text)
        engine.phrase(text)
    ears = engine.ears = voice.Recognizer(folder, engine.heard, phrase, engine.complete, engine.speech_began)

    def speak(text, name):
        file = work / "say.wav"
        subprocess.run(["powershell", "-NoProfile", "-Command", f"""Add-Type -AssemblyName System.Speech
$v = New-Object System.Speech.Synthesis.SpeechSynthesizer; $v.SelectVoice('{name}')
$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono')
$v.SetOutputToWaveFile('{file}', $f); $v.Speak('{text}'); $v.Dispose()"""], check=True)
        with wave.open(str(file)) as w:
            sound = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        sound = np.concatenate([np.zeros(8000, np.float32), sound, np.zeros(16000, np.float32)])
        for i in range(0, len(sound), 800):
            ears.feed(sound[i:i + 800])
            time.sleep(0.05)
    names = subprocess.run(["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Speech; "
                            "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | % { $_.VoiceInfo.Name }"],
                           capture_output=True, text=True).stdout.split("\n")
    names = [n.strip() for n in names if n.strip()]
    print("voices:", names)
    for name in names[:2]:
        windows.switch_to("Target")
        time.sleep(1)
        updraft.events.clear()
        speak("Open Calculator.", name)
        time.sleep(4)
        check(f"opens a program by voice ({name})", "calc" in windows.front()[1].lower(), heard[-1:])
        speak("Press clear.", name)
        time.sleep(2)
        speak("Close this window.", name)
        time.sleep(7)
        check(f"closes it by voice ({name})", "calc" not in windows.front()[1].lower(), heard[-2:])
    windows.switch_to("Target")
    time.sleep(1)
    updraft.events.clear()
    speak("Press send.", names[-1])
    time.sleep(1)
    asked = "review" in [k for k, _ in updraft.events]
    engine.asking_since = time.monotonic() if asked else 0      # the bar does this
    time.sleep(1)
    speak("No.", names[-1])
    time.sleep(1)
    engine.asking_since = 0
    check("asks before sending, and takes no for an answer", asked and "review_over" in [k for k, _ in updraft.events], heard[-2:])
    updraft.events.clear()
    speak("Stop.", names[-1])
    check("stops by voice", "stopped" in [k for k, _ in updraft.events], heard[-1:])

    # several steps in one breath
    windows.switch_to("Target")
    time.sleep(1)
    updraft.events.clear()
    done_talking = []

    def watch():
        while not done_talking:
            if any(k == "act" for k, _ in updraft.events):
                done_talking.append("acted first")
            time.sleep(0.02)
    threading.Thread(target=watch, daemon=True).start()
    speak("Open Calculator, press seven, then press multiply, then press eight, then press equals.", names[-1])
    done_talking.append("talked first")
    check("starts before the sentence is over", done_talking[0] == "acted first")
    began = time.time()
    while time.time() - began < 25 and (engine.session.busy or engine.session.waiting or time.time() - began < 1):
        time.sleep(0.1)
    print(f"finished {time.time() - began:.1f}s after the last word:", [d["action"].brief() for k, d in updraft.events if k == "act"],
          [d["action"].text for k, d in updraft.events if k == "say"])
    text = look("Calculator, by voice").text
    check("does all five steps", "56" in text, heard[-1:])

    # who it listens to, and what it is called
    from updraft import attention
    print("voice matching:", end=" ")
    engine.voiceprint = attention.VoicePrint()
    engine.voiceprint.prepare(print)
    taught = []
    engine.learning = lambda text, sound: taught.append(sound)
    for line in ("Updraft, open my email.", "Updraft, find the letter I wrote last week.", "Updraft, scroll down and read me the news."):
        speak(line, names[0])
    engine.learning = None
    engine.voiceprint.learn(taught)
    engine.only_me = True
    for name, ours in ((names[0], True), (names[-1], False)):
        updraft.events.clear()
        speak("Open Settings.", name)
        time.sleep(3)
        check(f"{'listens to' if ours else 'ignores'} {name}", any(k == "act" for k, _ in updraft.events) is ours, heard[-1:])
    engine.only_me, engine.only_named = False, True
    for line, ours in (("Open Notepad.", False), ("Updraft, open Notepad.", True)):
        updraft.events.clear()
        speak(line, names[-1])
        time.sleep(3)
        check(f"by name: {line}", any(k == "act" for k, _ in updraft.events) is ours, heard[-1:])
    engine.only_named = False
    updraft.events.clear()
    speak("I think she said it closes at nine.", names[0])
    time.sleep(2)
    check("ignores people talking", not any(k == "act" for k, _ in updraft.events), heard[-1:])

    os.environ["UPDRAFT_VOICE_FILE"] = str(work / "reply.wav")
    speaker = voice.Speaker()
    speaker.say("Calculator is open.")
    time.sleep(6)
    speaker.close()
    time.sleep(1.5)
    reply = work / "reply.wav"
    check("speaks replies", reply.exists() and reply.stat().st_size > 20000, reply.stat().st_size if reply.exists() else "no file")
    try:
        voice.Mic(16000, lambda b: None).close()
        print("microphone: opened")
    except voice.VoiceError as e:
        print("microphone:", e)


def main():
    print("windows:", windows.windows())
    print("cores:", windows.physical_cores(), "memory:", round(models.total_memory(), 1))
    shot("0-start")

    target = subprocess.Popen([sys.executable, str(root / "tests" / "target.py")], stdout=subprocess.PIPE, text=True)
    state = []
    threading.Thread(target=lambda: [state.append(line) for line in target.stdout], daemon=True).start()
    time.sleep(4)
    windows.switch_to("Target")
    time.sleep(1)
    page = look("our own test app")
    check("reads buttons", {"Apply", "Send"} <= set(page.items))

    notepad = subprocess.Popen(["notepad.exe"])
    time.sleep(5)
    windows.switch_to("Notepad")
    time.sleep(1)
    page = look("Notepad")
    shot("1-notepad")
    check("reads Notepad", len(page.items) >= 3 and any(e.role in ("document", "edit") for e in page.items.values()))

    model = models.MODELS["quick"]
    began = time.time()
    launch.download(model, lambda p: None)
    check("downloads the model", models.have(model), f"{time.time() - began:.0f}s")
    tools = work / "engine"
    if not any(tools.rglob("llama-server.exe")):
        archive = work / "engine.zip"
        urllib.request.urlretrieve("https://github.com/ggml-org/llama.cpp/releases/download/b13681/"
                                   "llama-b13681-bin-win-vulkan-x64.zip", archive)
        zipfile.ZipFile(archive).extractall(tools)
    os.environ["UPDRAFT_ENGINE"] = str(next(tools.rglob("llama-server.exe")))
    print("engine settings:", launch._share_the_computer(Path(os.environ["UPDRAFT_ENGINE"])))
    began = time.time()
    server = launch.LocalModel(models.path(model)).start()
    os.environ["UPDRAFT_API_KEY"] = server.key
    print(f"engine up in {time.time() - began:.1f}s")
    try:
        updraft = App(server)
        time.sleep(12)      # the warm-up

        updraft.ask("type hello from Updraft")
        time.sleep(1)
        shot("2-typed")
        text = look("Notepad after typing").text
        check("types in Notepad", "hello from Updraft".lower() in text.lower())

        windows.switch_to("Target")
        time.sleep(1)
        updraft.ask("press Apply")
        check("presses a named button", state and '"Apply"' in state[-1], state[-1:] and state[-1].strip())
        updraft.ask("Send it", allow=False)
        check("does not send without a yes", state and '"Send"' not in state[-1])

        updraft.ask("open Calculator")
        time.sleep(4)
        shot("3-calculator")
        page = look("Calculator")
        check("opens a program", "calc" in page.title.lower())
        for key in ("Seven", "Multiply by", "Eight", "Equals"):
            updraft.ask("press " + key)
        text = look("Calculator after").text
        check("uses Calculator", "56" in text)
        updraft.ask("close this window")
        time.sleep(1)
        time.sleep(1)
        shot("4-calculated")

        updraft.ask("open Settings")
        time.sleep(4)
        shot("5-settings")
        page = look("Settings")
        check("reads Settings", len(page.items) > 5)
        for wish, word in (("show me the sound settings", "sound"), ("open Notepad", "notepad"), ("open the Edge browser", "edge")):
            updraft.ask(wish)
            time.sleep(3)
            page = look(wish)
            shot("6-" + word)
            check(wish, word in page.text.split("Other open")[0].lower())
        updraft.ask("go to example.com")
        time.sleep(5)
        shot("7-web")
        check("goes to a website", "example domain" in look("example.com").text.lower())
        updraft.ask("go to iana.org")
        time.sleep(5)
        updraft.ask("click the Domain Names link")
        time.sleep(4)
        shot("8-link")
        check("follows a link", "iana.org/domains" in look("after the link").text.lower())
        everyday(updraft)
        voice_checks(updraft)
        updraft.engine.quit()
    finally:
        server.stop()
        for kind in ("Notepad", "Calculator"):
            print(kind, "is in the Start menu as", windows.choose_program(kind, windows.programs()))
        print((launch.data_dir() / "x86.log").read_text(errors="replace")[-1500:] if (launch.data_dir() / "x86.log").exists() else "")
        notepad.kill()
        target.kill()


try:
    main()
except Exception:
    traceback.print_exc()
    shot("error")
    failures.append("crashed")
print("FAILED: " + ", ".join(failures) if failures else "ALL GOOD")
sys.stdout.flush()
os._exit(1 if failures else 0)
