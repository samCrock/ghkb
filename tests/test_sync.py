import json
from datetime import date

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

import sync  # noqa: E402
from helpers_gh import PNG, FakeGitHub, trending_page  # noqa: E402
from helpers_kb import HashEmbedder, repo  # noqa: E402

from ghkb.github import api_client, web_client  # noqa: E402
from ghkb.store import Store  # noqa: E402

W1, W2 = date(2026, 10, 13), date(2026, 10, 20)  # ISO weeks 2026-W42 and 2026-W43
README = "# Widget\n\nA widget & gadget toolkit that renders things.\n\n![logo](./assets/logo.png)\n\n## Usage\n\n" + "Call widget() to get a gadget. " * 12 + "\n"


@pytest.fixture
def gh():
    g = FakeGitHub()
    g.add_repo("acme/widget", 10, "A widget toolkit", "Rust", ["cli"], 500, README)
    g.add_repo("octo/skills", 11, "Skills for engineers", "Shell", [], 900, "# Skills\n\n" + "Plenty of useful skills here. " * 12)
    g.images["https://raw.githubusercontent.com/acme/widget/main/assets/logo.png"] = PNG
    g.page = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 50), ("octo/skills", "Skills for engineers", "Shell", 900, 40)])
    return g


@pytest.fixture
def root(tmp_path):
    return tmp_path


def run(root, gh, emb, today=W1, token="tok-123"):
    return sync.sync(root, web=web_client(gh.transport()), api=api_client(token, gh.transport()), embedder=emb, today=today)


def status(root):
    return json.loads((root / "status.json").read_text(encoding="utf-8"))


def store_of(root, emb):
    return Store(root / "kb", emb.model_name)


def test_the_iso_week_names_the_week_of_the_run():
    assert sync.iso_week(W1) == "2026-W42" and sync.iso_week(W2) == "2026-W43" and sync.iso_week(date(2027, 1, 1)) == "2026-W53"


def test_a_first_run_adds_every_repository_with_chunks_snapshots_and_an_image(root, gh):
    emb = HashEmbedder()
    assert run(root, gh, emb) == 0
    s = status(root)
    assert (s["state"], s["stage"], s["repos_new"], s["repos_updated"], s["repos_unchanged"], s["failed"], s["repos_total"]) == ("idle", None, 2, 0, 0, 0, 2)
    assert s["last_ok"] and s["finished"] and s["error"] is None and s["chunks_total"] > 2
    store = store_of(root, emb)
    widget = store.repo_by_name("acme/widget")
    assert (widget["stars"], widget["topics"], widget["readme_sha"], widget["last_trended"], widget["first_seen"]) == (500, ["cli"], "sha-10", "2026-W42", "2026-10-13")
    assert widget["image"] == "10.png" and widget["image_source"] == "readme" and (root / "images" / "10.png").read_bytes() == PNG
    assert store.snapshots(10) == [{"day": "2026-10-13", "period": "w", "rank": 1, "stars": 500, "gain": 50, "captured": "2026-10-13"}]
    assert store.repo_by_name("octo/skills")["image_source"] == "none"  # no image in the README and no social preview on this fake
    assert {c["kind"] for c in store.repo_chunks(10)} == {"meta", "readme"} and (root / "sync.log").is_file()


def test_the_same_week_again_changes_nothing_and_embeds_nothing(root, gh):
    emb = HashEmbedder()
    run(root, gh, emb)
    embedded = emb.embedded
    assert run(root, gh, emb) == 0
    s = status(root)
    assert (s["repos_new"], s["repos_updated"], s["repos_unchanged"]) == (0, 0, 2) and emb.embedded == embedded
    assert len(store_of(root, emb).snapshots(10)) == 1  # one row per day and period


def test_next_week_adds_a_snapshot_refreshes_the_numbers_and_reembeds_only_a_changed_readme(root, gh):
    emb = HashEmbedder()
    run(root, gh, emb)
    gh.repos["acme/widget"]["data"]["stargazers_count"] = 700
    gh.repos["octo/skills"]["readme"] = "# Skills\n\n" + "A completely different README about skills. " * 10
    gh.repos["octo/skills"]["sha"] = "sha-11-new"
    gh.page = trending_page([("octo/skills", "Skills for engineers", "Shell", 950, 60), ("acme/widget", "A widget toolkit", "Rust", 700, 30)])
    assert run(root, gh, emb, today=W2) == 0
    s = status(root)
    assert (s["repos_new"], s["repos_updated"], s["repos_unchanged"]) == (0, 1, 1)
    store = store_of(root, emb)
    assert store.get_repo(10)["stars"] == 700 and [x["day"] for x in store.snapshots(10)] == ["2026-10-20", "2026-10-13"]
    assert store.snapshots(11)[0]["rank"] == 1 and "completely different" in " ".join(c["text"] for c in store.repo_chunks(11))


