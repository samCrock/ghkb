import json
from datetime import date

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

import backfill  # noqa: E402
import sync  # noqa: E402
from helpers_gh import FakeGitHub, trending_page  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402
from helpers_wb import FakeWayback  # noqa: E402

from ghkb.github import api_client, web_client  # noqa: E402
from ghkb.store import Store, iso_week  # noqa: E402
from ghkb.wayback import wayback_client  # noqa: E402

TODAY = date(2026, 9, 3)
D1, D2 = "20260901120000", "20260902120000"
README = "# Widget\n\nA widget toolkit that renders things.\n\n## Usage\n\n" + "Call widget() to get a gadget. " * 12 + "\n"


@pytest.fixture
def gh():
    g = FakeGitHub()
    g.add_repo("acme/widget", 10, "A widget toolkit", "Rust", ["cli"], 500, README)
    g.add_repo("octo/skills", 11, "Skills for engineers", "Shell", [], 900, "# Skills\n\n" + "Plenty of useful skills here. " * 12)
    return g


@pytest.fixture
def wb():
    w = FakeWayback()
    w.captures[D1] = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 30), ("octo/skills", "Skills for engineers", "Shell", 900, 20)], phrase="today")
    w.captures[D2] = trending_page([("acme/widget", "A widget toolkit", "Rust", 520, 25)], phrase="today")
    return w


@pytest.fixture
def root(tmp_path):
    return tmp_path


@pytest.fixture(autouse=True)
def only_two_days_make_tier_one(monkeypatch):
    monkeypatch.setattr(backfill, "TIER_MIN_DAYS", 2)  # pinned here, so the tests do not move when the production thresholds are tuned
    monkeypatch.setattr(backfill, "TIER_MAX_RANK", 0)  # rank alone never promotes: only two days on the page do


def run(root, gh, wb, emb, **kw):
    return backfill.backfill(root, web=web_client(gh.transport()), wayback=wayback_client(wb.transport()), api=api_client("tok", gh.transport()),
                             embedder=emb, today=TODAY, delay=0, sleep=lambda s: None, **kw)


def status(root):
    return json.loads((root / "status.json").read_text(encoding="utf-8"))


def test_a_first_run_stores_history_for_every_repository_and_indexes_by_tier(root, gh, wb):
    emb = HashEmbedder()
    assert run(root, gh, wb, emb) == 0
    store = Store(root / "kb", emb.model_name)
    widget, skills = store.get_repo(10), store.get_repo(11)
    assert (widget["tier"], skills["tier"]) == (1, 0)
    assert widget["readme_sha"] == "sha-10" and skills["readme_sha"] is None  # a light repository's README is never fetched
    assert {c["kind"] for c in store.repo_chunks(10)} == {"meta", "readme"} and {c["kind"] for c in store.repo_chunks(11)} == {"meta"}
    assert [(s["day"], s["period"], s["rank"], s["gain"], s["stars"]) for s in store.snapshots(10)] == [
        ("2026-09-02", "d", 1, 25, 520), ("2026-09-01", "d", 1, 30, 500)]
    assert widget["first_seen"] == "2026-09-01" and widget["last_trended"] == iso_week(date(2026, 9, 2))
    assert store.day_status() == {"2026-09-01": "ok", "2026-09-02": "ok"} and store.unresolved_names() == []
    s = status(root)
    assert s["state"] == "idle" and s["stage"] is None and s["repos_total"] == 2 and s["last_ok"] and s["failed"] == 0


def test_a_second_run_asks_the_archive_for_its_index_only_and_embeds_nothing(root, gh, wb):
    emb = HashEmbedder()
    run(root, gh, wb, emb)
    embedded, calls, asked = emb.embedded, gh.api_calls, len(wb.requests)
    assert run(root, gh, wb, emb) == 0
    assert emb.embedded == embedded and gh.api_calls == calls and len(wb.requests) == asked + 1  # the index, and no page


