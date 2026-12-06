import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from helpers_kb import HashEmbedder, chunk, repo  # noqa: E402

from ghkb.retrieve import fts_query, search  # noqa: E402
from ghkb.store import Store  # noqa: E402


@pytest.fixture
def kit(tmp_path):
    emb = HashEmbedder()
    return Store(tmp_path / "kb", emb.model_name), emb


def put(store, emb, repo_id, chunks):
    store.upsert_repo(repo(repo_id, f"acme/r{repo_id}"))
    store.replace_repo_chunks(repo_id, chunks, emb.embed_passages([c["text"] for c in chunks]), "sig")


def test_search_finds_the_chunk_that_shares_the_words(kit):
    store, emb = kit
    put(store, emb, 1, [chunk("1:readme:1", 1, text="deploy an app for free with cloudflare pages")])
    put(store, emb, 2, [chunk("2:readme:1", 2, text="horror movie iceberg explained")])
    top = search(store, emb, "how to deploy for free")[0]
    assert top["repo_id"] == 1 and top["dense_rank"] == 1 and top["keyword_rank"] == 1 and top["score"] > 0


def test_an_exact_name_found_only_by_the_keyword_index_still_wins(kit):
    store, emb = kit
    put(store, emb, 1, [chunk("1:meta:0", 1, text="a talk about hosting", key=["yourbrand/pages"], kind="meta", n=0)])
    put(store, emb, 2, [chunk(f"2:readme:{i}", 2, n=i, text=f"unrelated words number {i}") for i in range(1, 6)])
    top = search(store, emb, "yourbrand/pages")[0]
    assert top["id"] == "1:meta:0" and top["keyword_rank"] == 1


def test_one_long_readme_cannot_crowd_out_other_repositories(kit):
    store, emb = kit
    put(store, emb, 1, [chunk(f"1:readme:{i}", 1, n=i, text=f"deploy deploy step {i}") for i in range(1, 7)])
    put(store, emb, 2, [chunk("2:readme:1", 2, text="deploy once")])
    results = search(store, emb, "deploy", top=8, per_repo=3)
    assert sum(r["repo_id"] == 1 for r in results) == 3
    assert any(r["repo_id"] == 2 for r in results)


def test_at_most_top_results_and_an_empty_index_or_question_gives_nothing(kit):
    store, emb = kit
    assert search(store, emb, "anything at all") == []
    for i in range(1, 11):
        put(store, emb, i, [chunk(f"{i}:readme:1", i, text="shared topic words")])
    assert len(search(store, emb, "shared topic", top=4)) == 4
    assert search(store, emb, "") == [] and search(store, emb, "   ") == []


@pytest.mark.parametrize("question", [
    'what is "AND" NOT *', "C++ vs C#", "a:b", "(unbalanced", "''", "-", "NEAR(x y)", "col:text OR", "?!", "a AND", '"', "\\", "x*", "a\x00b",
])
def test_syntax_heavy_questions_never_raise(kit, question):
    store, emb = kit
    put(store, emb, 1, [chunk("1:readme:1", 1, text="deploy an app")])
    assert isinstance(search(store, emb, question), list)
    store.search_fts(fts_query(question), 5)


def test_accents_are_ignored_both_ways(kit):
    store, emb = kit
    put(store, emb, 1, [chunk("1:readme:1", 1, text="perché è così facile")])
    put(store, emb, 2, [chunk("2:readme:1", 2, text="a different topic entirely")])
    results = search(store, emb, "perche e cosi facile")
    assert results[0]["id"] == "1:readme:1" and results[0]["keyword_rank"] == 1
