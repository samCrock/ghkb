import sqlite3

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from helpers_kb import chunk, repo  # noqa: E402

from ghkb.store import SCHEMA_VERSION, SchemaError, Store  # noqa: E402

MODEL = "intfloat/multilingual-e5-base"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "kb", MODEL)
    s.upsert_repo(repo(1))
    s.upsert_repo(repo(2, "acme/other"))
    return s


def test_replace_stores_chunks_with_their_structure(store):
    c = chunk("1:readme:1", text="deploy free", key=["a.dev"], section="Install > Docker")
    store.replace_repo_chunks(1, [c], [[1.0, 0.0]], "sig1")
    assert store.chunks(["1:readme:1"]) == {"1:readme:1": c}
    assert store.get_repo(1)["sig"] == "sig1" and store.count() == 1
    assert store.chunks([]) == {} and store.chunks(["nope"]) == {}


def test_replacing_a_repository_removes_the_chunks_that_no_longer_exist(store):
    store.replace_repo_chunks(1, [chunk("1:readme:1", text="alpha bravo"), chunk("1:readme:2", n=2, text="zulu yankee")], [[1.0, 0.0], [0.0, 1.0]], "s1")
    store.replace_repo_chunks(1, [chunk("1:readme:1", text="alpha bravo")], [[1.0, 0.0]], "s2")
    assert store.count() == 1 and store.chunks(["1:readme:2"]) == {}
    assert store.search_fts('"zulu"', 5) == []
    assert store.search_dense([0.0, 1.0], 5) == ["1:readme:1"]
    assert store.get_repo(1)["sig"] == "s2"


def test_replacing_one_repository_leaves_the_others_alone(store):
    store.replace_repo_chunks(1, [chunk("1:meta:0", 1, text="one", kind="meta", n=0)], [[1.0, 0.0]], "s")
    store.replace_repo_chunks(2, [chunk("2:meta:0", 2, text="two", kind="meta", n=0)], [[0.0, 1.0]], "s")
    store.replace_repo_chunks(1, [], [], "s2")  # a repository that now has nothing to say
    assert store.count() == 1 and list(store.chunks(["1:meta:0", "2:meta:0"])) == ["2:meta:0"]
    assert store.get_repo(1)["sig"] == "s2"


def test_the_index_survives_reopening(tmp_path):
    first = Store(tmp_path / "kb", MODEL)
    first.upsert_repo(repo(1))
    first.replace_repo_chunks(1, [chunk("1:readme:1", text="hello world")], [[1.0, 0.0]], "s")
    first.close()
    again = Store(tmp_path / "kb", MODEL)
    assert again.count() == 1 and again.get_repo(1)["sig"] == "s" and again.repo_count() == 1
    assert again.search_dense([1.0, 0.0], 3) == ["1:readme:1"]
    assert again.search_fts('"hello"', 3) == ["1:readme:1"]


def test_keyword_search_ignores_accents_and_ranks_key_terms_higher(store):
    store.replace_repo_chunks(1, [chunk("1:meta:0", text="cloudflare pages", kind="meta", n=0), chunk("1:readme:1", text="something else", key=["cloudflare pages"])], [[1.0, 0.0], [0.0, 1.0]], "s")
    store.replace_repo_chunks(2, [chunk("2:readme:1", 2, text="perché è così facile")], [[0.5, 0.5]], "s")
    assert store.search_fts('"cloudflare"', 5) == ["1:readme:1", "1:meta:0"]  # a match in the key column weighs double
    assert store.search_fts('"perche"', 5) == ["2:readme:1"]
    assert store.search_fts("", 5) == []


def test_dense_search_returns_nearest_first_and_is_empty_on_an_empty_store(store):
    assert store.search_dense([1.0, 0.0], 5) == []
    store.replace_repo_chunks(1, [chunk("1:readme:1"), chunk("1:readme:2", n=2), chunk("1:readme:3", n=3)], [[1.0, 0.0], [0.0, 1.0], [0.7, 0.7]], "s")
    assert store.search_dense([0.9, 0.1], 5) == ["1:readme:1", "1:readme:3", "1:readme:2"]
    assert store.search_dense([0.9, 0.1], 2) == ["1:readme:1", "1:readme:3"]


