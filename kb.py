"""Knowledge base command line.

usage: python kb.py ingest [--force] [--model M] [--dir kb]
       python kb.py search "<question>" [-k 8] [--model M] [--dir kb]
Run it with the KB venv (.venv-kb/Scripts/python). `ingest` re-embeds the stored repositories whose chunks changed (after a model or
chunker change) and prints one JSON summary line; `search` prints the ranked chunks. Fetching repositories is `python sync.py`.
"""
import argparse
import json
import sys

from ghkb.config import EMBED_MODEL, KB_DIR, TOP_K
from ghkb.embed import Embedder
from ghkb.ingest import ingest_all
from ghkb.retrieve import search
from ghkb.store import Store


def _format(i, r):
    where = f"{r['kind']}, {r['section']}" if r["section"] else r["kind"]
    return f"[{i}] {r['full_name']} {r['url']} ({where}) score {r['score']:.4f}\n    " + " ".join(r["text"].split())[:160]


def main(argv=None, embedder=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # READMEs are not always cp1252
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    ing = sub.add_parser("ingest")
    ing.add_argument("--force", action="store_true", help="embed every repository again")
    ask = sub.add_parser("search")
    ask.add_argument("question")
    ask.add_argument("-k", type=int, default=TOP_K)
    for p in (ing, ask):
        p.add_argument("--model", default=EMBED_MODEL)
        p.add_argument("--dir", default=str(KB_DIR))
    args = ap.parse_args(argv)
    embedder = embedder or Embedder(args.model)
    store = Store(args.dir, embedder.model_name)
    try:
        if args.command == "ingest":
            print(json.dumps({**ingest_all(store, embedder, force=args.force), "chunks_total": store.count()}, ensure_ascii=False))
        else:
            for i, r in enumerate(search(store, embedder, args.question, top=args.k), 1):
                print(_format(i, r))
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
