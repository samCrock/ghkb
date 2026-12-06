"""Retrieval check: index the stored repositories with one embedding model and measure how often each hand-written question
finds its expected repository in the top 5 results. Also picks the embedding model (run it once per candidate).

usage: python retrieval_check.py [--dir kb] [--model intfloat/multilingual-e5-small] [--questions eval/questions.json] [--live]
questions: [{"q": "...", "expected": ["owner/name", ...]}]. The real store is only read: its SQLite file is copied to a temporary
folder and indexed there (run it while the server and a sync are idle). --live skips the copy and the re-embedding and measures
the index as stored (use it on a large store: re-embedding every chunk takes hours). Run it with the KB venv. Exit code 0 when
the fused hit rate reaches PASS_RATE, else 1.
"""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

from ghkb.config import CANDIDATES, EMBED_MODEL, KB_DIR, ROOT

PASS_RATE = 0.8  # spec: the expected repository is in the top 5 for at least 8 of about 10 questions


def evaluate(questions, search_fn, k=5) -> dict:
    rows = []
    for item in questions:
        expected = {e.lower() for e in item["expected"]}
        names = [r["full_name"].lower() for r in search_fn(item["q"], k)][:k]
        rank = next((i for i, n in enumerate(names, 1) if n in expected), None)
        rows.append({"q": item["q"], "rank": rank, "hit": rank is not None})
    hits = sum(r["hit"] for r in rows)
    return {"hits": hits, "total": len(rows), "rate": hits / len(rows) if rows else 0.0, "rows": rows}


def _first_rank(results, expected):
    wanted = {e.lower() for e in expected}
    return next((i for i, r in enumerate(results, 1) if r["full_name"].lower() in wanted), None)


def _report(store, embedder, questions) -> int:
    from ghkb.retrieve import fts_query, search

    def ranked(ids, k):
        records = store.chunks(ids)
        return [records[i] for i in ids if i in records][:k]

    modes = {
        "fused": lambda q, k: search(store, embedder, q, top=k),
        "dense": lambda q, k: ranked(store.search_dense(embedder.embed_query(q), CANDIDATES), k),
        "keyword": lambda q, k: ranked(store.search_fts(fts_query(q), CANDIDATES), k),
    }
    results = {name: evaluate(questions, fn) for name, fn in modes.items()}
    for item, row in zip(questions, results["fused"]["rows"]):
        dense, keyword = (_first_rank(modes[m](item["q"], CANDIDATES), item["expected"]) for m in ("dense", "keyword"))
        print(f"{'hit ' if row['hit'] else 'MISS'} fused@5={row['rank']}  dense={dense}  keyword={keyword}  {item['q']}")
    for name, r in results.items():
        print(f"{name:8} hit@5 {r['hits']}/{r['total']} ({r['rate']:.0%})")
    passed = results["fused"]["rate"] >= PASS_RATE
    print("PASS" if passed else "FAIL", f"(bar: {PASS_RATE:.0%} of questions)")
    return 0 if passed else 1


def main(argv=None, embedder=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default=str(KB_DIR))
    ap.add_argument("--model", default=EMBED_MODEL)
    ap.add_argument("--questions", default=str(ROOT / "eval" / "questions.json"))
    ap.add_argument("--live", action="store_true", help="search the stored index as it is (no copy, no re-embedding): for a large store")
    args = ap.parse_args(argv)
    from ghkb.embed import Embedder  # imported late: they pull in chromadb / torch
    from ghkb.ingest import ingest_all
    from ghkb.store import Store

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    embedder = embedder or Embedder(args.model)
    if args.live:
        store = Store(args.dir, embedder.model_name)
        print(f"live: the stored index as it is ({store.count()} chunks, {store.repo_count()} repositories)")
        try:
            return _report(store, embedder, questions)
        finally:
            store.close()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        shutil.copy(Path(args.dir) / "kb.sqlite", Path(tmp) / "kb.sqlite")
        store = Store(tmp, embedder.model_name)
        summary = ingest_all(store, embedder, force=True)  # force: the copy has no vectors yet, whatever its signatures say
        print(f"model {embedder.model_name}: indexed {summary['chunks']} chunks from {summary['ingested']} repositories ({len(summary['failed'])} failed)")
        try:
            return _report(store, embedder, questions)
        finally:
            store.close()


if __name__ == "__main__":
    sys.exit(main())
