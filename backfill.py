"""Backfill: read archived daily GitHub trending pages (Wayback Machine), store every repository with its daily history, and
index them by tier. Resumable: every stage is driven by what the database still lacks.

usage: python backfill.py [--since YYYY-MM-DD] [--limit N] [--dry-run]
  1. crawl    one archived /trending page a day -> trend_raw (a day with a status is not fetched again; newest days first)
  2. resolve  each repository name -> its details (tier 0) and its daily snapshots
  3. promote  tier 1 for repositories on a weekly list, on TIER_MIN_DAYS days, or ranked TIER_MAX_RANK or better
  4. enrich   tier 1: README, image, chunks, embeddings
  5. index    everything still without chunks (tier 0: the one meta chunk), embedded in batches
--dry-run counts the archived days and writes nothing. Shares sync.lock with sync.py. Needs a GitHub token (GITHUB_TOKEN or
`gh auth token`). Stop the server while it runs: a running server does not see vectors another process writes (spec section 10).
Exit code: 0 ok, 1 failed (or no token), 3 another sync or backfill is running, 4 GitHub API rate limit.
"""
import argparse
import json
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from ghkb.config import BACKFILL_BATCH, BACKFILL_DAYS, TIER_MAX_RANK, TIER_MIN_DAYS, WAYBACK_DELAY
from ghkb.embed import Embedder
from ghkb.fsio import write_json_atomic
from ghkb.github import RateLimited, RepoGone, api_client, find_token, get_readme, get_repo, web_client
from ghkb.ingest import ingest_batch
from ghkb.store import Store
from ghkb.trending import parse_trending
from ghkb.wayback import WaybackError, cdx_stamps, fetch_capture, stamp_day, wayback_client

# ponytail: reuse the sync script's helpers instead of moving them into the package; both scripts live side by side
from sync import EXIT, Busy, _index, _log, _set_readme, locked, now

ROOT = Path(__file__).resolve().parent


def crawl(store, wayback, todo, note, put, delay, sleep) -> int:
    """Fetch and parse the archived pages in `todo` (stamps). A page that cannot be fetched is not recorded (the next run retries
    it); one that parses to nothing is recorded `bad`. Returns how many fetches failed."""
    failed = 0
    for i, stamp in enumerate(todo, 1):
        day = stamp_day(stamp)
        try:
            items = parse_trending(fetch_capture(wayback, stamp, sleep), "daily", strict=False)
        except WaybackError as e:
            failed += 1
            note(f"{day}: fetch failed: {e}")
            put(failed=failed)
        else:
            store.put_trend_day(day, items, "ok" if items else "bad", None if items else "no repositories parsed")
            note(f"{day}: {'ok' if items else 'bad'} ({len(items)})")
        put(done=i, total=len(todo))
        sleep(delay)
    return failed


def resolve(store, api, today, note, put) -> int:
    """Each staged name becomes a repository (tier 0 when new) and its daily snapshots. Returns how many names failed."""
    names = store.unresolved_names()
    failed = 0
    put(done=0, total=len(names))
    for i, name in enumerate(names, 1):
        try:
            repo = get_repo(api, name)
        except RepoGone:
            store.drop_raw(name)
            note(f"{name}: gone")
        except RateLimited:
            raise
        except ValueError:  # not a repository name: it would never resolve
            store.drop_raw(name)
            note(f"{name}: not a repository name")
        except Exception as e:  # noqa: BLE001 - one name must not stop the rest; its rows stay for the next run
            failed += 1
            note(f"{name}: failed: {e!r}")
        else:
            old = store.get_repo(repo["repo_id"])
            store.upsert_repo({**repo, **({} if old else {"first_seen": today.isoformat(), "tier": 0})})
            store.adopt_raw(name, repo["repo_id"])
        put(done=i, total=len(names))
    return failed


def enrich(store, embedder, api, web, images, note, put) -> int:
    """README, image, chunks and embeddings for tier-1 repositories that have no README yet. Returns how many failed."""
    todo = store.repos_without_readme(10**9)
    failed = 0
    put(done=0, total=len(todo))
    for i, old in enumerate(todo, 1):
        try:
            _set_readme(store, old["repo_id"], get_readme(api, old["full_name"]))
            _index(store, embedder, web, images, old["repo_id"], redo_image=True)
        except RateLimited:
            raise
        except Exception as e:  # noqa: BLE001 - one repository must not stop the rest
            failed += 1
            note(f"{old['full_name']}: failed: {e!r}")
        put(done=i, total=len(todo))
    return failed


def index_all(store, embedder, note, put) -> int:
    """Chunks and embeddings for every repository that has none yet, in batches. Returns how many failed."""
    todo = store.repos_to_index()
    failed = 0
    put(done=0, total=len(todo))
    for i in range(0, len(todo), BACKFILL_BATCH):
        batch = ingest_batch(store, embedder, todo[i:i + BACKFILL_BATCH])
        failed += len(batch["failed"])
        for f in batch["failed"]:
            note(f"repository {f['repo_id']}: indexing failed: {f['error']}")
        put(done=min(i + BACKFILL_BATCH, len(todo)), total=len(todo))
    return failed


