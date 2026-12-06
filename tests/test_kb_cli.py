import json

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

import kb  # noqa: E402
from corpus import REPOS, seed  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402

from ghkb.chunking import build_chunks  # noqa: E402
from ghkb.store import Store  # noqa: E402


def seeded(tmp_path, emb):
    where = tmp_path / "kb"
    store = Store(where, emb.model_name)
    seed(store)
    store.close()
    return str(where)


def test_ingest_then_search(tmp_path, capsys):
    emb = HashEmbedder()
    where = seeded(tmp_path, emb)
    assert kb.main(["ingest", "--dir", where], embedder=emb) == 0
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    total = sum(len(build_chunks(r)) for r in REPOS)
    assert (summary["ingested"], summary["chunks"], summary["failed"], summary["chunks_total"]) == (3, total, [], total)
    assert kb.main(["ingest", "--dir", where], embedder=emb) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["unchanged"] == 3
    assert kb.main(["search", "neon postgres", "--dir", where, "-k", "3"], embedder=emb) == 0
    out = capsys.readouterr().out
    assert out.startswith("[1] neondatabase/neon https://github.com/neondatabase/neon") and "score" in out


def test_search_prints_the_section_and_nothing_for_an_empty_index(tmp_path, capsys):
    emb = HashEmbedder()
    where = str(tmp_path / "empty")
    assert kb.main(["search", "anything", "--dir", where], embedder=emb) == 0
    assert capsys.readouterr().out == ""
    where = seeded(tmp_path, emb)
    kb.main(["ingest", "--dir", where], embedder=emb)
    capsys.readouterr()
    kb.main(["search", "clerk sign in components", "--dir", where, "-k", "1"], embedder=emb)
    assert "(readme, Clerk" in capsys.readouterr().out