def test_a_limit_reads_the_newest_days_first_and_a_later_run_promotes_what_it_now_sees_twice(root, gh, wb):
    emb = HashEmbedder()
    assert run(root, gh, wb, emb, limit=1) == 0
    store = Store(root / "kb", emb.model_name)
    assert store.day_status() == {"2026-09-02": "ok"} and store.get_repo(10)["tier"] == 0 and store.get_repo(10)["readme_sha"] is None
    store.close()
    assert run(root, gh, wb, emb, limit=1) == 0
    widget = Store(root / "kb", emb.model_name).get_repo(10)
    assert widget["tier"] == 1 and widget["readme_sha"] == "sha-10"


def test_a_page_that_is_not_the_trending_page_is_a_bad_day_and_stores_nothing(root, gh, wb):
    wb.captures[D1] = "<html><body>maintenance</body></html>"
    emb = HashEmbedder()
    assert run(root, gh, wb, emb) == 0
    store = Store(root / "kb", emb.model_name)
    assert store.day_status() == {"2026-09-01": "bad", "2026-09-02": "ok"} and store.get_repo(11) is None


def test_a_page_that_cannot_be_fetched_is_left_for_the_next_run(root, gh, wb):
    wb.fail[D1] = 503
    emb = HashEmbedder()
    assert run(root, gh, wb, emb) == 1
    assert Store(root / "kb", emb.model_name).day_status() == {"2026-09-02": "ok"} and status(root)["state"] == "failed"
    wb.fail.clear()
    assert run(root, gh, wb, emb) == 0
    assert Store(root / "kb", emb.model_name).day_status() == {"2026-09-01": "ok", "2026-09-02": "ok"}


def test_names_that_no_longer_exist_are_dropped_and_a_renamed_repository_keeps_one_row(root, gh, wb):
    gh.add_repo("acme/old", 10, "A widget toolkit", "Rust", ["cli"], 500, README)
    gh.add_repo("acme/new", 10, "A widget toolkit", "Rust", ["cli"], 520, README)  # same id, other name
    wb.captures[D1] = trending_page([("acme/old", "w", "Rust", 500, 30), ("ghost/gone", "x", None, 5, 1), ("bad name/x", "x", None, 5, 1)], phrase="today")
    wb.captures[D2] = trending_page([("acme/new", "w", "Rust", 520, 25)], phrase="today")
    emb = HashEmbedder()
    assert run(root, gh, wb, emb) == 0
    store = Store(root / "kb", emb.model_name)
    assert store.repo_count() == 1 and store.get_repo(10)["tier"] == 1 and store.unresolved_names() == []
    assert [s["day"] for s in store.snapshots(10)] == ["2026-09-02", "2026-09-01"]


def test_the_rate_limit_stops_the_run_and_the_next_run_resumes(root, gh, wb):
    emb = HashEmbedder()
    gh.limit_after = 1
    assert run(root, gh, wb, emb) == 4
    assert status(root)["state"] == "rate_limited" and status(root)["last_ok"] is None
    store = Store(root / "kb", emb.model_name)
    assert store.day_status() and store.unresolved_names()  # the pages are kept, the names wait
    store.close()
    gh.limit_after = None
    assert run(root, gh, wb, emb) == 0
    assert Store(root / "kb", emb.model_name).repo_count() == 2


def test_without_a_token_it_refuses_to_start(root, monkeypatch, capsys):
    monkeypatch.setattr(backfill, "find_token", lambda: None)
    assert backfill.backfill(root, embedder=HashEmbedder(), today=TODAY) == 1
    assert "GitHub token" in capsys.readouterr().err and not (root / "kb").exists()


def test_a_running_sync_blocks_the_backfill(root, gh, wb):
    with sync.locked(root / "sync.lock"):
        assert run(root, gh, wb, HashEmbedder()) == 3


def test_dry_run_counts_the_archived_days_and_writes_nothing(root, wb):
    out = []
    assert backfill.dry_run(root, wayback=wayback_client(wb.transport()), today=TODAY, out=out.append) == 0
    assert any("2 days archived" in line for line in out) and not (root / "kb").exists() and not (root / "status.json").exists()