def test_a_repository_missing_from_this_weeks_page_is_left_alone(root, gh):
    emb = HashEmbedder()
    run(root, gh, emb)
    gh.page = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 50)])
    assert run(root, gh, emb, today=W2) == 0
    store = store_of(root, emb)
    assert store.repo_count() == 2 and store.get_repo(11)["last_trended"] == "2026-W42" and store.repo_chunks(11)


def test_a_repository_renamed_on_github_keeps_one_row(root, gh):
    emb = HashEmbedder()
    run(root, gh, emb)
    gh.add_repo("acme/renamed", 10, "A widget toolkit", "Rust", ["cli"], 520, README)  # same id, new name
    gh.page = trending_page([("acme/renamed", "A widget toolkit", "Rust", 520, 20)])
    assert run(root, gh, emb, today=W2) == 0
    store = store_of(root, emb)
    assert store.repo_count() == 2 and store.get_repo(10)["full_name"] == "acme/renamed" and store.repo_by_name("acme/widget") is None
    assert "acme/renamed" in store.chunks(["10:meta:0"])["10:meta:0"]["text"] and len(store.snapshots(10)) == 2


def test_a_page_that_does_not_parse_stops_before_the_database_is_touched(root, gh):
    gh.page = "<html><body>maintenance</body></html>"
    assert run(root, gh, HashEmbedder()) == 2
    s = status(root)
    assert s["state"] == "source_broken" and "trending page" in s["error"] and s["finished"] and s["last_ok"] is None
    assert not (root / "kb").exists() and not (root / "images").exists()


def test_a_page_with_one_unreadable_article_also_stops_the_run(root, gh):
    gh.page = gh.page.replace("50 stars this week", "")
    assert run(root, gh, HashEmbedder()) == 2 and not (root / "kb").exists()


def test_the_rate_limit_stops_the_run_keeps_what_was_stored_and_says_when_it_resets(root, gh):
    gh.limit_after = 2  # repository 1: details and README; the limit hits on repository 2
    emb = HashEmbedder()
    assert run(root, gh, emb) == 4
    s = status(root)
    assert s["state"] == "rate_limited" and "2026-10-13T14:00:00+00:00" in s["error"] and s["last_ok"] is None
    store = store_of(root, emb)
    assert store.repo_count() == 1 and store.get_repo(10)["sig"] and store.repo_chunks(10)


def test_one_failing_repository_does_not_stop_the_others_and_is_repaired_later(root, gh):
    gh.fail["/repos/octo/skills/readme"] = 500
    emb = HashEmbedder()
    assert run(root, gh, emb) == 1
    s = status(root)
    assert (s["state"], s["failed"], s["repos_new"]) == ("failed", 1, 1) and "1 repositories failed" in s["error"] and s["last_ok"] is None
    store = store_of(root, emb)
    assert store.get_repo(10)["sig"] and store.get_repo(11)["readme_sha"] is None and store.repo_chunks(11) == []  # known, but not searchable yet
    del gh.fail["/repos/octo/skills/readme"]
    gh.page = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 50)])  # the broken one does not trend this week...
    assert run(root, gh, emb, today=W2) == 0  # ...and the repair pass still fixes it
    store = store_of(root, emb)
    assert status(root)["repos_updated"] == 1 and store.get_repo(11)["readme_sha"] == "sha-11" and store.repo_chunks(11, "readme")


def test_a_repository_without_a_readme_is_indexed_by_its_metadata_and_not_retried(root, gh):
    gh.add_repo("plain/bare", 12, "Bare repository", None, [], 50, None)
    gh.page = trending_page([("plain/bare", "Bare repository", None, 50, 5)])
    emb = HashEmbedder()
    assert run(root, gh, emb) == 0
    store = store_of(root, emb)
    assert store.get_repo(12)["readme_sha"] == "" and [c["kind"] for c in store.repo_chunks(12)] == ["meta"] and store.repos_without_readme(10) == []
    calls = gh.api_calls
    run(root, gh, emb, today=W2)
    assert gh.api_calls - calls == 3  # details and README again for the trending one, the search, nothing for repair


def test_a_hostile_name_on_the_page_is_failed_without_any_request_for_it(root, gh):
    gh.page = trending_page([("../..", "x", None, 1, 1), ("acme/widget", "A widget toolkit", "Rust", 500, 50)])
    emb = HashEmbedder()
    assert run(root, gh, emb) == 1
    assert status(root)["failed"] == 1 and status(root)["repos_new"] == 1 and store_of(root, emb).repo_count() == 1
    assert gh.api_calls == 3  # only widget's details and README (and the search) were ever asked for


