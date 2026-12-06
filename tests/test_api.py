import json
import threading
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from corpus import fill  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402

from ghkb.answer import SYSTEM_PROMPT  # noqa: E402
from ghkb.api import create_app  # noqa: E402
from ghkb.claude_cli import ClaudeError  # noqa: E402
from ghkb.store import Store  # noqa: E402

BASE = "http://127.0.0.1:8765"


class FakeAsk:
    """Stands in for ask_claude: records calls, can be slow, gated, or failing."""

    def __init__(self):
        self.text, self.model, self.delay, self.error, self.gate = "Neon is a database [1]. Invented [9].", "claude-haiku-5-5", 0.0, None, None
        self.calls, self.active, self.peak = [], 0, 0
        self.lock = threading.Lock()

    def __call__(self, prompt, system, model, cancel=None):
        self.cancel = cancel
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.calls.append((prompt, system, model))
        try:
            if self.gate:
                self.gate.wait(10)
            time.sleep(self.delay)
            if self.error:
                raise self.error
            return {"text": self.text, "model": self.model}
        finally:
            with self.lock:
                self.active -= 1


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "repo"
    (root / "images").mkdir(parents=True)
    (root / "images" / "1.png").write_bytes(b"x" * 2000)
    (root / "viewer.html").write_text("<html>viewer</html>", encoding="utf-8")
    emb = HashEmbedder()
    store = Store(tmp_path / "store", emb.model_name, shared=True)
    fill(store, emb)
    ask, problems = FakeAsk(), []
    app = create_app(root, store, emb, ask, isolation=lambda: list(problems))
    return SimpleNamespace(root=root, app=app, client=TestClient(app, base_url=BASE), ask=ask, problems=problems, tmp=tmp_path, emb=emb, store=store)


def post(env, **body):
    return env.client.post("/api/ask", json={"question": "neon postgres", **body})


def events(response):
    return [json.loads(line) for line in response.text.splitlines() if line]


# --- what is served -------------------------------------------------------------------------------------------------

