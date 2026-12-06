import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from corpus import REPOS, fill, seed  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402

from ghkb.chunking import build_chunks  # noqa: E402
from ghkb.ingest import ingest_all, ingest_batch, ingest_repo, signature  # noqa: E402
from ghkb.retrieve import search  # noqa: E402
from ghkb.store import Store  # noqa: E402


@pytest.fixture
def kit(tmp_path):
    emb = HashEmbedder()
    store = Store(tmp_path / "kb", emb.model_name)
    seed(store)
    return store, emb


def test_a_new_repository_is_embedded_and_a_second_pass_does_nothing(kit):
    store, emb = kit
    first = ingest_repo(store, emb, store.get_repo(1))
    n = len(build_chunks(store.get_repo(1)))
    assert first == {"status": "ingested", "chunks": n} and emb.embedded == n and store.count() == n
    again = ingest_repo(store, emb, store.get_repo(1))
    assert again == {"status": "unchanged", "chunks": n} and emb.embedded == n


def test_popularity_changes_do_not_re_embed_but_a_new_description_does(kit):
    store, emb = kit
    ingest_repo(store, emb, store.get_repo(1))
    before = emb.embedded
    store.upsert_repo({"repo_id": 1, "stars": 99999, "forks": 1, "pushed_at": "2026-10-20T00:00:00Z"})
    assert ingest_repo(store, emb, store.get_repo(1))["status"] == "unchanged" and emb.embedded == before
    store.upsert_repo({"repo_id": 1, "description": "Postgres that scales to zero"})
    assert ingest_repo(store, emb, store.get_repo(1))["status"] == "ingested" and emb.embedded > before
    assert "scales to zero" in store.chunks(["1:meta:0"])["1:meta:0"]["text"]


def test_a_changed_readme_replaces_its_chunks(kit):
    store, emb = kit
    ingest_repo(store, emb, store.get_repo(2))
    store.upsert_repo({"repo_id": 2, "readme": "# Clerk\n\n" + "Brand new text about passkeys and organisations. " * 8})
    assert ingest_repo(store, emb, store.get_repo(2))["status"] == "ingested"
    texts = " ".join(c["text"] for c in store.repo_chunks(2))
    assert "passkeys" in texts and "sign in components" not in texts


def test_force_embeds_again_and_the_signature_depends_on_model_and_chunker(kit, monkeypatch):
    store, emb = kit
    ingest_repo(store, emb, store.get_repo(3))
    before = emb.embedded
    assert ingest_repo(store, emb, store.get_repo(3), force=True)["status"] == "ingested" and emb.embedded > before
    chunks = build_chunks(store.get_repo(1))
    assert signature(chunks, "model-a") != signature(chunks, "model-b")
    a = signature(chunks, "m")
    monkeypatch.setattr("ghkb.ingest.CHUNKER_VERSION", 2)
    assert signature(chunks, "m") != a


def test_ingest_all_counts_and_a_second_pass_skips_everything(kit):
    store, emb = kit
    first = ingest_all(store, emb)
    assert (first["ingested"], first["unchanged"], first["failed"]) == (3, 0, []) and first["chunks"] == store.count()
    second = ingest_all(store, emb)
    assert (second["ingested"], second["unchanged"]) == (0, 3)


def test_one_failing_repository_does_not_stop_the_others(kit):
    store, emb = kit

    class Boom(HashEmbedder):
        def embed_passages(self, texts):
            if any("Clerk" in t for t in texts):
                raise RuntimeError("boom")
            return super().embed_passages(texts)

    out = ingest_all(store, Boom())
    assert out["ingested"] == 2 and [f["repo_id"] for f in out["failed"]] == [2] and "boom" in out["failed"][0]["error"]
    assert store.get_repo(2)["sig"] is None  # retried on the next run


def test_the_corpus_is_found_by_content_and_by_name(tmp_path):
    emb = HashEmbedder()
    store = Store(tmp_path / "kb", emb.model_name)
    fill(store, emb)
    assert search(store, emb, "neon postgres")[0]["full_name"] == "neondatabase/neon"
    assert search(store, emb, "clerk sign in components")[0]["full_name"] == "clerk/javascript"
    assert search(store, emb, "acme/empty")[0]["full_name"] == "acme/empty"
    assert len(REPOS) == 3


def test_a_batch_embeds_in_one_call_and_a_second_pass_does_nothing(kit):
    store, emb = kit
    calls = []
    real = emb.embed_passages
    emb.embed_passages = lambda texts: calls.append(len(texts)) or real(texts)
    repos = store.all_repos()
    out = ingest_batch(store, emb, repos)
    n = sum(len(build_chunks(r)) for r in repos)
    assert out == {"ingested": 3, "unchanged": 0, "failed": []} and store.count() == n and calls == [n]
    assert ingest_batch(store, emb, store.all_repos()) == {"ingested": 0, "unchanged": 3, "failed": []} and calls == [n, 0]


def test_one_failing_repository_in_a_batch_does_not_stop_the_others(kit, monkeypatch):
    store, emb = kit
    real = store.replace_repo_chunks

    def flaky(repo_id, *args):
        if repo_id == 2:
            raise RuntimeError("boom")
        return real(repo_id, *args)

    monkeypatch.setattr(store, "replace_repo_chunks", flaky)
    out = ingest_batch(store, emb, store.all_repos())
    assert out["ingested"] == 2 and [f["repo_id"] for f in out["failed"]] == [2] and "boom" in out["failed"][0]["error"]
    assert store.get_repo(2)["sig"] is None and store.get_repo(1)["sig"]
