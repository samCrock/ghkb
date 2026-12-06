"""Weekly sync: read GitHub's weekly trending page, add or refresh those repositories, embed what changed.

usage: python sync.py [--dry-run]
  1. trending      scrape https://github.com/trending?since=weekly (one request)
  2. repositories  per repository: details, weekly snapshot, README (an unchanged sha redoes nothing), card image, chunks + embeddings;
                   then repositories created in the last DISCOVER_DAYS days (GitHub search) that the page left out, admitted when
                   their star history gains DISCOVER_DAY_GAIN in a day or DISCOVER_WEEK_GAIN in a week (daily snapshot, no rank)
  3. repair        stored repositories whose README fetch failed earlier are retried (at most REPAIR_MAX)
--dry-run runs 1 and the details call, prints which repositories are new or known, and writes nothing.
Writes status.json and appends to sync.log. A lock file keeps two runs from overlapping.
Exit code: 0 ok, 1 failed, 2 trending page unreadable, 3 another sync is running, 4 GitHub API rate limit.
Env: GITHUB_TOKEN (else `gh auth token`, else anonymous: 60 API calls an hour). Run it with the KB venv.
"""
import argparse
import json
import logging
import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ghkb.config import (DISCOVER_DAY_GAIN, DISCOVER_DAYS, DISCOVER_MAX_PAGES, DISCOVER_MIN_FORKS, DISCOVER_MIN_SIZE, DISCOVER_MIN_STARS,
                         DISCOVER_WEEK_GAIN, REPAIR_MAX)
from ghkb.embed import Embedder
from ghkb.fsio import write_json_atomic
from ghkb.github import (GitHubError, RateLimited, RepoGone, api_client, find_token, get_readme, get_repo, search_new_repos, star_gains,
                         web_client)
from ghkb.images import pick_image
from ghkb.ingest import ingest_repo
from ghkb.store import Store, iso_week
from ghkb.trending import SourceBroken, fetch_trending

log = logging.getLogger("ghkb.sync")
ROOT = Path(__file__).resolve().parent
EXIT = {"idle": 0, "failed": 1, "source_broken": 2, "rate_limited": 4}


class Busy(Exception):
    pass


@contextmanager
def locked(path):
    """Exclusive OS lock on a file; released by the OS even when the process dies."""
    f = open(path, "a+")
    try:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise Busy from e
        yield
    finally:
        f.close()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(root, text):
    with open(Path(root) / "sync.log", "a", encoding="utf-8") as f:
        f.write(f"{now()} {text}\n")


def _set_readme(store, repo_id, readme):
    """readme_sha '' means the repository has no README (never retried); NULL means it was never fetched."""
    store.upsert_repo({"repo_id": repo_id, "readme": readme["text"] if readme else "",
                       "readme_sha": readme["sha"] if readme else "", "readme_path": readme["path"] if readme else None})


def _index(store, embedder, web, images, repo_id, redo_image):
    cur = store.get_repo(repo_id)
    if redo_image or cur["image"] is None:
        try:
            name, source = pick_image(web, cur, cur["readme"], cur["readme_path"], images)
        except Exception as e:  # noqa: BLE001 - the image is cosmetic: whatever went wrong, the repository must still be indexed
            # not stored as "none": that means "has no image" and is final, while a crash here (disk full, file in use) is not
            log.warning("image for %s failed, retried next run: %r", cur["full_name"], e)
        else:
            store.upsert_repo({"repo_id": repo_id, "image": name, "image_source": source})
            cur = store.get_repo(repo_id)
    return ingest_repo(store, embedder, cur)