def run_stages(root, today, since, limit, web, wayback, api, embedder, delay, sleep, put, note) -> int:
    start = since or (today - timedelta(days=BACKFILL_DAYS)).isoformat()
    put(stage="crawl", done=0, total=0)
    stamps = cdx_stamps(wayback, start, today.isoformat(), sleep)
    store = Store(root / "kb", embedder.model_name)
    try:
        seen = store.day_status()
        todo = [s for s in sorted(stamps, reverse=True) if stamp_day(s) not in seen]
        if limit:
            todo = todo[:limit]
        failed = crawl(store, wayback, todo, note, put, delay, sleep)
        put(stage="resolve")
        failed += resolve(store, api, today, note, put)
        put(stage="promote")
        note(f"promoted {store.promote_tiers(TIER_MIN_DAYS, TIER_MAX_RANK)} repositories to tier 1")
        put(stage="enrich")
        failed += enrich(store, embedder, api, web, root / "images", note, put)
        put(stage="index")
        failed += index_all(store, embedder, note, put)
        put(repos_total=store.repo_count(), chunks_total=store.count())
    finally:
        store.close()
    return failed


def backfill(root=ROOT, web=None, wayback=None, api=None, embedder=None, today=None, since=None, limit=None,
             delay=WAYBACK_DELAY, sleep=time.sleep) -> int:
    root = Path(root)
    path = root / "status.json"
    today = today or date.today()
    if api is None:
        token = find_token()
        if not token:
            print("backfill needs a GitHub token (set GITHUB_TOKEN or run `gh auth login`): 60 API calls an hour cannot finish", file=sys.stderr)
            return 1
        api = api_client(token)
    try:
        with locked(root / "sync.lock"):
            try:
                prev = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                prev = {}
            st = {"state": "running", "stage": "crawl", "started": now(), "finished": None, "last_ok": prev.get("last_ok"),
                  "repos_total": prev.get("repos_total"), "repos_new": 0, "repos_updated": 0, "repos_unchanged": 0,
                  "chunks_total": prev.get("chunks_total"), "failed": 0, "error": None, "diagnosis": None, "done": 0, "total": 0}

            def put(**kw):
                nonlocal st
                st = {**st, **kw}
                write_json_atomic(path, st)

            def end(state, error=None):
                t = now()
                put(state=state, stage=None, finished=t, error=error, **({"last_ok": t} if state == "idle" else {}))
                return EXIT[state]

            put()
            web, wayback, embedder = web or web_client(), wayback or wayback_client(), embedder or Embedder()
            try:
                failed = run_stages(root, today, since, limit, web, wayback, api, embedder, delay, sleep, put, lambda text: _log(root, text))
                return end("failed", f"{failed} items failed, see sync.log") if failed else end("idle")
            except RateLimited as e:
                return end("rate_limited", f"{e}; run again after that (a GITHUB_TOKEN raises the limit)")
            except Exception as e:  # noqa: BLE001 - leave a readable status behind instead of a stale "running"
                return end("failed", repr(e))
    except Busy:
        print("another sync is running", file=sys.stderr)
        return 3


def _seen_days(root) -> set:
    path = Path(root) / "kb" / "kb.sqlite"
    if not path.is_file():
        return set()
    db = sqlite3.connect(str(path))
    try:
        return {r[0] for r in db.execute("select day from backfill_days")}
    except sqlite3.Error:  # an index of another version: nothing is known
        return set()
    finally:
        db.close()


def dry_run(root=ROOT, wayback=None, today=None, since=None, out=print, sleep=time.sleep) -> int:
    """How many archived days the index lists and how many the database already has. Writes nothing."""
    wayback, today = wayback or wayback_client(), today or date.today()
    start = since or (today - timedelta(days=BACKFILL_DAYS)).isoformat()
    try:
        stamps = cdx_stamps(wayback, start, today.isoformat(), sleep)
    except WaybackError as e:
        out(f"the archive index could not be read: {e}")
        return 1
    seen = _seen_days(root)
    todo = [s for s in stamps if stamp_day(s) not in seen]
    out(f"{len(stamps)} days archived between {start} and {today.isoformat()}, {len(seen)} already stored, {len(todo)} to fetch")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", help="first day to read, YYYY-MM-DD (default: two years back)")
    ap.add_argument("--limit", type=int, help="read at most this many new days (newest first)")
    ap.add_argument("--dry-run", action="store_true", help="count the archived days and write nothing")
    args = ap.parse_args(argv)
    if args.since:
        try:
            date.fromisoformat(args.since)
        except ValueError:
            ap.error("--since must be YYYY-MM-DD")
    return dry_run(since=args.since) if args.dry_run else backfill(since=args.since, limit=args.limit)


if __name__ == "__main__":
    sys.exit(main())
