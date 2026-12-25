# Updraft

Talk or type, and watch it happen. Updraft is an open-source, real-time computer-use agent in the spirit of
[OpenAI Skydive](https://openai.com/index/meet-skydive/). It works with OpenAI models or any vision model behind an
OpenAI-compatible API, including one running on your own machine.

It is an independent project, not affiliated with OpenAI.

![Updraft asking before it presses Send](docs/screenshot.png)

> **Status: early.** Tested on real Windows and on Linux with free models. The OpenAI backends have only been tested
> against stand-in servers.

## Windows: one click

Download [`Updraft-Setup.exe`](https://github.com/KngGoldeneye/updraft/releases/latest) and run it. It needs 64-bit
Windows 10 (1809) or later and no administrator rights. Nothing else needs installing.

Updraft then asks which free AI model you want, and downloads only that one:

<img src="docs/picker.png" alt="The model picker, offering Quick and Careful" width="420">

| Model | Download | Memory | Right first step | Time per step |
| --- | --- | --- | --- | --- |
| **Quick** (Qwen3.5 2B) | 1.3 GB | about 3 GB | 18 of 24 | 1.9 s |
| **Careful** (Qwen3.5 4B) | 2.7 GB | about 6 GB | 24 of 24 | 4.4 s |
| **Online** (GPT-OSS 120B, see below) | nothing | nothing | 23 of 24 | 0.3 s |

Measured without a graphics card, on 4 processor cores, with 24 loosely worded requests such as "no more beeping please",
written before the instructions to the models were last improved. Your times will differ.

**Which to choose.** Quick suits most computers, but it makes mistakes when you do not use the words on the screen. If it
gets things wrong too often, use Online, or Careful if you have the memory for it. You can switch models, or free up the space of one you no longer use, from the sliders button in the bar.

**It does not look at pictures of your screen.** It reads the names of buttons, boxes and labels that Windows gives to
screen readers, which is why small models are quick. With Quick and Careful, nothing on your screen leaves your computer. The catch: it
cannot work in programs that do not describe themselves, such as most games and some drawing apps.

It runs at low priority and leaves a processor core free, so the rest of your computer stays usable.

**Everyday commands skip the model** and take a fraction of a second: "undo that", "copy", "save it", "new tab", "go back",
"scroll down", "turn up the volume", "pause the music", "show the desktop", "close Notepad", "press control shift T",
"type see you at eight", "open my downloads", "open YouTube", "google cheap flights to Rome", "play jazz on YouTube". So does
naming a button or program.

### Talking to it

Press the microphone, or **Ctrl+Alt+Space** from any program. The first time, it offers to download speech recognition
(57 MB, English), which also runs on your computer.

- Just say what you want: "open Calculator", "go to example dot com", "type hello, how are you".
- **It starts while you are still talking.** In "open Calculator, press seven, then press plus", Calculator opens before
  you have finished. "No, open Notepad instead" drops what it was doing.
- Say "**stop**" at any time. Esc twice also works, and never mishears you.
- When it asks before sending or deleting, answer "yes" or "no".
- It stops listening by itself after three quiet minutes.

**Who it listens to.** It ignores noise and most talk that does not sound like an instruction. For more certainty, press
the sliders button and choose Voice:

- **Only when I say its name.** Call it what you like: "Jarvis, open Notepad". Or say the name, then the request.
- **Only my voice.** Read four lines aloud and it learns to tell you from other people (a 40 MB download). On recordings
  of 40 people it accepted the right person 97% of the time, and somebody else 2% of the time. It is a convenience, not
  a lock. Your voice is kept as 192 numbers on your computer.

**Understand me better**, in the same window, goes over each phrase with a larger model (480 MB, about 1 GB of memory).
On recordings of 40 people it got 1.7% of words wrong, against 3.9% without it. Quiet microphones are turned up by
themselves.

### The online model

The third choice in the picker uses GPT-OSS 120B on [Groq](https://groq.com), with your own free key (no payment card).
Nothing is downloaded, and your computer does no heavy work. On the test requests above it got 23 of 24 right, in about
0.3 seconds each.

**It sends Groq the words in the window you are using**, so do not choose it for private work. By default Groq does not
keep them, and its terms bar it from training on them. The free plan allows 100 requests a day and 10 a minute; past that,
Updraft uses the model on your computer, if you have downloaded one. Everyday commands, and naming a button or program
outright ("open Calculator", "press Save"), use no request at all.

The installer is not code-signed, so Windows may say "Windows protected your PC". To go ahead, choose **More info**, then
**Run anyway**. Only do this if you trust where you got the file.

Uninstall from Windows Settings; that removes the models too. Logs are in `%LOCALAPPDATA%\Updraft`; they do not contain
your requests or screen.

To build the installer yourself, on Linux: `packaging/windows/build.sh`.

## Linux, or from source

No account, key or payment. This version looks at pictures of the screen, which is much slower without a graphics card.

1. Install [Ollama](https://ollama.com/download) and Python 3.11 or later.
2. Download the model, about 3.4 GB:

   ```bash
   ollama pull qwen3-vl:4b-instruct
   ```

3. Get Updraft and install it:

   ```bash
   git clone https://github.com/KngGoldeneye/updraft && cd updraft
   pip install ".[voice]"
   ```

4. Open it, then type what you want:

   ```bash
   updraft
   ```

Add `--voice` to talk instead. `updraft --doctor` checks your setup.

**Speed depends on your computer.** With no graphics card (4 processor cores), the default model took about 30 to 40
seconds for each step, so a two-step task took about three minutes. A graphics card should be much faster; that has not
been measured.

| Model | Good for |
| --- | --- |
| `qwen3-vl:2b-instruct` | slower computers. About a third quicker, but it makes noticeably more mistakes |
| `qwen3-vl:4b-instruct` | the default |
| `qwen3-vl:8b-instruct` | graphics cards with 8 GB or more; more reliable |

Choose one with `--model`.

Not ready to hand over the mouse? `--dry-run` shows what it would do and touches nothing.

**Stop it at any time:** press Esc twice or press Stop. You can also say "stop" with `--voice`. `Ctrl+Alt+Space` opens the bar, or stops a running task.

### Other models

Optional, and these may cost money:

```bash
# OpenAI (paid; set OPENAI_API_KEY)
updraft --backend openai

# OpenAI, with your voice going straight into the model (paid)
updraft --backend realtime --voice --speak

# Any OpenAI-compatible server, such as LM Studio, llama.cpp or vLLM (key, if it has one, in UPDRAFT_API_KEY)
updraft --backend custom --base-url http://localhost:1234/v1 --model <model>
```

## How it compares

| Skydive | Updraft |
| --- | --- |
| Live video into the model | The screen is captured up to 10 times a second. Local models get 1 image per turn, other HTTP models up to 3; the realtime backend gets new frames while actions run. Not true video. |
| Acts while you are still talking | Yes, from your first short pause |
| Acts while the model is still thinking | Each action runs as soon as its line has streamed in |
| Your input always wins | Yes. Touch the mouse or keyboard and it pauses, then looks again before going on |
| Asks before sending or deleting | Yes. No answer within 20 seconds means no |
| Draws and writes on your screen | Circles, boxes, arrows, captions, and you can ask for other colours |
| Adjustable cursor speed | `--cursor slow`, `normal`, `fast` or `instant` |
| Audio straight into the model | `--backend realtime`; otherwise speech is recognised on your computer |

The biggest gap is speed. OpenAI rebuilt its inference stack for Skydive and offers no API for it, so Updraft is as fast
as the model you point it at.

## Safety

An agent with your mouse can do anything you can. Updraft adds these checks on your computer, outside the model:

- Buttons that look like send, pay, delete or similar, and risky shell commands, need your approval. The model can ask for
  more reviews but cannot skip these.
- If the spot it is about to click has changed since it looked, it does not click. On Windows it finds the button again
  just before clicking.
- It adds to a page of your writing and does not replace it, unless you select it first. Boxes of one line are replaced.
- If a click changed nothing on screen, the same click is not sent again, so nothing is ordered or sent twice by mistake.
- It cannot approve itself: its own bar is hidden from the model. If the bar covers a button, it moves aside.

These have limits. The button check relies on the model naming what it clicks honestly and in English, and a web page can try to mislead the
model. Do not leave it unattended with accounts or files you care about.

**Privacy.** Screenshots stay in memory and are never saved by Updraft. With the default local model they never leave your
computer. With an online backend they are sent to that provider, as is your microphone audio with `realtime`. Everything visible on the chosen monitor is included.

## Platforms

- **Linux (X11):** tested. Drawings need a compositor, which most desktops have. Wayland is not supported.
- **Windows:** tested on Windows Server 2025, which shares its desktop with Windows 11: Notepad, Calculator, Settings and
  Edge. Windows does not let Updraft control programs that run as administrator.
- **macOS:** the libraries support it, but it has not been tested. It will ask for Screen Recording, Accessibility, Input
  Monitoring and Microphone.

On-device speech recognition is English only and downloads a 57 MB model on first use. In a test of 192 spoken commands
in 8 computer-made voices, it got 167 exactly right, and 160 with background noise.

## Settings

Any long option can be set in `~/.config/updraft/config.toml`:

```toml
model = "qwen3-vl:8b-instruct"
cursor = "normal"
coords = "auto"        # "pixel" or "1000" if clicks land in the wrong place
max_side = 1440        # smaller is faster, larger is sharper
review_seconds = 20
```

If clicks land consistently off target, try `--coords 1000`: some models answer on a 0 to 1000 grid.

## Development

```bash
pip install -e '.[voice,dev]'
xvfb-run -s "-screen 0 1000x600x24" pytest
```

The desktop tests use a real display, a real app and real input; only the model is scripted. They need `xdotool`.

| File | Job |
| --- | --- |
| `reader.py`, `windows.py`, `text_session.py` | the quick way: reading the window as text (Windows) |
| `instant.py`, `names.py` | commands that need no model, and which program or place a name means |
| `models.py`, `online.py` | the models to choose from |
| `voice.py`, `spoken.py`, `attention.py` | hearing, splitting a request into steps, and deciding whether it was meant for it |
| `screen.py` | live capture and change detection |
| `actions.py` | the action language and its validation |
| `brains.py`, `realtime.py` | model connections |
| `session.py` | the look, act, look loop |
| `control.py` | mouse and keyboard, and yielding to you |
| `safety.py` | what needs approval |
| `launch.py`, `packaging/` | the Windows installer and its first run |
| `ui.py`, `look.py`, `setup_window.py` | the bar, the drawing layer, the ribbon, the first-run window |
| `app.py` | putting it together |

MIT licensed.