def process(store, embedder, api, web, images, item, week, today, period="w") -> str:
    """One trending repository. Returns "new", "updated" or "unchanged". Details and the snapshot are saved before the README is
    fetched, so a README failure leaves a stored repository with readme_sha NULL for the repair pass."""
    repo = get_repo(api, item["full_name"])
    old = store.get_repo(repo["repo_id"])
    store.upsert_repo({**repo, "last_trended": week, "tier": 1, **({} if old else {"first_seen": today.isoformat()})})
    store.put_snapshot(repo["repo_id"], today.isoformat(), period, item["rank"], repo["stars"], item["gain"], today.isoformat())
    readme = get_readme(api, repo["full_name"])
    changed = old is None or old["readme_sha"] != (readme["sha"] if readme else "")
    if changed:
        _set_readme(store, repo["repo_id"], readme)
    result = _index(store, embedder, web, images, repo["repo_id"], redo_image=changed)
    if old is None:
        return "new"
    return "updated" if changed or result["status"] == "ingested" else "unchanged"


def discover(store, embedder, api, web, images, week, today, skip, note):
    """New repositories the trending page left out: found by search, admitted when their star history climbs fast enough. They
    get a daily snapshot (no rank, the day's gain). Names in `skip` (this run's trending page) are not done twice. Star farms
    (almost no forks, an almost empty repository) are dropped before their history is asked for: the trending page filters them out
    too, and they come in batches of dozens with identical gains.
    Returns (counts, failed)."""
    counts, failed = {"new": 0, "updated": 0, "unchanged": 0}, 0
    try:
        names = search_new_repos(api, today - timedelta(days=DISCOVER_DAYS), DISCOVER_MIN_STARS, DISCOVER_MAX_PAGES)
    except GitHubError as e:  # the search has its own rate limit: hitting it must not stop the rest of the run
        note(f"search failed: {e}")
        return counts, 1
    for hit in names:
        name = hit["full_name"]
        if name.lower() in skip or hit["forks"] < hit["stars"] * DISCOVER_MIN_FORKS or hit["size"] < DISCOVER_MIN_SIZE:
            continue
        try:
            day, week_gain = star_gains(api, name, today)
            if day < DISCOVER_DAY_GAIN and week_gain < DISCOVER_WEEK_GAIN:
                continue
            outcome = process(store, embedder, api, web, images, {"full_name": name, "rank": None, "gain": day}, week, today, period="d")
        except RateLimited:
            raise
        except Exception as e:  # noqa: BLE001 - one repository must not stop the rest
            failed += 1
            note(f"{name}: failed: {e!r}")
            continue
        counts[outcome] += 1
        note(f"{name}: {outcome} (found by search: +{day} in a day, +{week_gain} in a week)")
    return counts, failed


def repair(store, embedder, api, web, images, week, note):
    """Retry the README of stored repositories that never got one, except those this run already tried. Returns (repaired, failed)."""
    fixed = bad = 0
    for old in store.repos_without_readme(REPAIR_MAX, week):
        try:
            _set_readme(store, old["repo_id"], get_readme(api, old["full_name"]))
            _index(store, embedder, web, images, old["repo_id"], redo_image=True)
            fixed += 1
            note(f"{old['full_name']}: repaired")
        except RateLimited:
            raise
        except Exception as e:  # noqa: BLE001 - one repository must not stop the rest
            bad += 1
            note(f"{old['full_name']}: repair failed: {e!r}")
    return fixed, bad


def reindex(store, embedder, week, note):
    """Embed stored repositories whose chunks are missing or stale (an earlier ingest failed, or the model or chunker changed),
    except those this run already handled. The signature makes an up-to-date repository cost no embedding. Returns (indexed, failed)."""
    done = bad = 0
    for repo in store.all_repos():
        if repo["last_trended"] == week:
            continue
        try:
            if ingest_repo(store, embedder, repo)["status"] == "ingested":
                done += 1
                note(f"{repo['full_name']}: indexed")
        except Exception as e:  # noqa: BLE001 - one repository must not stop the rest
            bad += 1
            note(f"{repo['full_name']}: indexing failed: {e!r}")
    return done, bad