def test_replace_takes_the_write_lock_before_it_reads_the_old_ids(store):
    # two ingests at once used to read the same old ids outside the write lock and left ghost keyword-index rows for good
    statements = []
    store.db.set_trace_callback(statements.append)
    store.replace_repo_chunks(1, [chunk("1:readme:1", text="a")], [[1.0, 0.0]], "s")
    store.db.set_trace_callback(None)
    assert statements[0].upper().startswith("BEGIN IMMEDIATE")


def test_a_store_is_bound_to_its_thread_unless_it_is_shared(tmp_path):
    import threading

    results = []

    def count(s):
        try:
            results.append(s.count())
        except Exception as e:  # noqa: BLE001
            results.append(type(e).__name__)

    for name, shared in (("own", False), ("shared", True)):
        s = Store(tmp_path / name, MODEL, shared=shared)
        t = threading.Thread(target=count, args=(s,))
        t.start()
        t.join()
    assert results == ["ProgrammingError", 0]


def test_one_vector_per_chunk(store):
    with pytest.raises(ValueError):
        store.replace_repo_chunks(1, [chunk("1:readme:1")], [], "s")


def test_a_failed_replace_keeps_the_old_chunks_vectors_and_signature(store):
    store.replace_repo_chunks(1, [chunk("1:readme:1", text="old text")], [[1.0, 0.0]], "old")
    with pytest.raises(Exception):
        store.replace_repo_chunks(1, [chunk("1:readme:1", text="new text")], [[1.0, 0.0, 0.0]], "new")  # wrong dimension
    assert store.get_repo(1)["sig"] == "old"  # so the next run re-ingests it
    assert store.chunks(["1:readme:1"])["1:readme:1"]["text"] == "old text"
    assert store.search_dense([1.0, 0.0], 5) == ["1:readme:1"]


def test_replace_needs_an_existing_repository(store):
    with pytest.raises(ValueError, match="unknown repository"):
        store.replace_repo_chunks(99, [], [], "s")


def test_upsert_inserts_then_updates_only_the_given_fields(store):
    store.upsert_repo({"repo_id": 1, "stars": 99, "topics": ["a", "b"]})
    r = store.get_repo(1)
    assert r["stars"] == 99 and r["topics"] == ["a", "b"] and r["full_name"] == "acme/widget" and r["readme_sha"] is None
    store.upsert_repo({"repo_id": 1, "stars": 100})
    assert store.get_repo(1)["topics"] == ["a", "b"] and store.get_repo(1)["stars"] == 100
    assert store.get_repo(404) is None


def test_upsert_refuses_unknown_columns_and_incomplete_new_rows(store):
    with pytest.raises(ValueError):
        store.upsert_repo({"repo_id": 1, "bogus": 1})
    with pytest.raises(sqlite3.IntegrityError):
        store.upsert_repo({"repo_id": 9, "stars": 1})
    assert store.repo_count() == 2


def test_a_repository_is_found_by_name_ignoring_case(store):
    assert store.repo_by_name("ACME/Widget")["repo_id"] == 1
    assert store.repo_by_name("acme/nothing") is None


def test_a_repository_that_changes_its_name_keeps_one_row(store):
    store.upsert_repo({"repo_id": 1, "full_name": "acme/renamed", "name": "renamed", "url": "https://github.com/acme/renamed"})
    assert store.repo_count() == 2 and store.repo_by_name("acme/renamed")["repo_id"] == 1 and store.repo_by_name("acme/widget") is None


def test_snapshots_are_one_row_per_day_and_period_newest_first(store):
    store.put_snapshot(1, "2026-10-06", "w", 3, 100, 10, "2026-10-06")
    store.put_snapshot(1, "2026-10-13", "w", 1, 150, 50, "2026-10-13")
    store.put_snapshot(1, "2026-10-13", "w", 2, 160, 60, "2026-10-14")  # the same day and period again: replaces
    assert [s["day"] for s in store.snapshots(1)] == ["2026-10-13", "2026-10-06"]
    assert store.snapshots(1)[0] == {"day": "2026-10-13", "period": "w", "rank": 2, "stars": 160, "gain": 60, "captured": "2026-10-14"}
    assert store.snapshots(2) == []


