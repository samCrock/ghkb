import time

import numpy as np
import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from fastapi.testclient import TestClient  # noqa: E402
from helpers_kb import HashEmbedder, repo  # noqa: E402
from test_api import BASE  # noqa: E402

from ghkb import semmap  # noqa: E402
from ghkb.api import create_app  # noqa: E402
from ghkb.ingest import ingest_all  # noqa: E402
from ghkb.store import Store  # noqa: E402

TOPICS = (("postgres database sql query", "Rust", ["database", "sql"]), ("react component ui frontend", "TypeScript", ["react", "ui"]),
          ("kubernetes container deploy cluster", "Go", ["kubernetes", "devops"]))


def populate(store, emb, n, start=1):
    for i in range(start, start + n):
        text, lang, topics = TOPICS[i % 3]
        store.upsert_repo(repo(i, f"acme/r{i}", description=f"{text} number{i}", language=lang, topics=topics, stars=i,
                               readme=f"# R{i}\n\n{text} " * 10, readme_sha=f"s{i}", readme_path="README.md"))
        store.put_snapshot(i, "2026-10-13", "w", i, i, 10 + i, "2026-10-13")
    ingest_all(store, emb)


def fetch(client):
    for _ in range(200):
        r = client.get("/api/map")
        if r.status_code != 202:
            return r
        time.sleep(0.05)
    raise AssertionError("the map stayed pending")


@pytest.fixture
def app_env(tmp_path):
    (tmp_path / "images").mkdir()
    emb = HashEmbedder()
    store = Store(tmp_path / "store", emb.model_name, shared=True)
    app = create_app(tmp_path, store, emb, ask=None)
    return store, emb, TestClient(app, base_url=BASE), app


def test_the_map_says_pending_then_returns_every_repository_with_clusters(app_env):
    store, emb, client, _ = app_env
    populate(store, emb, 60)
    r = fetch(client)
    body = r.json()
    assert r.status_code == 200 and body["state"] == "ready" and len(body["items"]) == 60
    item = body["items"][0]
    assert {"id", "full_name", "x", "y", "language", "stars", "gain", "rank", "description", "cluster", "topics", "image"} <= set(item)
    assert all(0 <= i["x"] <= 1 and 0 <= i["y"] <= 1 for i in body["items"])
    ids = {c["id"] for c in body["clusters"]}
    assert ids and {i["cluster"] for i in body["items"]} == ids and sum(c["size"] for c in body["clusters"]) == 60
    assert all({"label", "x", "y", "size"} <= set(c) for c in body["clusters"])


def test_an_empty_knowledge_base_is_an_empty_map(app_env):
    body = fetch(app_env[2]).json()
    assert body == {"state": "ready", "clusters": [], "edges": [], "items": []}


def test_the_map_is_deterministic_and_related_repositories_sit_close(app_env):
    store, emb, _, _ = app_env
    populate(store, emb, 90)
    ids, vectors = store.repo_vectors()
    a, b = semmap.layout(vectors), semmap.layout(vectors)
    assert np.array_equal(a, b)
    lang = np.array([TOPICS[i % 3][1] for i in ids])
    d = ((a[:, None] - a[None]) ** 2).sum(2)
    np.fill_diagonal(d, np.inf)
    nearest = d.argmin(axis=1)
    assert (lang[nearest] == lang).mean() > 0.9  # three topics, so chance is 1/3


def test_the_map_is_cached_until_the_data_changes(app_env):
    store, emb, client, app = app_env
    populate(store, emb, 30)
    first = fetch(client).json()
    again = client.get("/api/map")
    assert again.status_code == 200 and again.json() == first  # no pending state: served from the cache
    populate(store, emb, 6, start=100)
    assert client.get("/api/map").status_code == 202  # the repository count changed
    assert len(fetch(client).json()["items"]) == 36


def test_the_map_endpoint_refuses_foreign_hosts_and_the_map_page_is_the_viewer(app_env, tmp_path):
    _, _, client, _ = app_env
    assert client.get("/api/map", headers={"host": "evil.example"}).status_code == 400
    (tmp_path / "viewer.html").write_text("<html>viewer</html>", encoding="utf-8")
    assert client.get("/map").text == client.get("/").text


def test_labels_name_what_the_members_share():
    items = [{"topics": ["rust"], "description": "fast parser"}, {"topics": ["rust"], "description": "a parser"}, {"topics": ["css"], "description": "styles"}]
    from collections import Counter
    ts = [semmap.terms(i) for i in items]
    df = Counter(t for s in ts for t in s)
    assert set(semmap.label(ts[:2], df, 10).split(" · ")) == {"rust", "parser"}


def test_edges_join_close_repositories_and_are_capped_and_deterministic(app_env):
    store, emb, client, _ = app_env
    populate(store, emb, 60)
    body = fetch(client).json()
    edges = body["edges"]
    assert edges and all(0 <= i < j < 60 and 0 < w <= 1 for i, j, w in edges)
    assert len({(i, j) for i, j, _ in edges}) == len(edges)  # each pair once
    same = [TOPICS[int(body["items"][i]["full_name"][6:]) % 3][1] == TOPICS[int(body["items"][j]["full_name"][6:]) % 3][1] for i, j, _ in edges]
    assert sum(same) / len(same) > 0.9  # three topics: neighbours are almost always of the same one
    ids, vectors = store.repo_vectors()
    found = []
    semmap.layout(vectors, neighbours=found)
    assert semmap.edges(*found[0]) == edges
    assert len(semmap.edges(*found[0], cap=25)) == 25
    assert semmap.edges(*found[0], per_node=1) != edges
