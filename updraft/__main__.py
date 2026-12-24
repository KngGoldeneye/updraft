from __future__ import annotations

import argparse
import os
import sys

from . import __version__, config


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="updraft", description="Talk or type, and watch it happen on your screen.")
    p.add_argument("request", nargs="*", help="what to do first (optional)")
    p.add_argument("--backend", choices=config.PRESETS)
    p.add_argument("--model")
    p.add_argument("--base-url", help="any OpenAI-compatible server, with --backend custom")
    p.add_argument("--coords", choices=("auto", "pixel", "1000"), help="how the model reports positions")
    p.add_argument("--effort", help="reasoning effort for OpenAI models (default none)")
    p.add_argument("--fast", action="store_true", default=None, help="OpenAI fast tier: quicker, costs more")
    p.add_argument("--cursor", choices=config.CURSOR_SPEEDS)
    p.add_argument("--monitor", type=int)
    p.add_argument("--voice", action="store_true", default=None, help="enable the microphone")
    p.add_argument("--speak", action="store_true", default=None, help="spoken replies (realtime backend)")
    p.add_argument("--dry-run", action="store_true", default=None, help="show what it would do; touch nothing")
    p.add_argument("--terminal", action="store_true", help="no windows: run one request, then exit")
    p.add_argument("--doctor", action="store_true", help="check this computer's setup")
    p.add_argument("--version", action="version", version=__version__)
    return p


def doctor(cfg: config.Config) -> int:
    bad = 0

    def check(name, fn):
        nonlocal bad
        try:
            print(f"ok    {name}: {fn()}")
        except Exception as e:
            bad += 1
            print(f"FAIL  {name}: {e}")

    def settings():
        if issues := cfg.problems():
            raise RuntimeError("; ".join(issues))
        return f"{cfg.backend}, {cfg.model_name}"

    def screen():
        from .screen import Screen
        s = Screen(cfg.monitor, cfg.fps, cfg.max_side).start()
        f = s.look()
        s.stop()
        if not f.thumb.any():
            raise RuntimeError("the picture is all black; allow Screen Recording for this program")
        return f"{f.size[0]}x{f.size[1]}"

    def control():
        from .control import Guard
        g = Guard(lambda: None)
        g.start()
        g.stop()
        if sys.platform == "darwin" and not all(getattr(x, "IS_TRUSTED", True) for x in g._listeners):
            raise RuntimeError("allow Accessibility and Input Monitoring for this program")
        return "mouse and keyboard available"

    def mic():
        from .voice import Mic
        Mic(16000, lambda b: None).close()
        return "available"

    def model():
        import httpx
        try:
            found = [m["id"] for m in httpx.get(cfg.url + "/models", timeout=5).json()["data"]]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise RuntimeError(f"nothing is answering at {cfg.url}. Install Ollama from ollama.com and start it") from None
        if cfg.model_name not in found:
            raise RuntimeError(f"not downloaded yet. Run: ollama pull {cfg.model_name}")
        return f"{cfg.model_name} is ready"

    check("settings", settings)
    if cfg.backend == "ollama":
        check("model", model)
    check("screen", screen)
    check("input", control)
    if cfg.voice:
        check("microphone", mic)
    return 1 if bad else 0


def main(argv=None) -> int:
    p = parser()
    args = p.parse_args(argv)
    try:
        cfg = config.load(vars(args))
    except (ValueError, TypeError) as e:
        p.error(str(e))
    if sys.platform.startswith("linux"):
        if os.environ.get("WAYLAND_DISPLAY") and os.environ.get("XDG_SESSION_TYPE") == "wayland":
            p.error("Wayland does not let apps see or control the screen this way. Log in to an X11 session.")
        if not os.environ.get("DISPLAY"):
            p.error("no display found")
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    if args.doctor:
        return doctor(cfg)
    if issues := cfg.problems():
        p.error("; ".join(issues))
    request = " ".join(args.request)
    from . import app
    try:
        if args.terminal:
            if not request:
                p.error("--terminal needs a request")
            if cfg.voice:
                p.error("--terminal does not take voice")
            return app.run_terminal(cfg, request)
        return app.run_ui(cfg, request)
    except RuntimeError as e:
        print(f"updraft: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