def test_cards_carry_the_latest_snapshot_and_a_readme_head_not_the_readme(store):
    store.upsert_repo({"repo_id": 1, "topics": ["x"], "readme": "R" * 5000, "image": "1.png", "last_trended": "2026-W42"})
    store.put_snapshot(1, "2026-10-06", "w", 3, 100, 10, "2026-10-06")
    store.put_snapshot(1, "2026-10-13", "w", 1, 150, 50, "2026-10-13")
    cards = {c["repo_id"]: c for c in store.list_cards()}
    c = cards[1]
    assert (c["weeks_trended"], c["week_gain"], c["rank"], c["topics"], c["image"]) == (2, 50, 1, ["x"], "1.png")
    assert len(c["readme_head"]) == 3000 and "readme" not in c and "sig" not in c
    assert (cards[2]["weeks_trended"], cards[2]["week_gain"], cards[2]["rank"]) == (0, None, None)
    assert [c["repo_id"] for c in store.list_cards(1)] == [1]


def test_repositories_without_a_readme_fetch_are_listed_for_repair(store):
    store.upsert_repo({"repo_id": 1, "readme_sha": ""})  # fetched, and the repository has no README: not repaired
    assert [r["repo_id"] for r in store.repos_without_readme(10)] == [2]
    assert store.repos_without_readme(0) == []
    store.upsert_repo({"repo_id": 2, "last_trended": "2026-W42"})
    assert store.repos_without_readme(10, "2026-W42") == []  # handled in this week's run: its README was just tried
    assert [r["repo_id"] for r in store.repos_without_readme(10, "2026-W43")] == [2]


def test_repo_chunks_come_back_in_order_and_can_be_filtered_by_kind(store):
    store.replace_repo_chunks(1, [chunk("1:readme:2", n=2), chunk("1:meta:0", kind="meta", n=0), chunk("1:readme:1", n=1)], [[1.0, 0.0]] * 3, "s")
    assert [c["id"] for c in store.repo_chunks(1)] == ["1:meta:0", "1:readme:1", "1:readme:2"]
    assert [c["id"] for c in store.repo_chunks(1, "readme")] == ["1:readme:1", "1:readme:2"]
    assert store.repo_chunks(2) == []


def test_a_database_from_before_versioning_is_refused(tmp_path):
    d = tmp_path / "kb"
    d.mkdir()
    db = sqlite3.connect(d / "kb.sqlite")
    db.execute("create table posts (post_id text)")  # the table of an index made before versioning
    db.commit()
    db.close()
    with pytest.raises(SchemaError, match="kb"):
        Store(d, MODEL)


def test_a_newer_schema_is_refused(tmp_path):
    s = Store(tmp_path / "kb", MODEL)
    s.db.execute(f"pragma user_version = {SCHEMA_VERSION + 1}")
    s.close()
    with pytest.raises(SchemaError):
        Store(tmp_path / "kb", MODEL)


def test_a_new_repository_is_tier_one_unless_said_otherwise(store):
    store.upsert_repo(repo(3, "acme/light", tier=0))
    assert (store.get_repo(1)["tier"], store.get_repo(3)["tier"]) == (1, 0)


def test_cards_count_distinct_days_and_weeks_and_keep_the_best_rank(store):
    for day, rank in [("2026-10-05", 9), ("2026-10-06", 3), ("2026-10-12", 7)]:  # Monday and Tuesday of one week, then the next Monday
        store.put_snapshot(1, day, "d", rank, 100, 10 + rank, day)
    c = {c["repo_id"]: c for c in store.list_cards()}[1]
    assert (c["days_trended"], c["weeks_trended"], c["best_rank"]) == (3, 2, 3)
    assert (c["gain"], c["gain_period"], c["rank"], c["week_gain"]) == (17, "d", 7, None)


def test_a_daily_and_a_weekly_snapshot_of_one_day_are_two_rows(store):
    store.put_snapshot(1, "2026-10-13", "d", 4, 100, 5, "2026-10-13")
    store.put_snapshot(1, "2026-10-13", "w", 2, 100, 50, "2026-10-13")
    assert [(s["period"], s["gain"]) for s in store.snapshots(1)] == [("w", 50), ("d", 5)]
    c = store.list_cards(1)[0]
    assert (c["week_gain"], c["gain"], c["gain_period"], c["days_trended"]) == (50, 50, "w", 1)