def test_the_viewer_and_its_media_are_served_with_range_support(env):
    r = env.client.get("/")
    assert r.status_code == 200 and "viewer" in r.text and r.headers["content-type"].startswith("text/html")
    r = env.client.get("/images/1.png", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.headers["content-range"] == "bytes 10-19/2000" and len(r.content) == 10


def test_the_repositories_page_is_the_viewer_at_its_own_address(env):
    r = env.client.get("/repos")
    assert r.status_code == 200 and r.text == env.client.get("/").text


def test_every_response_says_another_site_may_not_embed_it(env):
    # without this a foreign page could load saved media as <img>/<video> and learn which posts were saved
    for path in ("/api/status", "/images/1.png", "/images/nope", "/images/C:%5Cx"):
        assert env.client.get(path).headers.get("cross-origin-resource-policy") == "same-origin", path
    r = env.client.get("/images/1.png", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.headers["cross-origin-resource-policy"] == "same-origin"


def test_a_missing_viewer_says_how_to_build_it(env):
    (env.root / "viewer.html").unlink()
    r = env.client.get("/")
    assert r.status_code == 404 and "viewer.html" in r.json()["detail"]


@pytest.mark.parametrize("path", [
    "/cookies.txt", "/status.json", "/sync.log", "/kb/kb.sqlite", "/.git/config", "/viewer.template.html", "/posts.json",
    "/images/../cookies.txt", "/images/%2e%2e/cookies.txt", "/images/sub", "/docs", "/redoc", "/openapi.json",
    "/images/%5C%5Cevil%5Cx", "/images/C:%5Cx", "/images/..%5Ccookies.txt", "/images/a/x.txt%00",
])
def test_nothing_but_the_viewer_and_images_is_reachable(env, path):
    for name in ("cookies.txt", "status.json", "sync.log", "posts.json", "viewer.template.html"):
        (env.root / name).write_text("secret", encoding="utf-8")
    (env.root / "images" / "sub").mkdir(exist_ok=True)
    (env.root / "kb").mkdir(exist_ok=True)
    (env.root / "kb" / "kb.sqlite").write_text("secret", encoding="utf-8")
    r = env.client.get(path)
    assert r.status_code == 404 and "secret" not in r.text


# --- who may talk to the server -------------------------------------------------------------------------------------

def test_a_foreign_host_header_is_refused_so_dns_rebinding_gets_nowhere(env):
    assert env.client.get("/api/status", headers={"Host": "evil.example"}).status_code == 400
    assert env.client.get("/api/status", headers={"Host": "evil.example:8765"}).status_code == 400
    assert env.client.get("/api/status", headers={"Host": "localhost:8765"}).status_code == 200


def test_a_post_from_another_origin_is_refused_before_anything_runs(env):
    body = {"question": "neon"}
    assert env.client.post("/api/ask", json=body, headers={"Origin": "http://evil.example"}).status_code == 403
    assert env.client.post("/api/ask", json=body, headers={"Origin": "http://evil.example:8765"}).status_code == 403
    assert not env.ask.calls
    assert env.client.post("/api/ask", json=body, headers={"Origin": BASE}).status_code == 200


def test_a_json_body_sent_as_plain_text_is_refused(env):
    r = env.client.post("/api/ask", content='{"question": "neon"}', headers={"Content-Type": "text/plain"})
    assert r.status_code == 422 and not env.ask.calls


def test_no_cors_headers_are_ever_set(env):
    r = env.client.get("/api/status", headers={"Origin": "http://evil.example"})
    assert r.status_code == 200 and not [h for h in r.headers if h.lower().startswith("access-control")]


# --- status and search ----------------------------------------------------------------------------------------------

def test_status_is_the_file_or_never(env):
    assert env.client.get("/api/status").json() == {"state": "never"}
    (env.root / "status.json").write_text('{"state": "idle", "posts_total": 61}', encoding="utf-8")
    assert env.client.get("/api/status").json() == {"state": "idle", "posts_total": 61}
    (env.root / "status.json").write_bytes(b'\xef\xbb\xbf{"state": "failed"}')  # saved by an editor that adds a BOM
    assert env.client.get("/api/status").json() == {"state": "failed"}
    (env.root / "status.json").write_text("{not json", encoding="utf-8")
    assert env.client.get("/api/status").json() == {"state": "never"}


def test_search_returns_numbered_sources(env):
    r = env.client.get("/api/search", params={"q": "clerk sign in components", "k": 3})
    results = r.json()["results"]
    assert r.status_code == 200 and 1 <= len(results) <= 3 and results[0]["full_name"] == "clerk/javascript"
    assert [x["n"] for x in results] == list(range(1, len(results) + 1))
    assert set(results[0]) == {"n", "repo_id", "full_name", "url", "kind", "section", "part", "text", "first_trended", "days_trended"}


@pytest.mark.parametrize("params", [{"q": ""}, {"q": "x" * 501}, {"q": "x", "k": 0}, {"q": "x", "k": 21}, {"q": "x", "k": "many"}, {}])
def test_search_validates_its_parameters(env, params):
    assert env.client.get("/api/search", params=params).status_code == 422


def test_search_survives_syntax_heavy_questions(env):
    for q in ['"AND" NOT *', "C++ vs C#", "NEAR(a b)", "(unbalanced"]:
        assert env.client.get("/api/search", params={"q": q}).status_code == 200


# --- ask ------------------------------------------------------------------------------------------------------------

def test_an_answer_is_cleaned_cited_and_attributed(env):
    r = post(env)
    body = r.json()
    assert r.status_code == 200 and body["answer"] == "Neon is a database [1]. Invented." and body["cited"] == [1]
    assert body["model"] == "claude-haiku-5-5" and body["note"] is None
    assert len(body["sources"]) >= 2 and [s["n"] for s in body["sources"]] == list(range(1, len(body["sources"]) + 1))
    prompt, system, model = env.ask.calls[0]
    assert system == SYSTEM_PROMPT and model == "haiku" and "Question: neon postgres" in prompt and "[1] neondatabase/neon" in prompt


def test_an_answer_carries_one_card_per_cited_repository(env):
    body = post(env).json()
    by_n = {s["n"]: s for s in body["sources"]}
    wanted = list(dict.fromkeys(by_n[n]["repo_id"] for n in body["cited"]))
    assert [r["id"] for r in body["repos"]] == wanted and body["repos"][0]["full_name"] == "neondatabase/neon"
    assert {"id", "full_name", "owner", "name", "description", "language", "stars", "image"} <= set(body["repos"][0])


def test_the_fallback_without_an_answer_shows_a_card_for_every_matching_repository(env):
    env.ask.error = ClaudeError("claude did not answer within 60 s")
    body = post(env).json()
    assert body["answer"] is None and {r["id"] for r in body["repos"]} == {s["repo_id"] for s in body["sources"]}
    assert len(body["repos"]) == len({r["id"] for r in body["repos"]})


def test_no_match_means_no_cards(env):
    body = post(env, lang="Cobol").json()
    assert body["repos"] == []


def test_an_oversized_citation_bracket_in_the_reply_is_not_a_500(env):
    huge = "[" + "9" * 5000 + "]"
    env.ask.text = f"Neon is a database [1] {huge}."
    r = post(env)
    assert r.status_code == 200 and r.json()["answer"] == f"Neon is a database [1] {huge}." and r.json()["cited"] == [1]


def test_only_the_last_three_turns_are_sent(env):
    post(env, history=[{"q": f"q{i}", "a": f"a{i}"} for i in range(5)])
    prompt = env.ask.calls[0][0]
    assert "Q: q1" not in prompt and "Q: q2" in prompt and "Q: q4" in prompt


def test_the_model_must_be_one_of_the_three_aliases(env):
    for bad in ("gpt-4", "", "--tools", "Haiku"):  # a missing or null model is the default one
        assert post(env, model=bad).status_code == 422
    assert not env.ask.calls
    assert post(env, model="opus").status_code == 200 and env.ask.calls[0][2] == "opus"


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": "   "}, {"question": "x" * 501}, {"question": "x", "history": "no"},
                                  {"question": "x", "history": [{"q": "only q"}]}, {"question": "x", "history": [{"q": "q", "a": "a"}] * 21}])
