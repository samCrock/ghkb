import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from helpers_kb import chunk, repo  # noqa: E402

from ghkb.store import Store  # noqa: E402


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "kb", "intfloat/multilingual-e5-base")
    s.upsert_repo(repo(1, "acme/alpha", description="Alpha database", language="Rust", stars=50, first_seen="2026-09-01"))
    s.upsert_repo(repo(2, "acme/beta", description="Beta 100% fast_cache", language="Go", stars=900, first_seen="2026-09-05", tier=0))
    s.upsert_repo(repo(3, "acme/gamma", description=None, language=None, stars=None, first_seen="2026-09-03"))
    s.put_snapshot(1, "2026-09-01", "d", 4, 50, 30, "2026-09-01")
    s.put_snapshot(1, "2026-09-02", "d", 2, 50, 10, "2026-09-02")
    s.put_snapshot(2, "2026-09-05", "d", 9, 900, 99, "2026-09-05")
    return s


def names(page):
    return [r["full_name"] for r in page[1]]


def test_paging_reports_the_total_and_cuts_a_window(store):
    assert store.list_page(2, 0, sort="name")[0] == 3 and names(store.list_page(2, 0, sort="name")) == ["acme/alpha", "acme/beta"]
    assert names(store.list_page(2, 2, sort="name")) == ["acme/gamma"] and store.list_page(2, 10, sort="name") == (3, [])


@pytest.mark.parametrize("sort,order", [
    ("gain", ["acme/beta", "acme/alpha", "acme/gamma"]),    # latest gain, repositories without one last
    ("days", ["acme/alpha", "acme/beta", "acme/gamma"]),
    ("rank", ["acme/alpha", "acme/beta", "acme/gamma"]),    # best rank ascending, none last
    ("new", ["acme/beta", "acme/gamma", "acme/alpha"]),
    ("stars", ["acme/beta", "acme/alpha", "acme/gamma"]),   # no stars last
    ("name", ["acme/alpha", "acme/beta", "acme/gamma"]),
])
def test_every_sort_orders_as_named(store, sort, order):
    assert names(store.list_page(10, 0, sort=sort)) == order


def test_an_unknown_sort_is_refused_not_interpolated(store):
    with pytest.raises(ValueError):
        store.list_page(10, 0, sort="name; drop table repos")


def test_filters_narrow_the_list(store):
    assert names(store.list_page(10, 0, lang="rust")) == ["acme/alpha"]
    assert names(store.list_page(10, 0, tier=0)) == ["acme/beta"]
    assert names(store.list_page(10, 0, since="2026-09-02", sort="name")) == ["acme/alpha", "acme/beta"]
    assert names(store.list_page(10, 0, until="2026-09-01")) == ["acme/alpha"]
    assert store.list_page(10, 0, since="2026-09-03", until="2026-09-04") == (0, [])


@pytest.mark.parametrize("q,found", [("alpha", ["acme/alpha"]), ("ACME/BE", ["acme/beta"]), ("100%", ["acme/beta"]), ("fast_c", ["acme/beta"]),
                                     ("%", ["acme/beta"]), ("_", ["acme/beta"]), ('a"b', []), ("'; drop table repos;--", []), ("OR", [])])
def test_q_matches_names_and_descriptions_and_wildcards_are_literal(store, q, found):
    assert names(store.list_page(10, 0, q=q)) == found and store.repo_count() == 3


def test_facets_count_languages_and_give_the_day_range(store):
    assert store.facets() == {"languages": [{"name": "Go", "count": 1}, {"name": "Rust", "count": 1}], "first_day": "2026-09-01", "last_day": "2026-09-05"}


def test_a_snapshot_list_can_be_limited_and_counted(store):
    assert len(store.snapshots(1, limit=1)) == 1 and store.snapshots(1, limit=1)[0]["day"] == "2026-09-02" and store.snapshot_count(1) == 2


def test_chunk_ids_map_to_their_repositories(store):
    store.replace_repo_chunks(1, [chunk("1:meta:0", 1, kind="meta", n=0), chunk("1:readme:1", 1)], [[1.0, 0.0]] * 2, "s")
    assert store.repo_ids_for_chunks(["1:meta:0", "1:readme:1", "nope"]) == {1} and store.repo_ids_for_chunks([]) == set()
