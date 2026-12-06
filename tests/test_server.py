import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

import server  # noqa: E402
from corpus import fill  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402

from ghkb import config  # noqa: E402
from ghkb.store import Store  # noqa: E402


def test_the_server_only_ever_listens_on_localhost():
    assert config.HOST == "127.0.0.1"
    for args in (["--host", "0.0.0.0"], ["--host=192.168.1.5"], ["--bind", "0.0.0.0"]):
        with pytest.raises(SystemExit):
            server.parser().parse_args(args)


def test_the_port_the_model_and_the_folder_are_options():
    a = server.parser().parse_args([])
    assert (a.port, a.model, a.dir) == (config.PORT, config.EMBED_MODEL, str(config.KB_DIR))
    b = server.parser().parse_args(["--port", "9000", "--model", "BAAI/bge-m3", "--dir", "x"])
    assert (b.port, b.model, b.dir) == (9000, "BAAI/bge-m3", "x")


def test_build_wires_the_app_without_loading_the_model(tmp_path):
    app, port, embedder = server.build(["--dir", str(tmp_path / "kb"), "--port", "9001"])
    assert port == 9001 and embedder._model is None  # the embedding model is loaded by main(), not by build()
    client = TestClient(app, base_url=f"http://127.0.0.1:{port}")
    assert "state" in client.get("/api/status").json()
    assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 400  # the real app has the host check


def test_the_app_it_builds_runs_the_isolation_gate_before_asking(tmp_path, monkeypatch):
    emb = HashEmbedder()
    fill(Store(tmp_path / "kb", emb.model_name, shared=True), emb)
    asked = []
    monkeypatch.setattr(server, "Embedder", lambda model: emb)
    monkeypatch.setattr(server, "Isolation", lambda: (lambda: ["tools are enabled"]))  # a CLI that is not isolated
    monkeypatch.setattr(server, "ask_claude", lambda *a: asked.append(a) or {"text": "x", "model": "m"})
    app, port, _ = server.build(["--dir", str(tmp_path / "kb")])
    r = TestClient(app, base_url=f"http://127.0.0.1:{port}").post("/api/ask", json={"question": "neon postgres"})
    assert r.status_code == 200 and r.json()["answer"] is None and "not isolated" in r.json()["note"] and r.json()["sources"]
    assert asked == []  # the model was never run