def test_a_malformed_question_never_reaches_the_model(env, body):
    assert env.client.post("/api/ask", json=body).status_code == 422 and not env.ask.calls


def test_a_cli_failure_falls_back_to_the_sources_with_a_note(env):
    env.ask.error = ClaudeError("claude did not answer within 60 s")
    r = post(env)
    body = r.json()
    assert r.status_code == 200 and body["answer"] is None and body["model"] is None and body["cited"] == []
    assert "Could not get an answer" in body["note"] and "60 s" in body["note"] and len(body["sources"]) >= 2


def test_an_unexpected_error_also_falls_back_without_leaking_its_text(env):
    env.ask.error = RuntimeError("boom with /secret/path")
    body = post(env).json()
    assert body["answer"] is None and "unexpected error" in body["note"] and "secret" not in body["note"] and body["sources"]


def test_the_model_is_never_run_when_the_cli_is_not_isolated(env):
    env.problems.append("tools: 105")
    body = post(env).json()
    assert body["answer"] is None and "not isolated" in body["note"] and "tools: 105" in body["note"] and body["sources"]
    assert not env.ask.calls


def test_an_empty_index_answers_locally_without_calling_the_model(env):
    empty = Store(env.tmp / "empty", env.emb.model_name, shared=True)
    client = TestClient(create_app(env.root, empty, env.emb, env.ask), base_url=BASE)
    body = client.post("/api/ask", json={"question": "anything"}).json()
    assert body["answer"] is None and "No saved repository" in body["note"] and body["sources"] == [] and not env.ask.calls


def test_asks_are_handled_one_at_a_time(env):
    env.ask.delay = 0.15
    codes = []

    def go():
        codes.append(TestClient(env.app, base_url=BASE).post("/api/ask", json={"question": "neon"}).status_code)

    threads = [threading.Thread(target=go) for _ in range(3)]
    [t.start() for t in threads]
    [t.join(15) for t in threads]
    assert codes == [200, 200, 200] and env.ask.peak == 1


def test_status_and_search_stay_responsive_while_an_ask_is_running(env):
    env.ask.gate = threading.Event()
    t = threading.Thread(target=lambda: TestClient(env.app, base_url=BASE).post("/api/ask", json={"question": "neon"}))
    t.start()
    deadline = time.time() + 5
    while not env.ask.active and time.time() < deadline:
        time.sleep(0.01)
    assert env.ask.active == 1
    started = time.time()
    assert env.client.get("/api/status").status_code == 200
    assert env.client.get("/api/search", params={"q": "neon"}).status_code == 200
    assert time.time() - started < 2
    env.ask.gate.set()
    t.join(10)


# --- the steps of an answer, as they happen -------------------------------------------------------------------------

