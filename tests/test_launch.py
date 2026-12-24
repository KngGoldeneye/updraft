import hashlib
import sys
from dataclasses import replace

import httpx
import pytest

from updraft import launch, models

DATA = bytes(range(256)) * 4096       # 1 MiB
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture(autouse=True)
def model(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(launch.time, "sleep", lambda s, wait=launch.time.sleep: wait(min(s, 0.05)))
    m = replace(models.MODELS["quick"], size=len(DATA), sha256=SHA)
    monkeypatch.setitem(models.MODELS, "quick", m)
    models.path(m).parent.mkdir(parents=True)
    return m


def host(log, serve=lambda start: DATA[start:]):
    def handler(req):
        start = int(req.headers["range"][6:-1])
        log.append(start)
        got = serve(start)
        return got if isinstance(got, httpx.Response) else httpx.Response(206, content=got)
    return httpx.MockTransport(handler)


def part(m):
    return models.path(m).with_suffix(".part")


def test_download_and_resume(model):
    asked, seen = [], []
    part(model).write_bytes(DATA[:1000])
    assert models.to_download(model) == len(DATA) - 1000
    launch.download(model, seen.append, transport=host(asked))
    assert asked == [1000] and seen[-2:] == [1.0, None]
    assert models.path(model).read_bytes() == DATA and models.have(model) and not models.to_download(model)
    launch.download(model, seen.append, transport=host(asked))
    assert asked == [1000], "downloaded again"


def test_dropped_connections_carry_on(model):
    asked = []
    launch.download(model, lambda p: None, transport=host(asked, lambda s: DATA[s:s + 300_000]))
    assert asked == [0, 300_000, 600_000, 900_000]


def test_server_without_resume_starts_over(model):
    part(model).write_bytes(b"old")
    launch.download(model, lambda p: None, transport=host([], lambda s: httpx.Response(200, content=DATA)))
    assert models.path(model).read_bytes() == DATA


def test_damaged_download_is_thrown_away(model):
    with pytest.raises(launch.SetupError, match="damaged"):
        launch.download(model, lambda p: None, transport=host([], lambda s: b"x" * len(DATA)))
    assert not list(models.path(model).parent.iterdir())


def test_offline_gives_up_with_advice(model):
    def off(req):
        raise httpx.ConnectError("no")
    with pytest.raises(launch.SetupError, match="internet"):
        launch.download(model, lambda p: None, transport=httpx.MockTransport(off))


def test_cancel_keeps_progress(model):
    part(model).write_bytes(DATA[:10])
    with pytest.raises(launch.Cancelled):
        launch.download(model, lambda p: None, lambda: True, transport=host([]))
    assert part(model).exists()


def test_full_disk_is_refused_before_downloading(model, monkeypatch):
    monkeypatch.setattr(models, "free_space", lambda: 1000)
    asked = []
    with pytest.raises(launch.SetupError, match="disk space"):
        launch.download(model, lambda p: None, transport=host(asked))
    assert not asked


def test_choice_is_remembered_and_old_files_found(model):
    assert models.chosen() is None
    models.choose(models.MODELS["careful"])
    assert models.chosen().key == "careful"
    old = models.path(model).parent / "mmproj.gguf"
    old.write_bytes(b"x")
    assert models.old_files() == [old]


def test_engine_that_dies_is_explained(tmp_path, monkeypatch):
    monkeypatch.setenv("UPDRAFT_ENGINE", "/bin/false" if sys.platform == "linux" else sys.executable)
    with pytest.raises(launch.SetupError, match="memory"):
        launch.LocalModel(tmp_path / "m.gguf").start()


@pytest.mark.skipif(sys.platform == "win32", reason="uses shell scripts")
def test_falls_back_to_the_safe_engine_and_remembers(tmp_path, monkeypatch):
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
    model = launch.LocalModel(tmp_path / "m.gguf").start(patience=10)
    assert model.proc.poll() is None and (tmp_path / "Updraft" / "use-safe-engine").exists()
    model.stop()
    assert model.proc.poll() is not None
