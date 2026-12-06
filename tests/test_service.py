import threading
from datetime import date

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from corpus import fill  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402

from ghkb.service import KB, card_view  # noqa: E402
from ghkb.store import Store  # noqa: E402


@pytest.fixture
def kb(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    emb = HashEmbedder()
    store = Store(tmp_path / "store", emb.model_name, shared=True)
    fill(store, emb)
    return KB(root, store, emb)


def names(page):
    return [c["full_name"] for c in page["items"]]


def test_search_returns_numbered_sources_with_trend_info(kb):
    found = kb.search("clerk sign in components", top=3)
    assert 1 <= len(found) <= 3 and found[0]["full_name"] == "clerk/javascript"
    assert [s["n"] for s in found] == list(range(1, len(found) + 1))
    assert set(found[0]) == {"n", "repo_id", "full_name", "url", "kind", "section", "part", "text", "first_trended", "days_trended"}


def test_search_takes_date_and_language_filters(kb):
    assert {r["repo_id"] for r in kb.search("authentication postgres", lang="TypeScript")} == {2}
    assert kb.search("postgres", since=date(2026, 10, 14)) == []
    assert kb.search("postgres", since=date(2026, 10, 14), until=date(2026, 10, 1)) == []  # an inverted range matches nothing, no error


def test_search_survives_syntax_heavy_text(kb):
    for q in ['"AND" NOT *', "C++ vs C#", "NEAR(a b)", "(unbalanced", "x\x00y"]:
        assert isinstance(kb.search(q), list)


def test_repos_page_filter_and_sort(kb):
    page = kb.repos(2)
    assert page["total"] == 3 and len(page["items"]) == 2 and names(page)[0] == "neondatabase/neon"
    assert names(kb.repos(10, sort="name")) == ["acme/empty", "clerk/javascript", "neondatabase/neon"]
    assert names(kb.repos(10, lang="rust")) == ["neondatabase/neon"]
    assert names(kb.repos(10, q="psql")) == ["neondatabase/neon"]  # only in the README
    assert kb.repos(10, since=date(2026, 10, 14)) == {"total": 0, "items": []}
    assert kb.repos(10, since=date(2026, 10, 14), until=date(2026, 10, 1))["total"] == 0


def test_a_card_keeps_its_image_path_for_the_viewer(kb):
    kb.store.upsert_repo({"repo_id": 1, "image": "1.png"})
    assert kb.repos(1)["items"][0]["image"] == "/images/1.png"
    assert card_view({**kb.store.list_cards(1)[0], "image": None})["image"] is None


def test_one_repository_with_sections_and_history(kb):
    d = kb.repo("neondatabase/neon")
    assert d["full_name"] == "neondatabase/neon" and d["readme_path"] == "README.md"
    assert [s["n"] for s in d["sections"]] == [1, 2] and "Quick start" in d["sections"][0]["text"]
    assert [h["day"] for h in d["history"]] == ["2026-10-13", "2026-10-06"] and d["history_total"] == 2
    assert kb.repo("NEONDATABASE/Neon")["id"] == 1  # names are case-insensitive
    assert kb.repo("nobody/nothing") is None
    assert kb.repo("acme/empty")["sections"] == []


def test_the_history_is_capped_unless_asked_for_all(kb):
    for i in range(130):
        day = f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}"
        kb.store.put_snapshot(1, day, "d", 5, 100, 1, day)
    assert len(kb.repo("neondatabase/neon")["history"]) == 120
    assert len(kb.repo("neondatabase/neon", full_history=True)["history"]) == kb.repo("neondatabase/neon")["history_total"]


def test_status_is_the_file_or_never(kb):
    assert kb.status() == {"state": "never"}
    (kb.root / "status.json").write_bytes(b'\xef\xbb\xbf{"state": "idle"}')  # saved by an editor that adds a BOM
    assert kb.status() == {"state": "idle"}
    (kb.root / "status.json").write_text("{not json", encoding="utf-8")
    assert kb.status() == {"state": "never"}


def test_facets_and_repo_row(kb):
    assert kb.facets()["first_day"] == "2026-10-06"
    assert kb.repo_row("clerk/javascript")["readme"].startswith("# Clerk") and kb.repo_row("x/y") is None


def test_calls_from_several_threads_take_turns(kb):
    out, errors = [], []

    def work():
        try:
            out.append(kb.search("neon postgres")[0]["full_name"])
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert not errors and out == ["neondatabase/neon"] * 6