def test_the_stream_names_each_step_and_ends_with_the_same_result_as_ask(env):
    r = env.client.post("/api/ask/stream", json={"question": "neon postgres", "model": "sonnet"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    ev = events(r)
    steps = [e for e in ev if "step" in e]
    assert [e["step"] for e in steps] == ["searching", "checking", "asking"]
    assert steps[2]["model"] == "sonnet" and steps[2]["count"] == len(ev[-1]["result"]["sources"]) > 0
    assert set(ev[-1]) == {"result"} and ev[-1]["result"]["answer"] == "Neon is a database [1]. Invented."
    assert env.ask.cancel is not None  # the model call can be stopped


def test_the_stream_stops_early_when_there_is_nothing_to_ask_about(env):
    empty = Store(env.tmp / "empty", env.emb.model_name, shared=True)
    client = TestClient(create_app(env.root, empty, env.emb, env.ask), base_url=BASE)
    ev = events(client.post("/api/ask/stream", json={"question": "anything"}))
    assert [list(e)[0] for e in ev] == ["step", "result"] and "No saved repository" in ev[-1]["result"]["note"] and not env.ask.calls


def test_a_second_question_says_it_is_waiting_for_the_first(env):
    env.ask.gate = threading.Event()
    first = threading.Thread(target=lambda: TestClient(env.app, base_url=BASE).post("/api/ask", json={"question": "neon"}))
    first.start()
    deadline = time.time() + 5
    while not env.ask.active and time.time() < deadline:
        time.sleep(0.01)
    out = []
    second = threading.Thread(target=lambda: out.append(TestClient(env.app, base_url=BASE).post("/api/ask/stream", json={"question": "neon"})))
    second.start()
    time.sleep(0.4)
    env.ask.gate.set()
    first.join(10)
    second.join(10)
    ev = events(out[0])
    assert ev[0] == {"step": "waiting"} and [e["step"] for e in ev if "step" in e].count("waiting") == 1 and "result" in ev[-1]


def test_stream_bodies_are_validated_like_ask_bodies(env):
    assert env.client.post("/api/ask/stream", json={"question": "  "}).status_code == 422
    assert env.client.post("/api/ask/stream", json={"question": "x", "model": "gpt"}).status_code == 422
    assert env.client.post("/api/ask/stream", json={"question": "neon"}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert not env.ask.calls


# --- repositories ---------------------------------------------------------------------------------------------------

def test_repos_lists_a_page_of_cards_by_default(env):
    r = env.client.get("/api/repos")
    body = r.json()
    assert r.status_code == 200 and body["total"] == 3 and [c["full_name"] for c in body["items"]] == ["neondatabase/neon", "clerk/javascript", "acme/empty"]
    neon = body["items"][0]
    assert (neon["id"], neon["week_gain"], neon["rank"], neon["weeks_trended"], neon["topics"]) == (1, 500, 2, 2, ["postgres", "serverless"])
    assert neon["image"] is None and neon["last_trended"] == "2026-W42"
    assert "readme" not in neon and "readme_head" not in neon and "excerpt" not in neon and "sig" not in neon
    assert body["items"][2]["week_gain"] is None and body["items"][2]["weeks_trended"] == 0


def test_the_default_page_is_sixty_repositories(env):
    for i in range(10, 80):
        env.store.upsert_repo({"repo_id": i, "full_name": f"bulk/r{i}", "owner": "bulk", "name": f"r{i}", "url": f"https://github.com/bulk/r{i}", "first_seen": "2026-10-13"})
    body = env.client.get("/api/repos").json()
    assert body["total"] == 73 and len(body["items"]) == 60
    assert len(env.client.get("/api/repos", params={"limit": 200}).json()["items"]) == 73


def test_a_card_image_points_at_the_images_mount(env):
    env.store.upsert_repo({"repo_id": 1, "image": "1.png"})
    assert env.client.get("/api/repos").json()["items"][0]["image"] == "/images/1.png"
    assert env.client.get("/images/1.png").status_code == 200


def test_one_repository_comes_with_its_readme_sections_and_history(env):
    r = env.client.get("/api/repos/neondatabase/neon")
    d = r.json()
    assert r.status_code == 200 and d["full_name"] == "neondatabase/neon" and d["readme_path"] == "README.md"
    assert [s["n"] for s in d["sections"]] == [1, 2] and d["sections"][0]["section"] == "Neon" and "Quick start" in d["sections"][0]["text"]
    assert [h["day"] for h in d["history"]] == ["2026-10-13", "2026-10-06"] and "week" not in d["history"][0] and "week_gain" not in d["history"][0]
    assert d["history"][0]["gain"] == 500 and d["history"][0]["period"] == "w" and "excerpt" not in d
    assert env.client.get("/api/repos/NEONDATABASE/Neon").status_code == 200  # names are case-insensitive
    assert env.client.get("/api/repos/nobody/nothing").status_code == 404
    assert env.client.get("/api/repos/acme/empty").json()["sections"] == []


def test_a_server_started_before_the_first_sync_has_nothing_to_show_and_does_not_fail(tmp_path):
    root = tmp_path / "fresh"
    root.mkdir()
    emb = HashEmbedder()
    client = TestClient(create_app(root, Store(tmp_path / "s", emb.model_name, shared=True), emb, FakeAsk()), base_url=BASE)
    assert client.get("/api/repos").json() == {"total": 0, "items": []} and client.get("/api/status").json() == {"state": "never"}
    assert client.get("/api/repos/a/b").status_code == 404 and (root / "images").is_dir()
    assert client.get("/api/search", params={"q": "x"}).json() == {"results": []}


def test_a_webp_image_is_served_as_an_image_whatever_the_system_registry_knows(env):
    # Windows has no webp entry in its MIME table: StaticFiles answered text/plain and the card relied on browser sniffing
    (env.root / "images" / "2.webp").write_bytes(b"RIFF\0\0\0\0WEBP" + b"x" * 100)
    assert env.client.get("/images/2.webp").headers["content-type"] == "image/webp"


# --- paging, filters, facets -----------------------------------------------------------------------------------------

def page(env, **params):
    r = env.client.get("/api/repos", params={"limit": 10, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_page_has_a_total_and_cards_without_an_excerpt(env):
    body = page(env, limit=2)
    assert body["total"] == 3 and len(body["items"]) == 2
    first = body["items"][0]
    assert first["full_name"] == "neondatabase/neon" and "excerpt" not in first and "readme_head" not in first  # the default sort is gain
    assert (first["tier"], first["days_trended"], first["best_rank"], first["gain"], first["gain_period"]) == (1, 2, 2, 500, "w")
    assert page(env, limit=5, offset=10) == {"total": 3, "items": []}


def test_sorting_and_filtering_pages(env):
    assert [c["full_name"] for c in page(env, sort="name")["items"]] == ["acme/empty", "clerk/javascript", "neondatabase/neon"]
    assert [c["full_name"] for c in page(env, lang="rust")["items"]] == ["neondatabase/neon"]
    assert page(env, tier=0)["total"] == 0
    assert [c["full_name"] for c in page(env, until="2026-10-06")["items"]] == ["neondatabase/neon"]
    assert page(env, since="2026-10-14")["total"] == 0 and page(env, since="2026-10-07", until="2026-10-12")["total"] == 0


def test_q_finds_names_descriptions_and_readme_text(env):
    assert [c["full_name"] for c in page(env, q="postgres")["items"]] == ["neondatabase/neon"]
    assert [c["full_name"] for c in page(env, q="psql")["items"]] == ["neondatabase/neon"]  # only in the README
    assert page(env, q="nothing like this anywhere")["total"] == 0


@pytest.mark.parametrize("q", ["%", "_", 'a"b', "OR", "NEAR(", "'; drop table repos;--", "\\"])
def test_hostile_search_text_is_inert(env, q):
    assert page(env, q=q)["total"] >= 0 and env.store.repo_count() == 3


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"limit": "x"}, {"offset": -1}, {"sort": "bogus"}, {"since": "notadate"},
                                    {"until": "2026-13-45"}, {"tier": 2}, {"lang": "x" * 41}])
def test_bad_paging_parameters_are_refused(env, params):
    assert env.client.get("/api/repos", params={"limit": 10, **params}).status_code == 422


def test_facets_list_languages_and_the_day_range(env):
    assert env.client.get("/api/facets").json() == {
        "languages": [{"name": "Rust", "count": 1}, {"name": "TypeScript", "count": 1}], "first_day": "2026-10-06", "last_day": "2026-10-13"}


def test_the_history_shows_the_latest_120_unless_asked_for_all(env):
    for i in range(130):
        day = (date(2026, 1, 1) + timedelta(days=i)).isoformat()
        env.store.put_snapshot(1, day, "d", 5, 100, 1, day)
    d = env.client.get("/api/repos/neondatabase/neon").json()
    assert len(d["history"]) == 120 and d["history_total"] == 132 and d["history"][0]["day"] == "2026-10-13"
    assert len(env.client.get("/api/repos/neondatabase/neon", params={"history": "all"}).json()["history"]) == 132
    assert env.client.get("/api/repos/neondatabase/neon", params={"history": "some"}).status_code == 422


def test_search_takes_date_and_language_filters(env):
    assert {1, 2} <= {r["repo_id"] for r in env.client.get("/api/search", params={"q": "authentication postgres"}).json()["results"]}
    only = env.client.get("/api/search", params={"q": "authentication postgres", "lang": "TypeScript"}).json()["results"]
    assert {r["repo_id"] for r in only} == {2}
    assert env.client.get("/api/search", params={"q": "postgres", "since": "2026-10-14"}).json() == {"results": []}
    assert env.client.get("/api/search", params={"q": "postgres", "since": "nope"}).status_code == 422


def test_ask_takes_the_same_filters_and_a_filter_that_matches_nothing_never_calls_the_model(env):
    r = post(env, since="2026-10-14")
    assert r.status_code == 200 and r.json()["answer"] is None and r.json()["sources"] == [] and not env.ask.calls
    assert post(env, lang="Cobol").json()["sources"] == [] and post(env, since="nope").status_code == 422 and post(env, lang="x" * 41).status_code == 422
    ok = post(env, until="2026-10-06").json()
    assert {s["repo_id"] for s in ok["sources"]} == {1} and all(s["first_trended"] == "2026-10-06" for s in ok["sources"])


# --- POST /api/sync: the launch is always mocked, a test never starts a real sync ----------------------------------------------

@pytest.fixture
def launches(env, monkeypatch):
    import ghkb.api as api

    calls = []
    monkeypatch.setattr(api, "start_sync", lambda root: calls.append(root))
    monkeypatch.setattr(api, "_sync_busy", lambda root: env.busy)
    env.busy = False
    return calls


def test_post_sync_starts_one_and_only_once_in_a_row(env, launches):
    r = env.client.post("/api/sync")
    assert r.status_code == 202 and r.json() == {"state": "started"} and len(launches) == 1 and str(launches[0]) == str(env.root)
    again = env.client.post("/api/sync")  # the child may not have taken the lock yet: still one run
    assert again.status_code == 409 and len(launches) == 1


def test_post_sync_is_refused_while_a_sync_or_backfill_holds_the_lock(env, launches):
    env.busy = True
    r = env.client.post("/api/sync")
    assert r.status_code == 409 and r.json()["state"] == "running" and "status" in r.json() and launches == []


def test_post_sync_takes_no_arguments_and_only_post(env, launches):
    assert env.client.get("/api/sync").status_code == 405
    assert env.client.post("/api/sync", json={"args": ["--evil"]}).status_code == 202 and len(launches) == 1  # the body is ignored


@pytest.mark.parametrize("headers", [{"origin": "http://evil.example"}, {"origin": "http://127.0.0.1:9999"}])
def test_post_sync_refuses_a_cross_origin_page(env, launches, headers):
    assert env.client.post("/api/sync", headers=headers).status_code == 403 and launches == []


def test_post_sync_refuses_a_foreign_host(env, launches):
    assert env.client.post("/api/sync", headers={"host": "evil.example"}).status_code == 400 and launches == []


def test_the_launch_is_the_syncpy_of_the_repository_with_no_arguments(env, monkeypatch):
    import subprocess
    import sys

    import ghkb.api as api

    seen = {}
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: seen.update(cmd=cmd, kw=kw))
    api.start_sync(env.root)
    assert seen["cmd"] == [sys.executable, str(env.root / "sync.py")] and "shell" not in seen["kw"] and seen["kw"]["cwd"] == env.root


def test_chat_info_lists_the_backends_models_and_provider(env):
    assert env.client.get("/api/chat").json() == {"models": ["haiku", "sonnet", "opus"], "default": "haiku", "provider": "Anthropic, through the claude CLI"}


def test_a_custom_backend_sets_the_allow_list_and_the_default(env):
    app = create_app(env.root, env.store, env.emb, env.ask, models=["llama3.2", "qwen3"], provider="localhost:11434")
    client = TestClient(app, base_url=BASE)
    assert client.get("/api/chat").json()["default"] == "llama3.2"
    assert client.post("/api/ask", json={"question": "neon postgres", "model": "haiku"}).status_code == 422  # not this backend's model
    assert client.post("/api/ask", json={"question": "neon postgres"}).status_code == 200
    assert client.post("/api/ask", json={"question": "neon postgres", "model": "qwen3"}).status_code == 200
    assert [c[2] for c in env.ask.calls] == ["llama3.2", "qwen3"]
