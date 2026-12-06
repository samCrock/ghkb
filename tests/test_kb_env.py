import sqlite3

import pytest


def test_fts5_is_available_and_ignores_accents():
    db = sqlite3.connect(":memory:")
    db.execute("create virtual table f using fts5(text, tokenize='unicode61 remove_diacritics 2')")
    db.execute("insert into f values ('perché è così facile')")
    assert db.execute("select count(*) from f where f match '\"perche\"'").fetchone()[0] == 1


def test_chroma_round_trip_is_quiet(tmp_path, capfd):
    chromadb = pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)
    client = chromadb.PersistentClient(path=str(tmp_path))
    col = client.get_or_create_collection("chunks", metadata={"hnsw:space": "cosine"})
    col.upsert(ids=["a", "b"], embeddings=[[1.0, 0.0], [0.0, 1.0]], metadatas=[{"post_id": "p1"}, {"post_id": "p2"}])
    assert col.query(query_embeddings=[[1.0, 0.0]], n_results=1)["ids"][0] == ["a"]
    col.delete(where={"post_id": "p1"})
    assert col.count() == 1
    assert "telemetry" not in capfd.readouterr().err.lower()  # posthog 5.4.0 pin: no capture() noise