def test_readme_images_outside_github_are_never_requested(root, gh):
    gh.repos["acme/widget"]["readme"] = '# W\n\n![a](http://127.0.0.1:8080/x.png) ![b](https://evil.example/x.png) <img src="https://localhost/y.png">\n' + "text " * 100
    gh.page = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 50)])
    run(root, gh, HashEmbedder())
    assert {h for h, _ in gh.seen} <= {"github.com", "api.github.com", "opengraph.githubassets.com"}


def test_the_token_goes_to_the_api_host_only_and_is_written_nowhere(root, gh):
    run(root, gh, HashEmbedder(), token="tok-SECRET-123")
    assert {h for h, auth in gh.seen if auth} == {"api.github.com"} and all(auth == "Bearer tok-SECRET-123" for h, auth in gh.seen if auth)
    for f in root.rglob("*"):
        if f.is_file() and f.suffix in (".json", ".log"):
            assert "tok-SECRET-123" not in f.read_text(encoding="utf-8", errors="ignore"), f


def test_a_second_sync_at_the_same_time_is_refused(root, gh):
    with sync.locked(root / "sync.lock"):
        assert run(root, gh, HashEmbedder()) == 3
    assert not (root / "status.json").exists()


def test_the_status_keeps_the_last_good_run_across_a_failed_one(root, gh):
    emb = HashEmbedder()
    run(root, gh, emb)
    ok = status(root)["last_ok"]
    gh.page = "<html></html>"
    run(root, gh, emb, today=W2)
    s = status(root)
    assert s["state"] == "source_broken" and s["last_ok"] == ok and s["repos_total"] == 2 and s["chunks_total"] > 0


def test_every_repository_failing_leaves_a_readable_failed_status_not_a_stale_running_one(root, gh):
    class Boom(HashEmbedder):
        def embed_passages(self, texts):
            raise RuntimeError("model missing")

    assert run(root, gh, Boom()) == 1
    s = status(root)
    assert s["state"] == "failed" and s["stage"] is None and s["failed"] == 2


def test_a_dry_run_lists_what_would_happen_and_writes_nothing(root, gh):
    emb = HashEmbedder()
    run(root, gh, emb)
    gh.add_repo("new/thing", 13, "Brand new", "Go", [], 10, "# T\n" + "x" * 300)
    gh.page = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 50), ("new/thing", "Brand new", "Go", 10, 7)])
    before = sorted(p.name for p in root.rglob("*") if p.is_file())
    lines = []
    assert sync.dry_run(root, web=web_client(gh.transport()), api=api_client(None, gh.transport()), out=lines.append) == 0
    assert any(line.startswith("known") and "acme/widget" in line for line in lines) and any(line.startswith("new") and "new/thing" in line for line in lines)
    assert sorted(p.name for p in root.rglob("*") if p.is_file()) == before  # no status, no log, no database change


def test_a_dry_run_on_an_empty_folder_creates_nothing(tmp_path, gh):
    lines = []
    assert sync.dry_run(tmp_path, web=web_client(gh.transport()), api=api_client(None, gh.transport()), out=lines.append) == 0
    assert len(lines) == 2 and all(line.startswith("new") for line in lines) and list(tmp_path.iterdir()) == []


def test_a_dry_run_reports_a_broken_page_and_a_rate_limit_with_the_same_exit_codes(tmp_path, gh):
    gh.page = "<html></html>"
    lines = []
    assert sync.dry_run(tmp_path, web=web_client(gh.transport()), api=api_client(None, gh.transport()), out=lines.append) == 2 and "unreadable" in lines[0]
    gh.page = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 50)])
    gh.limit_after = 0
    assert sync.dry_run(tmp_path, web=web_client(gh.transport()), api=api_client(None, gh.transport()), out=lines.append) == 4


def test_an_image_that_blows_up_does_not_keep_a_repository_out_of_search(root, gh, monkeypatch):
    def boom(*args, **kwargs):
        raise PermissionError("file in use")

    monkeypatch.setattr(sync, "pick_image", boom)
    emb = HashEmbedder()
    assert run(root, gh, emb) == 0
    store = store_of(root, emb)
    assert store.repo_chunks(10, "readme") and store.get_repo(10)["image"] is None and status(root)["failed"] == 0
    assert store.get_repo(10)["image_source"] is None  # not "none": that would mean "no image, never retry"


