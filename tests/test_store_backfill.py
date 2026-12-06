from datetime import date

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from helpers_kb import repo  # noqa: E402

from ghkb.store import Store, iso_week  # noqa: E402


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "kb", "intfloat/multilingual-e5-base")


def raw(rank, name, gain=10, stars=100):
    return {"rank": rank, "full_name": name, "gain": gain, "stars": stars, "description": "d", "language": "Rust"}


def test_a_day_is_stored_with_its_status_and_a_second_write_replaces_it(store):
    store.put_trend_day("2026-09-01", [raw(1, "acme/a"), raw(2, "acme/b")], "ok")
    store.put_trend_day("2026-09-01", [raw(1, "acme/a")], "ok")
    assert store.day_status() == {"2026-09-01": "ok"} and store.unresolved_names() == ["acme/a"]
    store.put_trend_day("2026-09-02", [], "bad", "no repositories parsed")
    assert store.day_status() == {"2026-09-01": "ok", "2026-09-02": "bad"}


def test_unresolved_names_ignore_case_and_come_back_sorted(store):
    store.put_trend_day("2026-09-01", [raw(1, "Acme/Widget"), raw(2, "octo/skills")], "ok")
    store.put_trend_day("2026-09-02", [raw(1, "acme/widget")], "ok")
    assert store.unresolved_names() == ["Acme/Widget", "octo/skills"]


def test_adopting_a_name_turns_its_rows_into_daily_snapshots_and_dates_the_repository(store):
    store.upsert_repo(repo(1, "acme/widget", first_seen="2026-09-10", tier=0))
    store.put_trend_day("2026-09-01", [raw(3, "acme/widget", 30, 500)], "ok")
    store.put_trend_day("2026-09-02", [raw(1, "Acme/Widget", 25, 520)], "ok")
    assert store.adopt_raw("acme/widget", 1) == 2
    assert store.unresolved_names() == []
    assert [(s["day"], s["period"], s["rank"], s["gain"], s["stars"]) for s in store.snapshots(1)] == [
        ("2026-09-02", "d", 1, 25, 520), ("2026-09-01", "d", 3, 30, 500)]
    r = store.get_repo(1)
    assert r["first_seen"] == "2026-09-01" and r["last_trended"] == iso_week(date(2026, 9, 2))


def test_adopting_old_days_never_moves_last_trended_back(store):
    store.upsert_repo(repo(1, "acme/widget", last_trended="2026-W42"))
    store.put_trend_day("2025-01-06", [raw(1, "acme/widget")], "ok")
    store.adopt_raw("acme/widget", 1)
    assert store.get_repo(1)["last_trended"] == "2026-W42" and store.get_repo(1)["first_seen"] == "2025-01-06"


def test_two_names_of_one_repository_merge_into_one_history_with_the_better_rank(store):
    store.upsert_repo(repo(1, "acme/new"))
    store.put_trend_day("2026-09-01", [raw(5, "acme/old", 10, 90)], "ok")
    store.adopt_raw("acme/old", 1)
    store.put_trend_day("2026-09-01", [raw(2, "acme/new", 20, 95)], "ok")  # the same day, under the new name
    store.put_trend_day("2026-09-02", [raw(1, "acme/new", 40, 100)], "ok")
    store.adopt_raw("acme/new", 1)
    assert [(s["day"], s["rank"], s["gain"], s["stars"]) for s in store.snapshots(1)] == [("2026-09-02", 1, 40, 100), ("2026-09-01", 2, 20, 95)]


def test_dropping_a_name_removes_its_rows_only(store):
    store.put_trend_day("2026-09-01", [raw(1, "ghost/gone"), raw(2, "acme/a")], "ok")
    store.drop_raw("Ghost/Gone")
    assert store.unresolved_names() == ["acme/a"]


def test_promotion_follows_days_rank_and_weekly_lists_and_never_demotes(store):
    for i, name in enumerate(["a/two", "a/top", "a/low", "a/week", "a/kept"], 1):
        store.upsert_repo(repo(i, name, tier=0))
    for day in ("2026-09-01", "2026-09-02"):
        store.put_snapshot(1, day, "d", 20, 1, 1, day)                    # two days, a low rank
    store.put_snapshot(2, "2026-09-01", "d", 10, 1, 1, "2026-09-01")      # one day, rank at the limit
    store.put_snapshot(3, "2026-09-01", "d", 11, 1, 1, "2026-09-01")      # one day, one past it
    store.put_snapshot(4, "2026-09-01", "w", 30, 1, 1, "2026-09-01")      # on a weekly list
    store.upsert_repo({"repo_id": 5, "tier": 1})                          # already tier 1, no snapshots
    assert store.promote_tiers(min_days=2, max_rank=10) == 3
    assert {r["repo_id"]: r["tier"] for r in store.all_repos()} == {1: 1, 2: 1, 3: 0, 4: 1, 5: 1}
    assert store.promote_tiers(2, 10) == 0


def test_the_readme_repair_list_skips_light_repositories(store):
    store.upsert_repo(repo(1, "a/full", tier=1))
    store.upsert_repo(repo(2, "a/light", tier=0))
    assert [r["repo_id"] for r in store.repos_without_readme(10)] == [1]


def test_repositories_without_chunks_are_listed_for_indexing(store):
    store.upsert_repo(repo(1, "a/x"))
    store.upsert_repo(repo(2, "a/y", sig="s"))
    assert [r["repo_id"] for r in store.repos_to_index()] == [1]