def _stages(root, today, web, api, embedder, put, note) -> int:
    """Returns how many repositories failed. SourceBroken and RateLimited end the run and are handled by the caller."""
    items = fetch_trending(web)  # a surprise raises here, before the database or the images folder exists
    week = iso_week(today)
    put(stage="repositories")
    store = Store(root / "kb", embedder.model_name)
    images = root / "images"
    counts, failed = {"new": 0, "updated": 0, "unchanged": 0}, 0
    try:
        for item in items:
            try:
                outcome = process(store, embedder, api, web, images, item, week, today)
            except RateLimited:
                raise
            except Exception as e:  # noqa: BLE001 - one repository must not stop the rest
                failed += 1
                note(f"{item['full_name']}: failed: {e!r}")
                put(failed=failed)
                continue
            counts[outcome] += 1
            note(f"{item['full_name']}: {outcome}")
            put(repos_new=counts["new"], repos_updated=counts["updated"], repos_unchanged=counts["unchanged"])
        found, lost = discover(store, embedder, api, web, images, week, today, {i["full_name"].lower() for i in items}, note)
        counts, failed = {k: counts[k] + found[k] for k in counts}, failed + lost
        put(repos_new=counts["new"], repos_updated=counts["updated"], repos_unchanged=counts["unchanged"], failed=failed)
        put(stage="repair")
        fixed, bad = repair(store, embedder, api, web, images, week, note)
        redone, rebad = reindex(store, embedder, week, note)
        put(repos_updated=counts["updated"] + fixed + redone, failed=failed + bad + rebad, chunks_total=store.count(), repos_total=store.repo_count())
    finally:
        store.close()
    return failed + bad + rebad


def sync(root=ROOT, web=None, api=None, embedder=None, today=None) -> int:
    root = Path(root)
    path = root / "status.json"
    today = today or date.today()
    try:
        with locked(root / "sync.lock"):
            try:
                prev = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                prev = {}
            st = {"state": "running", "stage": "trending", "started": now(), "finished": None, "last_ok": prev.get("last_ok"),
                  "repos_total": prev.get("repos_total"), "repos_new": 0, "repos_updated": 0, "repos_unchanged": 0,
                  "chunks_total": prev.get("chunks_total"), "failed": 0, "error": None, "diagnosis": None}

            def put(**kw):
                nonlocal st
                st = {**st, **kw}
                write_json_atomic(path, st)

            def end(state, error=None):
                t = now()
                put(state=state, stage=None, finished=t, error=error, **({"last_ok": t} if state == "idle" else {}))
                return EXIT[state]

            put()
            web = web or web_client()
            api = api or api_client(find_token())
            embedder = embedder or Embedder()
            try:
                failed = _stages(root, today, web, api, embedder, put, lambda text: _log(root, text))
                return end("failed", f"{failed} repositories failed, see sync.log") if failed else end("idle")
            except SourceBroken as e:
                return end("source_broken", str(e))
            except RateLimited as e:
                return end("rate_limited", f"{e}; run again after that (a GITHUB_TOKEN raises the limit)")
            except Exception as e:  # noqa: BLE001 - leave a readable status behind instead of a stale "running"
                return end("failed", repr(e))
    except Busy:
        print("another sync is running", file=sys.stderr)
        return 3


def _known_ids(root) -> set:
    db_path = Path(root) / "kb" / "kb.sqlite"
    if not db_path.is_file():
        return set()
    db = sqlite3.connect(str(db_path))
    try:
        return {r[0] for r in db.execute("select repo_id from repos")}
    except sqlite3.Error:  # an index of another version: nothing is known
        return set()
    finally:
        db.close()


def dry_run(root=ROOT, web=None, api=None, out=print) -> int:
    """What a sync would add or refresh, without writing anything (no status, no log, no database, no images)."""
    web = web or web_client()
    api = api or api_client(find_token())
    try:
        items = fetch_trending(web)
        known = _known_ids(root)
        for item in items:
            try:
                repo = get_repo(api, item["full_name"])
            except RepoGone:
                out(f"gone  {item['full_name']}")
                continue
            out(f"{'known' if repo['repo_id'] in known else 'new  '} {repo['full_name']}  +{item['gain']} stars this week")
    except SourceBroken as e:
        out(f"trending page unreadable: {e}")
        return 2
    except RateLimited as e:
        out(str(e))
        return 4
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print what would be added or refreshed and write nothing")
    return dry_run() if ap.parse_args(argv).dry_run else sync()


if __name__ == "__main__":
    sys.exit(main())
