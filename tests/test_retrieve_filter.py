import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from corpus import fill  # noqa: E402
from helpers_kb import HashEmbedder, chunk, repo  # noqa: E402

from ghkb.answer import build_prompt, source_view  # noqa: E402
from ghkb.retrieve import search  # noqa: E402
from ghkb.store import Store  # noqa: E402

BOTH = "authentication users and postgres branching"


@pytest.fixture
def kit(tmp_path):
    emb = HashEmbedder()
    store = Store(tmp_path / "kb", emb.model_name)
    fill(store, emb)  # neon: snapshots 2026-10-06 and 2026-10-13; clerk: 2026-10-13; acme/empty: none
    return store, emb


def ids(found):
    return [r["id"] for r in found]


def repos(found):
    return {r["repo_id"] for r in found}


def test_no_filter_means_no_allowed_set(kit):
    store, _ = kit
    assert store.repo_ids_where() is None
    assert store.repo_ids_where(since="2026-10-13") == {1, 2} and store.repo_ids_where(until="2026-10-06") == {1}
    assert store.repo_ids_where(lang="typescript") == {2} and store.repo_ids_where(lang="Rust", since="2026-10-13") == {1}
    assert store.repo_ids_where(since="2026-10-14") == set() and store.repo_ids_where(lang="Cobol") == set()


def test_a_filtered_search_returns_only_the_allowed_repositories_and_their_chunks(kit):
    store, emb = kit
    everything = search(store, emb, BOTH)
    assert {1, 2} <= repos(everything)  # repository 3 (acme/empty) may match too: it has no snapshots, so every date filter drops it
    only_clerk = search(store, emb, BOTH, lang="TypeScript")
    assert set(ids(only_clerk)) == {i for i in ids(everything) if i.startswith("2:")}
    assert repos(search(store, emb, BOTH, until="2026-10-06")) == {1}
    assert repos(search(store, emb, BOTH, since="2026-10-13")) == {1, 2}


def test_a_filter_that_matches_nothing_gives_nothing(kit):
    store, emb = kit
    assert search(store, emb, "postgres", since="2026-10-14") == [] and search(store, emb, "postgres", lang="Cobol") == []
    assert search(store, emb, "postgres", since="2026-10-07", until="2026-10-12") == []


def test_a_repository_without_a_language_is_found_unfiltered_and_never_by_a_language_filter(kit):
    store, emb = kit
    assert 3 in repos(search(store, emb, "repository with no README"))
    assert 3 not in repos(search(store, emb, "repository with no README", lang="Rust"))


def test_results_say_when_the_repository_first_trended_and_on_how_many_days(kit):
    store, emb = kit
    by_repo = {r["repo_id"]: r for r in search(store, emb, BOTH + " and no readme")}
    assert (by_repo[1]["first_trended"], by_repo[1]["days_trended"]) == ("2026-10-06", 2)
    assert (by_repo[2]["first_trended"], by_repo[2]["days_trended"]) == ("2026-10-13", 1)
    assert (by_repo[3]["first_trended"], by_repo[3]["days_trended"]) == (None, 0)


def test_the_prompt_names_the_trend_only_when_it_is_known(kit):
    store, emb = kit
    found = search(store, emb, "postgres branching")
    prompt = build_prompt("q", [], [source_view(i, r) for i, r in enumerate(found, 1)])
    assert "first trended 2026-10-06, 2 days)" in prompt
    plain = build_prompt("q", [], [source_view(1, {k: v for k, v in found[0].items() if k not in ("first_trended", "days_trended")})])
    assert "first trended" not in plain


def test_a_narrow_filter_still_fills_the_dense_list(tmp_path, monkeypatch):
    """5 repositories of 60 chunks each: the allowed repository is 20% of the index, and a fixed over-fetch of 2 x 10 = 20 nearest
    holds only about 4 of its chunks. The search must look further down the ranking until it has enough."""
    import random

    monkeypatch.setattr("ghkb.store.FILTER_OVERFETCH", 2)
    store = Store(tmp_path / "kb", "intfloat/multilingual-e5-base")
    rng = random.Random(7)
    for rid in range(1, 6):
        store.upsert_repo(repo(rid, f"a/r{rid}"))
        chunks = [chunk(f"{rid}:readme:{k}", rid, n=k) for k in range(1, 61)]
        store.replace_repo_chunks(rid, chunks, [[rng.random() for _ in range(8)] for _ in chunks], "s")
    got = store.search_dense([rng.random() for _ in range(8)], 10, allowed={5})
    assert len(got) == 10 and all(i.startswith("5:") for i in got)
