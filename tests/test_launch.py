import hashlib
import sys

import httpx
import pytest

from updraft import launch

DATA = bytes(range(256)) * 4096       # 1 MiB
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(launch, "FILES", {"model.gguf": (SHA, len(DATA))})
    monkeypatch.setattr(launch.time, "sleep", lambda s, wait=launch.time.sleep: wait(min(s, 0.05)))


def host(log, serve=lambda start: DATA[start:]):
    def handler(req):
        if req.url.host == "auth.docker.io":
            return httpx.Response(200, json={"token": "t"})
        start = int(req.headers["range"][6:-1])
        log.append(start)
        got = serve(start)
        return got if isinstance(got, httpx.Response) else httpx.Response(206, content=got)
    return httpx.MockTransport(handler)


def test_download_and_resume(tmp_path):
    asked, seen = [], []
    (tmp_path / "model.gguf.part").write_bytes(DATA[:1000])
    launch.download(tmp_path, seen.append, transport=host(asked))
    assert asked == [1000] and seen[-2:] == [1.0, None]
    assert (tmp_path / "model.gguf").read_bytes() == DATA and not launch.missing(tmp_path)
    launch.download(tmp_path, seen.append, transport=host(asked))
    assert asked == [1000], "downloaded again"


def test_dropped_connections_carry_on(tmp_path):
    asked = []
    launch.download(tmp_path, lambda p: None, transport=host(asked, lambda s: DATA[s:s + 300_000]))
    assert asked == [0, 300_000, 600_000, 900_000]


def test_server_without_resume_starts_over(tmp_path):
    (tmp_path / "model.gguf.part").write_bytes(b"old")
    launch.download(tmp_path, lambda p: None, transport=host([], lambda s: httpx.Response(200, content=DATA)))
    assert (tmp_path / "model.gguf").read_bytes() == DATA


def test_damaged_download_is_thrown_away(tmp_path):
    with pytest.raises(launch.SetupError, match="damaged"):
        launch.download(tmp_path, lambda p: None, transport=host([], lambda s: b"x" * len(DATA)))
    assert not list(tmp_path.iterdir())


def test_offline_gives_up_with_advice(tmp_path):
    def off(req):
        raise httpx.ConnectError("no")
    with pytest.raises(launch.SetupError, match="internet"):
        launch.download(tmp_path, lambda p: None, transport=httpx.MockTransport(off))


def test_cancel_keeps_progress(tmp_path):
    (tmp_path / "model.gguf.part").write_bytes(DATA[:10])
    with pytest.raises(launch.Cancelled):
        launch.download(tmp_path, lambda p: None, lambda: True, transport=host([]))
    assert (tmp_path / "model.gguf.part").exists()


def test_engine_that_dies_is_explained(tmp_path, monkeypatch):
    monkeypatch.setenv("UPDRAFT_ENGINE", "/bin/false" if sys.platform == "linux" else sys.executable)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    (tmp_path / "Updraft").mkdir()
    with pytest.raises(launch.SetupError, match="memory"):
        launch.LocalModel(tmp_path).start()


@pytest.mark.skipif(sys.platform == "win32", reason="uses shell scripts")
def test_falls_back_to_the_safe_engine_and_remembers(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    (tmp_path / "Updraft").mkdir()
    server = (f"#!{sys.executable}\nimport sys\nfrom http.server import *\n"
              "class H(BaseHTTPRequestHandler):\n def do_GET(s): s.send_response(200); s.end_headers()\n"
              "HTTPServer(('127.0.0.1', int(sys.argv[sys.argv.index('--port') + 1])), H).serve_forever()\n")
    paths = []
    for name, text in (("engine", "#!/bin/sh\nexit 9\n"), ("engine-safe", server)):
        (tmp_path / name).mkdir()
        paths.append(tmp_path / name / "llama-server.exe")
        paths[-1].write_text(text)
        paths[-1].chmod(0o755)
    monkeypatch.setenv("UPDRAFT_ENGINE", ":".join(map(str, paths)))
    model = launch.LocalModel(tmp_path).start(patience=10)
    assert model.proc.poll() is None and (tmp_path / "Updraft" / "use-safe-engine").exists()
    model.stop()
    assert model.proc.poll() is not None
