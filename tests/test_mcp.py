import json
from types import SimpleNamespace

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)
pytest.importorskip("mcp", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from corpus import fill  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402

from ghkb.api import create_app  # noqa: E402
from ghkb.store import Store  # noqa: E402

BASE = "http://127.0.0.1:8765"
ACCEPT = {"Accept": "application/json, text/event-stream"}
TOOLS = {"kb_search", "kb_get_repo", "kb_list_repos", "kb_status"}


def build(tmp_path, name, filled=True):
    root = tmp_path / name
    (root / "images").mkdir(parents=True)
    emb = HashEmbedder()
    store = Store(tmp_path / f"{name}-store", emb.model_name, shared=True)
    if filled:
        fill(store, emb)
    return root, create_app(root, store, emb, ask=None)


@pytest.fixture
def env(tmp_path):
    root, app = build(tmp_path, "repo")
    with TestClient(app, base_url=BASE) as client:  # as a context manager, so the lifespan (the MCP session manager) runs
        yield SimpleNamespace(client=client, root=root)


def rpc(client, method, params=None, headers=None, **kw):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post("/mcp", json=body, headers={**ACCEPT, **(headers or {})}, **kw)


def call(client, name, **arguments):
    """(is_error, payload): the parsed JSON of a successful call, the error text of a failed one."""
    r = rpc(client, "tools/call", {"name": name, "arguments": arguments})
    assert r.status_code == 200
    result = r.json()["result"]
    text = result["content"][0]["text"]
    return result["isError"], text if result["isError"] else json.loads(text)


def test_initialize_names_the_server_and_warns_about_third_party_text(env):
    r = rpc(env.client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    result = r.json()["result"]
    assert r.status_code == 200 and result["serverInfo"]["name"] == "ghkb" and "third-party" in result["instructions"]


def test_the_four_tools_are_listed_and_all_read_only(env):
    tools = rpc(env.client, "tools/list").json()["result"]["tools"]
    assert {t["name"] for t in tools} == TOOLS
    assert all(t["annotations"]["readOnlyHint"] is True for t in tools)


def test_kb_search_returns_sources_with_a_notice(env):
    error, got = call(env.client, "kb_search", query="neon postgres branching", k=3)
    assert not error and 1 <= len(got["results"]) <= 3 and got["results"][0]["full_name"] == "neondatabase/neon"
    assert "third-party" in got["notice"] and got["results"][0]["n"] == 1
    error, none = call(env.client, "kb_search", query="postgres", since="2026-10-14")
    assert not error and none["results"] == []


@pytest.mark.parametrize("q", ['"AND" NOT *', "C++ vs C#", "NEAR(a b)", "(unbalanced", "'; drop table repos;--", "x\x00y"])
def test_hostile_search_text_is_an_ordinary_query(env, q):
    assert call(env.client, "kb_search", query=q)[0] is False
    assert call(env.client, "kb_list_repos", q=q)[0] is False
    assert call(env.client, "kb_status")[0] is False  # still answering


def test_an_inverted_date_range_is_empty_not_an_error(env):
    error, got = call(env.client, "kb_search", query="postgres", since="2026-10-14", until="2026-10-01")
    assert not error and got["results"] == []
    error, page = call(env.client, "kb_list_repos", since="2026-10-14", until="2026-10-01")
    assert not error and page["total"] == 0 and page["items"] == []


def test_kb_get_repo_returns_the_readme_and_history_without_an_image_path(env):
    error, d = call(env.client, "kb_get_repo", full_name="NeonDatabase/Neon")
    assert not error and d["full_name"] == "neondatabase/neon" and "image" not in d and "third-party" in d["notice"]
    assert [s["n"] for s in d["sections"]] == [1, 2] and "Quick start" in d["sections"][0]["text"]
    assert d["history_total"] == 2 and [h["day"] for h in d["history"]] == ["2026-10-13", "2026-10-06"]


@pytest.mark.parametrize("name", ["nobody/nothing", "neon", "../etc/passwd", "a/b/c", "", "x" * 300 + "/y"])
def test_kb_get_repo_refuses_unknown_or_malformed_names(env, name):
    error, text = call(env.client, "kb_get_repo", full_name=name)
    assert error and "Error" in text and str(env.root) not in text  # a refusal that never names a path
    assert call(env.client, "kb_status")[0] is False


def test_kb_list_repos_pages_and_sorts_and_drops_image_paths(env):
    error, page = call(env.client, "kb_list_repos", sort="name", limit=2)
    assert not error and page["total"] == 3 and [c["full_name"] for c in page["items"]] == ["acme/empty", "clerk/javascript"]
    assert all("image" not in c for c in page["items"]) and "third-party" in page["notice"]
    assert [c["full_name"] for c in call(env.client, "kb_list_repos", lang="rust")[1]["items"]] == ["neondatabase/neon"]
    assert len(call(env.client, "kb_list_repos")[1]["items"]) == 3  # the default page is 20


@pytest.mark.parametrize("tool, args", [
    ("kb_search", {"query": ""}), ("kb_search", {"query": "x" * 501}), ("kb_search", {"query": "x", "k": 0}),
    ("kb_search", {"query": "x", "k": 21}), ("kb_search", {"query": "x", "since": "notadate"}),
    ("kb_list_repos", {"limit": 0}), ("kb_list_repos", {"limit": 201}), ("kb_list_repos", {"offset": -1}),
    ("kb_list_repos", {"sort": "bogus"}), ("kb_list_repos", {"lang": "x" * 41}),
])
def test_out_of_range_arguments_are_refused_and_the_server_carries_on(env, tool, args):
    assert call(env.client, tool, **args)[0] is True
    assert call(env.client, "kb_search", query="neon")[0] is False


def test_kb_status_is_the_file_or_never(env):
    assert call(env.client, "kb_status") == (False, {"state": "never"})
    (env.root / "status.json").write_text('{"state": "idle", "repos_total": 3}', encoding="utf-8")
    assert call(env.client, "kb_status") == (False, {"state": "idle", "repos_total": 3})


def test_a_server_started_before_the_first_sync_answers_with_nothing(tmp_path):
    root, app = build(tmp_path, "fresh", filled=False)
    with TestClient(app, base_url=BASE) as client:
        error, found = call(client, "kb_search", query="anything")
        assert not error and found["results"] == []
        assert call(client, "kb_list_repos")[1]["total"] == 0 and call(client, "kb_status") == (False, {"state": "never"})


def test_two_apps_in_one_process_each_have_their_own_mcp(tmp_path):
    _, first = build(tmp_path, "one")
    _, second = build(tmp_path, "two")
    with TestClient(first, base_url=BASE) as a, TestClient(second, base_url=BASE) as b:
        assert call(a, "kb_status")[0] is False and call(b, "kb_status")[0] is False
        assert {t["name"] for t in rpc(b, "tools/list").json()["result"]["tools"]} == TOOLS


# --- who may reach it ----------------------------------------------------------------------------------------------

def test_a_foreign_host_or_origin_is_refused(env):
    assert rpc(env.client, "tools/list", headers={"Host": "evil.example"}).status_code == 400
    assert rpc(env.client, "tools/list", headers={"Host": "evil.example:8765"}).status_code == 400
    assert rpc(env.client, "tools/list", headers={"Origin": "http://evil.example"}).status_code == 403
    assert rpc(env.client, "tools/list", headers={"Origin": "http://evil.example:8765"}).status_code == 403
    assert rpc(env.client, "tools/list", headers={"Origin": BASE}).status_code == 200
    assert rpc(env.client, "tools/list", headers={"Host": "localhost:8765"}).status_code == 200


def test_the_endpoint_answers_without_a_redirect(env):
    r = rpc(env.client, "tools/list", follow_redirects=False)  # MCP clients do not follow a redirect on a POST
    assert r.status_code == 200


def test_wrong_methods_and_unknown_api_paths_answer_as_they_did_before_the_mcp(env):
    assert env.client.post("/api/status").status_code == 405 and env.client.post("/api/status").json() == {"detail": "Method Not Allowed"}
    assert env.client.get("/api/ask").status_code == 405 and env.client.post("/").status_code == 405
    assert env.client.get("/api/nothing").status_code == 404 and env.client.get("/api/nothing").json() == {"detail": "Not Found"}
    assert env.client.get("/api/status/", follow_redirects=False).status_code == 307  # FastAPI's own trailing-slash redirect


def test_the_viewer_api_still_works_beside_the_mcp(env):
    assert env.client.get("/api/status").status_code == 200
    assert env.client.get("/api/search", params={"q": "neon"}).json()["results"][0]["full_name"] == "neondatabase/neon"
    assert env.client.get("/docs").status_code == 404 and env.client.get("/nothing").status_code == 404