def test_a_repository_whose_ingest_failed_is_indexed_by_a_later_run_even_if_it_does_not_trend(root, gh):
    class Boom(HashEmbedder):
        def embed_passages(self, texts):
            raise RuntimeError("model missing")

    assert run(root, gh, Boom()) == 1
    gh.page = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 50)])  # skills does not trend this week
    emb = HashEmbedder()
    assert run(root, gh, emb, today=W2) == 0
    store = store_of(root, emb)
    assert store.repo_chunks(11) and status(root)["state"] == "idle" and status(root)["failed"] == 0


def test_a_light_repository_that_trends_this_week_becomes_tier_one_and_gets_its_readme(root, gh):
    emb = HashEmbedder()
    light = Store(root / "kb", emb.model_name)
    light.upsert_repo(repo(10, "acme/widget", tier=0))
    light.close()
    assert run(root, gh, emb) == 0
    widget = store_of(root, emb).get_repo(10)
    assert widget["tier"] == 1 and widget["readme_sha"] == "sha-10"


def test_a_new_repository_found_by_search_joins_when_its_stars_climb_fast_enough(root, gh):
    from datetime import timedelta

    from helpers_gh import history_weeks

    gh.add_repo("fast/riser", 20, "Rose in a day", "Java", [], 1200, "# Riser\n\n" + "It rose very fast indeed. " * 12, forks=140)
    gh.add_repo("slow/mover", 21, "Barely moves", "Go", [], 250, "# Mover\n\n" + "It hardly moves at all. " * 12, forks=10)
    gh.search = ["fast/riser", "slow/mover", "acme/widget"]  # acme/widget is on the trending page already
    gh.history = {"fast/riser": history_weeks({W1: 686, W1 - timedelta(1): 507}),
                  "slow/mover": history_weeks({W1: 5, W1 - timedelta(3): 30})}
    emb = HashEmbedder()
    assert run(root, gh, emb) == 0
    assert gh.queries == [f"created:>={(W1 - timedelta(14)).isoformat()} stars:>=200"]
    s = status(root)
    assert (s["repos_new"], s["repos_total"]) == (3, 3)
    store = store_of(root, emb)
    riser = store.repo_by_name("fast/riser")
    assert (riser["tier"], riser["last_trended"], riser["first_seen"]) == (1, "2026-W42", "2026-10-13") and store.repo_chunks(20)
    assert store.snapshots(20) == [{"day": "2026-10-13", "period": "d", "rank": None, "stars": 1200, "gain": 686, "captured": "2026-10-13"}]
    assert store.repo_by_name("slow/mover") is None
    assert len(store.snapshots(10)) == 1  # the trending repository was not processed twice


def test_a_weekly_climb_alone_is_enough_to_join(root, gh):
    from datetime import timedelta

    from helpers_gh import history_weeks

    gh.add_repo("steady/climber", 22, "Climbs all week", "Rust", [], 900, "# Climber\n\n" + "It climbs every single day. " * 12, forks=30)
    gh.search = ["steady/climber"]
    gh.history = {"steady/climber": history_weeks({W1 - timedelta(d): 90 for d in range(7)})}  # 90 a day, 630 a week
    emb = HashEmbedder()
    assert run(root, gh, emb) == 0
    assert store_of(root, emb).snapshots(22)[0]["gain"] == 90


def test_a_broken_search_counts_as_a_failure_but_keeps_the_trending_repositories(root, gh):
    gh.fail["/search/repositories"] = 503
    emb = HashEmbedder()
    assert run(root, gh, emb) == 1
    s = status(root)
    assert s["state"] == "failed" and s["failed"] == 1 and s["repos_new"] == 2
    assert "search failed" in (root / "sync.log").read_text(encoding="utf-8")


def test_star_farms_are_dropped_before_their_history_is_asked_for(root, gh):
    from helpers_gh import history_weeks

    gh.add_repo("farm/no-forks", 30, "Cracked app", None, [], 252, "# Download\n\n" + "Free full version download. " * 12, forks=0)
    gh.add_repo("farm/empty", 31, "Cracked app", None, [], 252, "# Download\n\n" + "Free full version download. " * 12, forks=40)
    gh.search, gh.search_meta = ["farm/no-forks", "farm/empty"], {"farm/empty": {"size": 1}}
    gh.history = {n: history_weeks({W1: 252}) for n in gh.search}
    calls, real = [], gh._api
    gh._api = lambda path, request: calls.append(path) or real(path, request)
    emb = HashEmbedder()
    assert run(root, gh, emb) == 0
    assert store_of(root, emb).repo_count() == 2 and not [c for c in calls if c.endswith("/stargazers/history")]
