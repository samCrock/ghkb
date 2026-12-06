import json

import pytest

import retrieval_check as rc

RESULTS = {"q1": ["a/x", "b/y", "c/z"], "q2": ["x/x", "y/y"], "q3": ["a/x", "z/z", "b/y", "c/z", "d/d", "e/e"]}


def fake_search(q, k):
    return [{"full_name": p} for p in RESULTS[q][:k]]


def test_a_question_hits_when_an_expected_repository_is_in_the_top_k():
    qs = [{"q": "q1", "expected": ["b/y"]}, {"q": "q2", "expected": ["nope/nope"]}, {"q": "q3", "expected": ["e/e"]}]  # q3: e/e is 6th, outside the top 5
    out = rc.evaluate(qs, fake_search, k=5)
    assert (out["hits"], out["total"]) == (1, 3) and out["rate"] == pytest.approx(1 / 3)
    assert [r["rank"] for r in out["rows"]] == [2, None, None]


def test_any_of_several_expected_repositories_counts_and_case_is_ignored():
    out = rc.evaluate([{"q": "q1", "expected": ["zzz/zzz", "C/Z"]}], fake_search)
    assert out["hits"] == 1 and out["rows"][0]["rank"] == 3


def test_no_questions_is_a_zero_rate_not_a_crash():
    assert rc.evaluate([], fake_search)["rate"] == 0.0


def test_main_reports_rates_and_exits_by_the_bar(tmp_path, capsys):
    pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)
    from corpus import seed
    from helpers_kb import HashEmbedder

    from ghkb.store import Store

    emb = HashEmbedder()
    where = tmp_path / "kb"
    store = Store(where, emb.model_name)
    seed(store)
    store.close()
    good = tmp_path / "good.json"
    good.write_text(json.dumps([{"q": "neon postgres", "expected": ["neondatabase/neon"]}, {"q": "clerk sign in components", "expected": ["clerk/javascript"]}]), encoding="utf-8")
    assert rc.main(["--dir", str(where), "--questions", str(good)], embedder=emb) == 0
    out = capsys.readouterr().out
    assert "fused" in out and "dense" in out and "keyword" in out and "PASS" in out and "indexed" in out
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"q": "neon postgres", "expected": ["nothing/here"]}]), encoding="utf-8")
    assert rc.main(["--dir", str(where), "--questions", str(bad)], embedder=emb) == 1
    assert "FAIL" in capsys.readouterr().out


def test_live_mode_searches_the_stored_index_without_touching_it(tmp_path):
    pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)
    from corpus import fill
    from helpers_kb import HashEmbedder

    from ghkb.store import Store

    emb = HashEmbedder()
    store = Store(tmp_path / "kb", emb.model_name)
    fill(store, emb)
    chunks, embedded = store.count(), emb.embedded
    store.close()
    questions = tmp_path / "q.json"
    questions.write_text(json.dumps([{"q": "serverless postgres with branching", "expected": ["neondatabase/neon"]}]), encoding="utf-8")
    before = {p.name for p in (tmp_path / "kb").iterdir()}
    assert rc.main(["--dir", str(tmp_path / "kb"), "--live", "--questions", str(questions)], embedder=emb) == 0
    assert emb.embedded == embedded  # the check embeds queries, never passages
    assert {p.name for p in (tmp_path / "kb").iterdir()} == before and Store(tmp_path / "kb", emb.model_name).count() == chunks


def test_the_committed_questions_are_well_formed():
    from pathlib import Path

    questions = json.loads((Path(rc.__file__).parent / "eval" / "questions.json").read_text(encoding="utf-8"))
    assert len(questions) == 10
    assert len({q["q"] for q in questions}) == 10
    for q in questions:
        assert q["q"].strip() and q["expected"] and all(e.count("/") == 1 for e in q["expected"])
