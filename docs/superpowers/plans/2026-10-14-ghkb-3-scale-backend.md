# ghkb scale-up, plan 1 of 2: schema v2, backfill, paging API, filtered retrieval

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (the user asked for no subagents). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Take the knowledge base from about 10 repositories to the two years of GitHub trending history (about 4,000 to 7,000 repositories), keep the existing viewer working throughout, and give search and ask date and language filters.

**Architecture:** Schema v2 stores daily and weekly snapshots and a `tier` per repository (0 = `meta` chunk only, 1 = full README pipeline). A new resumable `backfill.py` reads archived daily trending pages from the Wayback Machine into a staging table, resolves names to repositories, promotes tiers in SQL, then indexes (README + chunks for tier 1, batched `meta` chunks for tier 0). The API gains server-side paging, filters and facets; retrieval gains `since`/`until`/`lang`.

**Tech Stack:** Python 3 (`.venv-kb`), SQLite + FTS5 (json1), Chroma, FastAPI, `httpx` (`MockTransport` in tests), pytest; the viewer is not touched in this plan.

**Spec:** `docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md` (extends `2026-10-13-ghkb-design.md`). Plan 2 (the viewer: paging grid, filters, date range, backfill progress in the pill, removal of the full-list compatibility mode) is written after this plan lands, because it needs the finished API and a read of `viewer.html`.

## How to run things

- Run every Python test with the KB venv: `.venv-kb/Scripts/python -m pytest -q` (the system Python skips every store, api and sync test through `importorskip("chromadb")`; do not trust a green run from it). Baseline before this plan: 330 passed, 3 skipped.
- JS tests: `npm test`.
- Commits: conventional (`feat:`, `test:`, `refactor:`), one per task, no attribution lines (disabled globally).

## Global Constraints

- Tier thresholds, constants in `config.py`: `TIER_MIN_DAYS = 2`, `TIER_MAX_RANK = 10`. A repository on a weekly list is always tier 1. Never demote.
- `snapshots` primary key `(repo_id, day, period)`; `period` is `d` (daily) or `w` (weekly); `day` is an ISO date; `gain` is stars today for `d` and stars this week for `w`.
- Schema version 2. Migration of v1 only; any other version still raises `SchemaError`. The folder is copied to `<name>.v1.bak` before the first migration; the migration is one transaction.
- `backfill.py` shares `sync.lock` with `sync.py`; it refuses to start without a GitHub token; exit codes: 0 ok, 1 failed (or no token), 3 another run is active, 4 rate limited.
- Wayback requests: about one page per 1 to 1.5 s (`WAYBACK_DELAY = 1.5`), backoff on 429/502/503/504, never any credentials; a timestamp must be exactly 14 digits before it goes into a URL.
- Tier-0 meta chunks are embedded in batches of 64 (`BACKFILL_BATCH`).
- `/api/repos` paging: `limit` 1 to 200, `offset` >= 0; sorts `gain|days|rank|new|stars|name`; history shown: latest 120 (`HISTORY_SHOWN`). Invalid parameters are refused (FastAPI answers 422). Sort and column names never come from user text (whitelist).
- The live weekly sync keeps its strict parser and its behaviour; the backfill is lenient and best effort.
- Repository text never becomes markup and the server stays on 127.0.0.1 (unchanged).

## Review Focus

Failure modes the spec implies but a happy-path test would miss, most likely first. Each has a test in the task named in brackets.

1. A page that answers 200 but is not the trending page (maintenance or consent page, empty body, a day with no repositories): the day is recorded `bad`, the run continues, nothing from it is stored. [Task 4 lenient parser, Task 8]
2. One repository under two names (renamed), a name that no longer exists, a name GitHub would reject: one row, merged history with the better rank, dropped names leave nothing behind and do not stop the run. [Task 6, Task 8]
3. A run cut short by the GitHub rate limit, a page that cannot be fetched, or a migration that fails half way: the next run resumes and ends with no duplicates, and a failed migration leaves the v1 database intact. [Task 2, Task 8]
4. Hostile query parameters: `%`, `_`, quotes, FTS operators and SQL text in `q`; `limit` 0 or 10000; negative `offset`; a bad date; an unknown sort. No SQL error, no injection, a clear refusal. [Task 9]
5. A filter that matches nothing (no repository trended in the range, a language no repository has, repositories with no language): empty results, never an error, and the same filter through `search` and through `ask` agree. [Task 10]

---

## File structure

| File | Change |
|---|---|
| `ghkb/store.py` | schema v2, migration, snapshot API, card fields, backfill helpers, tier promotion, paging, facets, filter helpers |
| `ghkb/trending.py` | `parse_trending(page, period, strict)`; `gain` replaces `week_gain` |
| `ghkb/wayback.py` | new: CDX index and archived page client with backoff |
| `ghkb/ingest.py` | `ingest_batch` |
| `ghkb/config.py` | backfill, paging and filter constants |
| `ghkb/retrieve.py` | `since`/`until`/`lang`, trend info on results |
| `ghkb/answer.py` | trend info in `source_view` and in the prompt |
| `ghkb/api.py` | paged `/api/repos`, `/api/facets`, history cap, filters on search and ask |
| `backfill.py` | new: the resumable backfill entry point |
| `sync.py` | new snapshot call, `gain`, shared `iso_week`, weekly repos become tier 1 |
| `retrieval_check.py` | `--live` mode |
| `.gitignore` | `kb.v1.bak/` |
| `tests/helpers_gh.py` | `phrase` argument for daily pages |
| `tests/helpers_wb.py` | new: fake Wayback Machine |
| `tests/fixtures/trending_daily.html` | new: three real archived articles |
| `tests/test_migration.py`, `test_wayback.py`, `test_store_backfill.py`, `test_store_page.py`, `test_backfill.py`, `test_retrieve_filter.py` | new |
| existing tests | updated where the snapshot shape or key `gain` changes (named per task) |

---

### Task 1: Schema v2 and the snapshot API (new databases)

**Files:**
- Modify: `ghkb/store.py`, `sync.py`, `ghkb/api.py`
- Modify tests: `tests/corpus.py:38-40`, `tests/test_store.py:147-165`, `tests/test_sync.py:60,72,86`
- Test: `tests/test_store.py`

**Interfaces:**
- Produces: `store.iso_week(d: date) -> str`; `Store.put_snapshot(repo_id, day, period, rank, stars, gain, captured)`; `Store.snapshots(repo_id) -> [{"day","period","rank","stars","gain","captured"}]` newest day first (`period` descending inside a day); card rows gain `tier`, `days_trended`, `best_rank`, `gain`, `gain_period` besides the old `week_gain`, `weeks_trended`, `rank`; `repos.tier` (default 1); tables `trend_raw`, `backfill_days`.
- Consumes: nothing new.

- [ ] **Step 1: Move the existing tests to the new shape (they fail until Step 4)**

`tests/corpus.py`, replace the three `put_snapshot` lines:

```python
    store.put_snapshot(1, "2026-10-06", "w", 4, 14500, 100, "2026-10-06")
    store.put_snapshot(1, "2026-10-13", "w", 2, 15000, 500, "2026-10-13")
    store.put_snapshot(2, "2026-10-13", "w", 5, 1200, 80, "2026-10-13")
```

`tests/test_store.py`, replace `test_snapshots_are_one_row_per_week_newest_first` and the whole `test_cards_carry_the_latest_snapshot_and_a_readme_head_not_the_readme`:

```python
def test_snapshots_are_one_row_per_day_and_period_newest_first(store):
    store.put_snapshot(1, "2026-10-06", "w", 3, 100, 10, "2026-10-06")
    store.put_snapshot(1, "2026-10-13", "w", 1, 150, 50, "2026-10-13")
    store.put_snapshot(1, "2026-10-13", "w", 2, 160, 60, "2026-10-14")  # the same day and period again: replaces
    assert [s["day"] for s in store.snapshots(1)] == ["2026-10-13", "2026-10-06"]
    assert store.snapshots(1)[0] == {"day": "2026-10-13", "period": "w", "rank": 2, "stars": 160, "gain": 60, "captured": "2026-10-14"}
    assert store.snapshots(2) == []


def test_cards_carry_the_latest_snapshot_and_a_readme_head_not_the_readme(store):
    store.upsert_repo({"repo_id": 1, "topics": ["x"], "readme": "R" * 5000, "image": "1.png", "last_trended": "2026-W42"})
    store.put_snapshot(1, "2026-10-06", "w", 3, 100, 10, "2026-10-06")
    store.put_snapshot(1, "2026-10-13", "w", 1, 150, 50, "2026-10-13")
    cards = {c["repo_id"]: c for c in store.list_cards()}
    c = cards[1]
    assert (c["weeks_trended"], c["week_gain"], c["rank"], c["topics"], c["image"]) == (2, 50, 1, ["x"], "1.png")
    assert len(c["readme_head"]) == 3000 and "readme" not in c and "sig" not in c
    assert (cards[2]["weeks_trended"], cards[2]["week_gain"], cards[2]["rank"]) == (0, None, None)
    assert [c["repo_id"] for c in store.list_cards(1)] == [1]
```

`tests/test_sync.py`: line 60 becomes
`    assert store.snapshots(10) == [{"day": "2026-10-13", "period": "w", "rank": 1, "stars": 500, "gain": 50, "captured": "2026-10-13"}]`;
line 72's comment becomes `# one row per day and period`; line 86 becomes
`    assert store.get_repo(10)["stars"] == 700 and [x["day"] for x in store.snapshots(10)] == ["2026-10-20", "2026-10-13"]`.

- [ ] **Step 2: Write the new store tests (append to `tests/test_store.py`)**

```python
def test_a_new_repository_is_tier_one_unless_said_otherwise(store):
    store.upsert_repo(repo(3, "acme/light", tier=0))
    assert (store.get_repo(1)["tier"], store.get_repo(3)["tier"]) == (1, 0)


def test_cards_count_distinct_days_and_weeks_and_keep_the_best_rank(store):
    for day, rank in [("2026-10-05", 9), ("2026-10-06", 3), ("2026-10-12", 7)]:  # Monday and Tuesday of one week, then the next Monday
        store.put_snapshot(1, day, "d", rank, 100, 10 + rank, day)
    c = {c["repo_id"]: c for c in store.list_cards()}[1]
    assert (c["days_trended"], c["weeks_trended"], c["best_rank"]) == (3, 2, 3)
    assert (c["gain"], c["gain_period"], c["rank"], c["week_gain"]) == (17, "d", 7, None)


def test_a_daily_and_a_weekly_snapshot_of_one_day_are_two_rows(store):
    store.put_snapshot(1, "2026-10-13", "d", 4, 100, 5, "2026-10-13")
    store.put_snapshot(1, "2026-10-13", "w", 2, 100, 50, "2026-10-13")
    assert [(s["period"], s["gain"]) for s in store.snapshots(1)] == [("w", 50), ("d", 5)]
    c = store.list_cards(1)[0]
    assert (c["week_gain"], c["gain"], c["gain_period"], c["days_trended"]) == (50, 50, "w", 1)
```

- [ ] **Step 3: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_store.py tests/test_sync.py tests/test_api.py -q`
Expected: FAIL (`put_snapshot` takes the old arguments, no `tier` column).

- [ ] **Step 4: Implement in `ghkb/store.py`**

Replace the top of the file (docstring, imports, `SCHEMA_VERSION`, `REPO_COLUMNS`, `SCHEMA`, `INSERT_CHUNK`, `CARD`) with:

```python
"""The knowledge-base store: repositories and snapshots in SQLite, chunks with a keyword index (FTS5), vectors in Chroma."""
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

import chromadb
from chromadb.config import Settings

SCHEMA_VERSION = 2
REPO_COLUMNS = (
    "repo_id", "full_name", "owner", "name", "url", "description", "language", "topics", "stars", "forks", "pushed_at",
    "default_branch", "readme", "readme_sha", "readme_path", "image", "image_source", "first_seen", "last_trended", "sig", "tier",
)
SNAPSHOTS = """(
    repo_id integer not null, day text not null, period text not null, rank integer, stars integer, gain integer,
    captured text not null, primary key (repo_id, day, period))"""
SCHEMA = f"""
create table if not exists repos (
    repo_id integer primary key, full_name text not null, owner text not null, name text not null, url text not null,
    description text, language text, topics text not null default '[]', stars integer, forks integer, pushed_at text,
    default_branch text, readme text, readme_sha text, readme_path text, image text, image_source text,
    first_seen text not null, last_trended text, sig text, tier integer not null default 1);
create index if not exists repos_name on repos(full_name collate nocase);
create table if not exists snapshots {SNAPSHOTS};
create index if not exists snapshots_repo on snapshots(repo_id);
create table if not exists chunks (
    id text primary key, repo_id integer not null, kind text not null, n integer not null, full_name text, url text,
    section text, key text not null, text text not null);
create index if not exists chunks_repo on chunks(repo_id);
create virtual table if not exists chunk_fts using fts5(id unindexed, text, key, tokenize='unicode61 remove_diacritics 2');
create table if not exists trend_raw (
    day text not null, rank integer not null, full_name text not null, gain integer, stars integer, description text, language text,
    primary key (day, rank));
create table if not exists backfill_days (day text primary key, status text not null, n_items integer not null default 0, error text);
"""
INSERT_CHUNK = """
insert into chunks (id, repo_id, kind, n, full_name, url, section, key, text)
values (:id, :repo_id, :kind, :n, :full_name, :url, :section, :key, :text)
"""
# one correlated lookup per field, all served by snapshots_repo; the Monday of a day's week groups days into weeks
CARD_FIELDS = """r.repo_id, r.full_name, r.owner, r.name, r.url, r.description, r.language, r.topics, r.stars, r.forks, r.image,
       r.first_seen, r.last_trended, r.tier,
       (select count(distinct date(s.day, '-6 days', 'weekday 1')) from snapshots s where s.repo_id = r.repo_id) as weeks_trended,
       (select count(distinct s.day) from snapshots s where s.repo_id = r.repo_id) as days_trended,
       (select min(s.rank) from snapshots s where s.repo_id = r.repo_id) as best_rank,
       (select s.gain from snapshots s where s.repo_id = r.repo_id and s.period = 'w' order by s.day desc limit 1) as week_gain,
       (select s.gain from snapshots s where s.repo_id = r.repo_id order by s.day desc, s.period desc limit 1) as gain,
       (select s.period from snapshots s where s.repo_id = r.repo_id order by s.day desc, s.period desc limit 1) as gain_period,
       (select s.rank from snapshots s where s.repo_id = r.repo_id order by s.day desc, s.period desc limit 1) as rank"""
CARD = "select " + CARD_FIELDS + ", substr(r.readme, 1, 3000) as readme_head\nfrom repos r"


def iso_week(d: date) -> str:
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"
```

Replace `put_snapshot` and `snapshots`:

```python
    def put_snapshot(self, repo_id, day, period, rank, stars, gain, captured) -> None:
        with self.db:
            self.db.execute(
                "insert into snapshots (repo_id, day, period, rank, stars, gain, captured) values (?, ?, ?, ?, ?, ?, ?) "
                "on conflict(repo_id, day, period) do update set rank = excluded.rank, stars = excluded.stars, "
                "gain = excluded.gain, captured = excluded.captured",
                (repo_id, day, period, rank, stars, gain, captured),
            )

    def snapshots(self, repo_id) -> list[dict]:
        rows = self.db.execute(
            "select day, period, rank, stars, gain, captured from snapshots where repo_id = ? order by day desc, period desc", (repo_id,)
        )
        return [dict(r) for r in rows]
```

- [ ] **Step 5: Implement in `sync.py`**

Delete the `iso_week` function (lines 63-65) and change `from ghkb.store import Store` to `from ghkb.store import Store, iso_week` (the name `sync.iso_week` stays available to its test). In `process`, replace the `put_snapshot` line with:

```python
    store.put_snapshot(repo["repo_id"], today.isoformat(), "w", item["rank"], repo["stars"], item["week_gain"], today.isoformat())
```

- [ ] **Step 6: Implement in `ghkb/api.py`**

Change `from datetime import datetime, timezone` to `from datetime import date, datetime, timezone`; add `from .store import iso_week` after the `.retrieve` import. In `_card` add, before `"image"`:

```python
        "tier": row["tier"], "days_trended": row["days_trended"], "best_rank": row["best_rank"],
        "gain": row["gain"], "gain_period": row["gain_period"],
```

Add above `create_app`:

```python
def _history_row(h: dict) -> dict:
    """A snapshot as the viewer reads it: `week` and `week_gain` stay until the viewer reads `day` and `gain` (plan 2)."""
    return {**h, "week": iso_week(date.fromisoformat(h["day"])), "week_gain": h["gain"]}
```

and in `api_repo` replace `history = store.snapshots(row["repo_id"])` with `history = [_history_row(h) for h in store.snapshots(row["repo_id"])]`.

- [ ] **Step 7: Run the whole suite**

Run: `.venv-kb/Scripts/python -m pytest -q`
Expected: all pass (the real `kb/` is v1 and is not opened by tests). Note: the live server cannot open the real v1 `kb/` until Task 2.

- [ ] **Step 8: Commit**

```bash
git add ghkb/store.py ghkb/api.py sync.py tests/
git commit -m "feat: schema v2 with daily and weekly snapshots and a tier per repository"
```

---

### Task 2: Migrate a v1 database

**Files:**
- Modify: `ghkb/store.py` (`__init__`, `_check_version`, new `_migrate_v1`), `.gitignore`
- Create: `tests/test_migration.py`

**Interfaces:**
- Produces: opening a v1 folder with `Store(directory, model)` migrates it (backup `<directory>.v1.bak` beside it) and returns a v2 store.
- Consumes: `SNAPSHOTS`, `SCHEMA` from Task 1.

- [ ] **Step 1: Write the failing tests** (`tests/test_migration.py`)

```python
import sqlite3

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from ghkb.store import SchemaError, Store  # noqa: E402

MODEL = "intfloat/multilingual-e5-base"
V1 = """
create table repos (repo_id integer primary key, full_name text not null, owner text not null, name text not null, url text not null,
    description text, language text, topics text not null default '[]', stars integer, forks integer, pushed_at text,
    default_branch text, readme text, readme_sha text, readme_path text, image text, image_source text,
    first_seen text not null, last_trended text, sig text);
create table snapshots (repo_id integer not null, week text not null, rank integer, stars integer, week_gain integer,
    captured text not null, primary key (repo_id, week));
create table chunks (id text primary key, repo_id integer not null, kind text not null, n integer not null, full_name text, url text,
    section text, key text not null, text text not null);
create virtual table chunk_fts using fts5(id unindexed, text, key, tokenize='unicode61 remove_diacritics 2');
pragma user_version = 1;
"""


def make_v1(directory):
    directory.mkdir(parents=True)
    db = sqlite3.connect(directory / "kb.sqlite")
    db.executescript(V1)
    db.execute("insert into repos (repo_id, full_name, owner, name, url, first_seen) values "
               "(1, 'acme/widget', 'acme', 'widget', 'https://github.com/acme/widget', '2026-10-06')")
    db.executemany("insert into snapshots values (?, ?, ?, ?, ?, ?)",
                   [(1, "2026-W41", 3, 100, 10, "2026-10-06"), (1, "2026-W42", 1, 150, 50, "2026-10-13")])
    db.commit()
    db.close()


def test_a_v1_database_is_migrated_and_backed_up(tmp_path):
    make_v1(tmp_path / "kb")
    store = Store(tmp_path / "kb", MODEL)
    assert store.get_repo(1)["tier"] == 1 and store.repo_count() == 1
    assert store.snapshots(1) == [
        {"day": "2026-10-13", "period": "w", "rank": 1, "stars": 150, "gain": 50, "captured": "2026-10-13"},
        {"day": "2026-10-06", "period": "w", "rank": 3, "stars": 100, "gain": 10, "captured": "2026-10-06"},
    ]
    assert store.db.execute("pragma user_version").fetchone()[0] == 2
    store.put_snapshot(1, "2026-10-14", "d", 5, 160, 7, "2026-10-14")  # the new shape works
    assert len(store.snapshots(1)) == 3
    store.close()
    old = sqlite3.connect(tmp_path / "kb.v1.bak" / "kb.sqlite")
    assert old.execute("pragma user_version").fetchone()[0] == 1
    assert old.execute("select count(*) from snapshots where week like '2026-W4%'").fetchone()[0] == 2
    old.close()


def test_opening_a_migrated_database_again_changes_nothing(tmp_path):
    make_v1(tmp_path / "kb")
    Store(tmp_path / "kb", MODEL).close()
    again = Store(tmp_path / "kb", MODEL)
    assert len(again.snapshots(1)) == 2 and again.repo_count() == 1


def test_a_migration_that_fails_leaves_the_v1_database_as_it_was(tmp_path):
    make_v1(tmp_path / "kb")
    db = sqlite3.connect(tmp_path / "kb" / "kb.sqlite")
    db.execute("create table snapshots_v1 (x integer)")  # in the way of the rename: the migration must fail
    db.commit()
    db.close()
    with pytest.raises(sqlite3.OperationalError):
        Store(tmp_path / "kb", MODEL)
    raw = sqlite3.connect(tmp_path / "kb" / "kb.sqlite")
    assert raw.execute("pragma user_version").fetchone()[0] == 1
    assert raw.execute("select week from snapshots order by week").fetchall() == [("2026-W41",), ("2026-W42",)]
    assert "tier" not in [r[1] for r in raw.execute("pragma table_info(repos)")]
    raw.close()


def test_a_schema_from_the_future_is_still_refused(tmp_path):
    s = Store(tmp_path / "kb", MODEL)
    s.db.execute("pragma user_version = 3")
    s.close()
    with pytest.raises(SchemaError):
        Store(tmp_path / "kb", MODEL)
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_migration.py -q`
Expected: FAIL (`SchemaError` for the v1 database).

- [ ] **Step 3: Implement in `ghkb/store.py`**

Add `import shutil` to the imports. In `__init__` change the guarded block so any failure closes the connection:

```python
        try:
            self._check_version(directory)
        except Exception:
            self.db.close()
            raise
```

Replace `_check_version` and add `_migrate_v1`:

```python
    def _check_version(self, directory):
        version = self.db.execute("pragma user_version").fetchone()[0]
        has_tables = self.db.execute("select count(*) from sqlite_master where type = 'table'").fetchone()[0] > 0
        if version == SCHEMA_VERSION or (version == 0 and not has_tables):
            return
        if version == 1:
            self._migrate_v1(directory)
            return
        raise SchemaError(
            f"kb.sqlite has schema version {version}, this code needs {SCHEMA_VERSION}: it was made by another version. "
            "Move the kb folder away and run sync.py again."
        )

    def _migrate_v1(self, directory):
        """v1 (one snapshot per ISO week) to v2 (day and period). The folder is copied to <name>.v1.bak first; the change is one
        transaction, so a failure leaves the v1 database as it was."""
        backup = directory.parent / f"{directory.name}.v1.bak"
        if not backup.exists():
            shutil.copytree(directory, backup)
        with self.db:
            self.db.execute("begin immediate")
            self.db.execute("alter table snapshots rename to snapshots_v1")
            self.db.execute(f"create table snapshots {SNAPSHOTS}")
            self.db.execute(
                "insert into snapshots (repo_id, day, period, rank, stars, gain, captured) "
                "select repo_id, captured, 'w', rank, stars, week_gain, captured from snapshots_v1"
            )
            self.db.execute("drop table snapshots_v1")
            self.db.execute("alter table repos add column tier integer not null default 1")
```

`.gitignore`: add `kb.v1.bak/` under the `kb/` line.

- [ ] **Step 4: Run the migration tests, then the suite**

Run: `.venv-kb/Scripts/python -m pytest tests/test_migration.py -q` then `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ghkb/store.py .gitignore tests/test_migration.py
git commit -m "feat: migrate a v1 database to schema v2 in one transaction, with a backup"
```

---

### Task 3: Spike: does a running server see vectors another process wrote?

Not product code. The answer decides whether the full backfill needs the server stopped (spec section 10, item 1). Do it before Task 8.

**Files:** a script outside the repository (any temporary folder); then edit the spec.

- [ ] **Step 1: Write the script** (`spike_chroma.py`, outside the repo)

```python
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

sys.path.insert(0, r"E:\dev\projects\ghkb")
from ghkb.store import Store

MODEL = "intfloat/multilingual-e5-base"
d = Path(tempfile.mkdtemp()) / "kb"


def row(i):
    return {"repo_id": i, "full_name": f"a/r{i}", "owner": "a", "name": f"r{i}", "url": "u", "first_seen": "2026-10-14"}


def chunk(i, text):
    return {"id": f"{i}:meta:0", "repo_id": i, "kind": "meta", "n": 0, "full_name": f"a/r{i}", "url": "u", "section": None, "key": [], "text": text}


server = Store(d, MODEL, shared=True)  # opened first and kept open, like server.py
server.upsert_repo(row(1))
server.replace_repo_chunks(1, [chunk(1, "alpha")], [[1.0, 0.0]], "s")
print("before:", server.search_dense([0.0, 1.0], 5), server.search_fts('"beta"', 5))

writer = textwrap.dedent('''
    import sys
    sys.path.insert(0, r"E:\\dev\\projects\\ghkb")
    from pathlib import Path
    from ghkb.store import Store
    s = Store(Path(sys.argv[1]), "intfloat/multilingual-e5-base")
    s.upsert_repo({"repo_id": 2, "full_name": "a/r2", "owner": "a", "name": "r2", "url": "u", "first_seen": "2026-10-14"})
    s.replace_repo_chunks(2, [{"id": "2:meta:0", "repo_id": 2, "kind": "meta", "n": 0, "full_name": "a/r2", "url": "u",
                               "section": None, "key": [], "text": "beta"}], [[0.0, 1.0]], "s")
    s.close()
''')
subprocess.run([sys.executable, "-c", writer, str(d)], check=True)
print("after :", server.search_dense([0.0, 1.0], 5), server.search_fts('"beta"', 5))
```

- [ ] **Step 2: Run it with the KB venv**

Run: `.venv-kb/Scripts/python <path-to>/spike_chroma.py`
Read the two lines. If `after` shows `2:meta:0` in the dense list, the open server sees the new vectors. If the dense list lacks it while FTS has it, the server needs a restart (or a reload endpoint) after a backfill. If it raises, record the error text.

- [ ] **Step 3: Record the finding in the spec**

Edit `docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md`, section 10 item 1: keep its first sentence, replace "(unverified)" and "Test early (rollout step 1)." with the observed result and the consequence (for example: "Verified 2026-10-14: the open server does not see the vectors; stop the server during a backfill and restart it afterwards."). If the answer is "it does see them", delete the risk and the sentence about stopping the server.

- [ ] **Step 4: Commit**

```bash
git add docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md
git commit -m "docs: record whether a running server sees vectors written by another process"
```

---

### Task 4: Parser for daily pages, lenient mode, and the `gain` key

**Files:**
- Modify: `ghkb/trending.py`, `sync.py`, `tests/helpers_gh.py`, `tests/test_trending.py`, `tests/test_live_trending.py:16`
- Create: `tests/fixtures/trending_daily.html`

**Interfaces:**
- Produces: `parse_trending(page, period="weekly", strict=True) -> list[{"full_name","description","language","stars","gain","rank"}]`; `period` is `daily`, `weekly` or `monthly`. Lenient (`strict=False`) never raises: unreadable articles are skipped (their rank slot is kept) and a page with no article returns `[]`. `fetch_trending(web)` unchanged but items now carry `gain`.
- Consumes: nothing.

- [ ] **Step 1: Make the fake page builders take the phrase** (`tests/helpers_gh.py`)

Change `def article(full_name, description, language, stars, gain):` to `def article(full_name, description, language, stars, gain, phrase="this week"):`, the line `{gain:,} stars this week` to `{gain:,} stars {phrase}`, and replace `trending_page`:

```python
def trending_page(rows, phrase="this week"):
    """rows: (full_name, description, language, stars, gain); phrase: the text after the gain ("this week" or "today")"""
    return "<html><body>" + "".join(article(*r, phrase=phrase) for r in rows) + "</body></html>"
```

- [ ] **Step 2: Save a real archived fixture**

Run (from the repository root):

```bash
.venv-kb/Scripts/python - <<'EOF'
import re
from pathlib import Path

import httpx

page = httpx.get("https://web.archive.org/web/20241001id_/https://github.com/trending", follow_redirects=True, timeout=90).text
arts = re.findall(r'<article class="Box-row">.*?</article>', page, re.S)[:3]
assert len(arts) == 3, len(arts)
Path("tests/fixtures/trending_daily.html").write_text("<html><body>" + "\n".join(arts) + "</body></html>", encoding="utf-8")
EOF
```
Expected: the file exists with three articles; its first repository is `mediar-ai/screenpipe`.

- [ ] **Step 3: Update and add the parser tests** (`tests/test_trending.py`)

Replace `week_gain` with `gain` in the three dicts of `test_the_page_parses_into_ranked_repositories`; add `from helpers_gh import trending_page` after the `pytest` import and append:

```python
DAILY = (Path(__file__).parent / "fixtures" / "trending_daily.html").read_text(encoding="utf-8")


def test_a_daily_page_reads_stars_today_and_a_weekly_reader_refuses_it():
    page = trending_page([("acme/widget", "A widget", "Rust", 500, 30), ("octo/skills", None, None, 900, 20)], phrase="today")
    assert [(r["full_name"], r["gain"], r["rank"]) for r in parse_trending(page, "daily")] == [("acme/widget", 30, 1), ("octo/skills", 20, 2)]
    with pytest.raises(SourceBroken):
        parse_trending(page)  # weekly is the default


def test_lenient_mode_skips_what_it_cannot_read_and_never_raises():
    page = trending_page([("acme/widget", "A widget", "Rust", 500, 30), ("octo/skills", "S", "Shell", 900, 20)], phrase="today")
    broken = page.replace("30 stars today", "", 1)
    rows = parse_trending(broken, "daily", strict=False)
    assert [(r["full_name"], r["rank"]) for r in rows] == [("octo/skills", 2)]  # the rank is the position on the page
    assert parse_trending("<html>maintenance</html>", "daily", strict=False) == [] and parse_trending("", "daily", strict=False) == []
    with pytest.raises(SourceBroken):
        parse_trending(broken, "daily")


def test_an_archived_daily_page_from_2024_parses():
    rows = parse_trending(DAILY, "daily")
    assert len(rows) == 3 and rows[0]["full_name"] == "mediar-ai/screenpipe"
    assert all(r["gain"] > 0 and r["stars"] > 0 for r in rows)
```

`tests/test_live_trending.py:16`: `r["week_gain"]` becomes `r["gain"]`.

- [ ] **Step 4: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_trending.py -q`
Expected: FAIL (`parse_trending` takes no `period`).

- [ ] **Step 5: Implement in `ghkb/trending.py`**

Replace the `WEEK` regex line with:

```python
GAINS = {  # the text after the gain number, by period
    "daily": re.compile(r"([\d,]+)\s+stars\s+today"),
    "weekly": re.compile(r"([\d,]+)\s+stars\s+this\s+week"),
    "monthly": re.compile(r"([\d,]+)\s+stars\s+this\s+month"),
}
```

and replace `parse_trending`:

```python
def parse_trending(page: str, period: str = "weekly", strict: bool = True) -> list[dict]:
    """Strict (the live sync): any surprise raises SourceBroken. Lenient (the archive backfill): unreadable articles are skipped
    and a page with none returns [], because old pages are best effort."""
    gain_re = GAINS[period]
    articles = ARTICLE.findall(page or "")
    if not articles:
        if not strict:
            return []
        raise SourceBroken("the trending page has no repositories (its markup changed, or GitHub answered something else)")
    out, bad = [], 0
    for rank, art in enumerate(articles, 1):
        name, stars, gain = NAME.search(art), STARS.search(art), gain_re.search(art)
        if not (name and stars and gain):
            bad += 1
            continue
        desc, lang = DESC.search(art), LANG.search(art)
        out.append({
            "full_name": name.group(1),
            "description": html.unescape(re.sub(r"\s+", " ", desc.group(1))).strip() if desc else None,
            "language": lang.group(1).strip() if lang else None,
            "stars": _int(stars.group(1)), "gain": _int(gain.group(1)), "rank": rank,
        })
    if bad and strict:
        raise SourceBroken(f"{bad} of {len(articles)} repositories on the trending page lack a name, star count or weekly gain")
    return out
```

- [ ] **Step 6: Follow the rename in `sync.py`**

`process`: `item["week_gain"]` becomes `item["gain"]` in the `put_snapshot` call; `dry_run`: `{item['week_gain']}` becomes `{item['gain']}`.

- [ ] **Step 7: Run the suite**

Run: `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add ghkb/trending.py sync.py tests/
git commit -m "feat: parse daily trending pages, with a lenient mode for archived pages"
```

---

### Task 5: Wayback client

**Files:**
- Create: `ghkb/wayback.py`, `tests/test_wayback.py`

**Interfaces:**
- Produces: `wayback_client(transport=None) -> httpx.Client`; `cdx_stamps(client, start, end, sleep=time.sleep) -> list[str]` (14-digit stamps, one per archived day, oldest first, `start` and `end` are `YYYY-MM-DD`); `fetch_capture(client, stamp, sleep=time.sleep) -> str`; `stamp_day(stamp) -> "YYYY-MM-DD"`; `WaybackError`.
- Consumes: nothing.

- [ ] **Step 1: Write the failing tests** (`tests/test_wayback.py`)

```python
import httpx
import pytest

from ghkb.wayback import CDX, WaybackError, cdx_stamps, fetch_capture, stamp_day, wayback_client


def client(handler):
    return wayback_client(httpx.MockTransport(handler))


def test_the_index_lists_one_stamp_per_day_and_asks_for_collapsed_200s():
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json=[["timestamp"], ["20241001120000"], ["20241002130000"]])

    assert cdx_stamps(client(handler), "2024-10-01", "2024-10-31") == ["20241001120000", "20241002130000"]
    p = seen[0].params
    assert str(seen[0]).startswith(CDX) and p["url"] == "github.com/trending" and p["from"] == "20241001" and p["to"] == "20241031"
    assert p["collapse"] == "timestamp:8" and p["filter"] == "statuscode:200" and p["output"] == "json"


def test_an_empty_index_is_an_empty_list():
    assert cdx_stamps(client(lambda r: httpx.Response(200, text="")), "2024-10-01", "2024-10-31") == []


def test_a_temporary_failure_is_retried_with_a_growing_wait():
    answers = iter([503, 429, 200])
    sleeps = []

    def handler(request):
        status = next(answers)
        return httpx.Response(status, text="<html>page</html>")

    assert fetch_capture(client(handler), "20241001120000", sleep=sleeps.append) == "<html>page</html>"
    assert sleeps == [2.0, 4.0]


def test_it_gives_up_after_four_tries():
    sleeps = []
    with pytest.raises(WaybackError, match="503"):
        fetch_capture(client(lambda r: httpx.Response(503)), "20241001120000", sleep=sleeps.append)
    assert sleeps == [2.0, 4.0, 8.0]


def test_a_permanent_failure_is_not_retried():
    sleeps = []
    with pytest.raises(WaybackError, match="404"):
        fetch_capture(client(lambda r: httpx.Response(404)), "20241001120000", sleep=sleeps.append)
    assert sleeps == []


def test_a_stamp_that_is_not_fourteen_digits_never_reaches_a_url():
    asked = []
    with pytest.raises(ValueError):
        fetch_capture(client(lambda r: asked.append(r) or httpx.Response(200, text="x")), "2024/../x")
    assert asked == []


def test_the_day_of_a_stamp():
    assert stamp_day("20241001120000") == "2024-10-01"
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_wayback.py -q`
Expected: FAIL (`ghkb.wayback` does not exist).

- [ ] **Step 3: Implement** (`ghkb/wayback.py`)

```python
"""Archived copies of GitHub's trending page from the Wayback Machine. Read-only, no credentials."""
import re
import time

import httpx

CDX = "https://web.archive.org/cdx/search/cdx"
RAW = "https://web.archive.org/web/{ts}id_/https://github.com/trending"  # id_: the page as archived, without the toolbar
UA = "ghkb/1.0"
STAMP = re.compile(r"^\d{14}\Z")
RETRY = (429, 502, 503, 504)


class WaybackError(RuntimeError):
    """The archive did not give a usable answer."""


def wayback_client(transport=None) -> httpx.Client:
    """Redirects are followed: the archive answers a date with a redirect to the nearest capture."""
    return httpx.Client(headers={"User-Agent": UA}, timeout=60, follow_redirects=True, transport=transport)


def _get(client, url, sleep, params=None, tries=4, wait=2.0):
    last = "no attempt"
    for i in range(tries):
        try:
            r = client.get(url, params=params)
        except httpx.TransportError as e:
            last = repr(e)
        else:
            if r.status_code == 200:
                return r
            if r.status_code not in RETRY:
                raise WaybackError(f"{url}: HTTP {r.status_code}")
            last = f"HTTP {r.status_code}"
        if i < tries - 1:
            sleep(wait * 2**i)
    raise WaybackError(f"{url}: {last} after {tries} tries")


def cdx_stamps(client, start, end, sleep=time.sleep) -> list[str]:
    """One 14-digit capture stamp per day that has a 200 capture of /trending between the two dates (YYYY-MM-DD)."""
    r = _get(client, CDX, sleep, params={
        "url": "github.com/trending", "from": start.replace("-", ""), "to": end.replace("-", ""),
        "output": "json", "fl": "timestamp", "filter": "statuscode:200", "collapse": "timestamp:8",
    })
    if not r.text.strip():
        return []
    try:
        rows = r.json()[1:]  # the first row is the header
    except ValueError as e:
        raise WaybackError(f"the archive index is not JSON: {e}") from e
    return [row[0] for row in rows if row and STAMP.match(row[0])]


def fetch_capture(client, stamp, sleep=time.sleep) -> str:
    if not STAMP.match(stamp):
        raise ValueError(f"not a capture stamp: {stamp!r}")
    return _get(client, RAW.format(ts=stamp), sleep).text


def stamp_day(stamp) -> str:
    return f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
```

- [ ] **Step 4: Run, then commit**

Run: `.venv-kb/Scripts/python -m pytest tests/test_wayback.py -q`
Expected: PASS.

```bash
git add ghkb/wayback.py tests/test_wayback.py
git commit -m "feat: Wayback Machine client for archived trending pages, with backoff"
```

---

### Task 6: Store helpers for the backfill, and tier promotion

**Files:**
- Modify: `ghkb/store.py`, `sync.py` (weekly repositories become tier 1)
- Create: `tests/test_store_backfill.py`
- Test: `tests/test_sync.py`

**Interfaces:**
- Produces on `Store`:
  - `put_trend_day(day, items, status, error=None)`: replaces that day's `trend_raw` rows and sets its `backfill_days` status in one transaction; `items` are parser dicts (`rank`, `full_name`, `gain`, `stars`, `description`, `language`).
  - `day_status() -> {day: status}`; `unresolved_names() -> [str]` (distinct ignoring case, sorted ignoring case).
  - `adopt_raw(full_name, repo_id) -> int`: staged rows of that name become `d` snapshots (merged on conflict: lower rank, higher stars and gain), staged rows removed, `first_seen` lowered to the earliest day, `last_trended` raised to the ISO week of the latest day; returns the number of days.
  - `drop_raw(full_name)`; `promote_tiers(min_days, max_rank) -> int` (rows promoted).
  - `repos_to_index() -> [repo dict]` (every repository with `sig` null, by `repo_id`).
  - `repos_without_readme(limit, skip_week=None)` now lists tier 1 only.
- Consumes: `iso_week`, snapshots (Task 1).

- [ ] **Step 1: Write the failing tests** (`tests/test_store_backfill.py`)

```python
from datetime import date

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from helpers_kb import repo  # noqa: E402

from ghkb.store import Store, iso_week  # noqa: E402


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "kb", "intfloat/multilingual-e5-base")


def raw(rank, name, gain=10, stars=100):
    return {"rank": rank, "full_name": name, "gain": gain, "stars": stars, "description": "d", "language": "Rust"}


def test_a_day_is_stored_with_its_status_and_a_second_write_replaces_it(store):
    store.put_trend_day("2026-09-01", [raw(1, "acme/a"), raw(2, "acme/b")], "ok")
    store.put_trend_day("2026-09-01", [raw(1, "acme/a")], "ok")
    assert store.day_status() == {"2026-09-01": "ok"} and store.unresolved_names() == ["acme/a"]
    store.put_trend_day("2026-09-02", [], "bad", "no repositories parsed")
    assert store.day_status() == {"2026-09-01": "ok", "2026-09-02": "bad"}


def test_unresolved_names_ignore_case_and_come_back_sorted(store):
    store.put_trend_day("2026-09-01", [raw(1, "Acme/Widget"), raw(2, "octo/skills")], "ok")
    store.put_trend_day("2026-09-02", [raw(1, "acme/widget")], "ok")
    assert store.unresolved_names() == ["Acme/Widget", "octo/skills"]


def test_adopting_a_name_turns_its_rows_into_daily_snapshots_and_dates_the_repository(store):
    store.upsert_repo(repo(1, "acme/widget", first_seen="2026-09-10", tier=0))
    store.put_trend_day("2026-09-01", [raw(3, "acme/widget", 30, 500)], "ok")
    store.put_trend_day("2026-09-02", [raw(1, "Acme/Widget", 25, 520)], "ok")
    assert store.adopt_raw("acme/widget", 1) == 2
    assert store.unresolved_names() == []
    assert [(s["day"], s["period"], s["rank"], s["gain"], s["stars"]) for s in store.snapshots(1)] == [
        ("2026-09-02", "d", 1, 25, 520), ("2026-09-01", "d", 3, 30, 500)]
    r = store.get_repo(1)
    assert r["first_seen"] == "2026-09-01" and r["last_trended"] == iso_week(date(2026, 9, 2))


def test_adopting_old_days_never_moves_last_trended_back(store):
    store.upsert_repo(repo(1, "acme/widget", last_trended="2026-W42"))
    store.put_trend_day("2025-01-06", [raw(1, "acme/widget")], "ok")
    store.adopt_raw("acme/widget", 1)
    assert store.get_repo(1)["last_trended"] == "2026-W42" and store.get_repo(1)["first_seen"] == "2025-01-06"


def test_two_names_of_one_repository_merge_into_one_history_with_the_better_rank(store):
    store.upsert_repo(repo(1, "acme/new"))
    store.put_trend_day("2026-09-01", [raw(5, "acme/old", 10, 90)], "ok")
    store.adopt_raw("acme/old", 1)
    store.put_trend_day("2026-09-01", [raw(2, "acme/new", 20, 95)], "ok")  # the same day, under the new name
    store.put_trend_day("2026-09-02", [raw(1, "acme/new", 40, 100)], "ok")
    store.adopt_raw("acme/new", 1)
    assert [(s["day"], s["rank"], s["gain"], s["stars"]) for s in store.snapshots(1)] == [("2026-09-02", 1, 40, 100), ("2026-09-01", 2, 20, 95)]


def test_dropping_a_name_removes_its_rows_only(store):
    store.put_trend_day("2026-09-01", [raw(1, "ghost/gone"), raw(2, "acme/a")], "ok")
    store.drop_raw("Ghost/Gone")
    assert store.unresolved_names() == ["acme/a"]


def test_promotion_follows_days_rank_and_weekly_lists_and_never_demotes(store):
    for i, name in enumerate(["a/two", "a/top", "a/low", "a/week", "a/kept"], 1):
        store.upsert_repo(repo(i, name, tier=0))
    for day in ("2026-09-01", "2026-09-02"):
        store.put_snapshot(1, day, "d", 20, 1, 1, day)                    # two days, a low rank
    store.put_snapshot(2, "2026-09-01", "d", 10, 1, 1, "2026-09-01")      # one day, rank at the limit
    store.put_snapshot(3, "2026-09-01", "d", 11, 1, 1, "2026-09-01")      # one day, one past it
    store.put_snapshot(4, "2026-09-01", "w", 30, 1, 1, "2026-09-01")      # on a weekly list
    store.upsert_repo({"repo_id": 5, "tier": 1})                          # already tier 1, no snapshots
    assert store.promote_tiers(min_days=2, max_rank=10) == 3
    assert {r["repo_id"]: r["tier"] for r in store.all_repos()} == {1: 1, 2: 1, 3: 0, 4: 1, 5: 1}
    assert store.promote_tiers(2, 10) == 0


def test_the_readme_repair_list_skips_light_repositories(store):
    store.upsert_repo(repo(1, "a/full", tier=1))
    store.upsert_repo(repo(2, "a/light", tier=0))
    assert [r["repo_id"] for r in store.repos_without_readme(10)] == [1]


def test_repositories_without_chunks_are_listed_for_indexing(store):
    store.upsert_repo(repo(1, "a/x"))
    store.upsert_repo(repo(2, "a/y", sig="s"))
    assert [r["repo_id"] for r in store.repos_to_index()] == [1]
```

Append to `tests/test_sync.py` (add `from helpers_kb import repo` next to its `HashEmbedder` import):

```python
def test_a_light_repository_that_trends_this_week_becomes_tier_one_and_gets_its_readme(root, gh):
    emb = HashEmbedder()
    light = Store(root / "kb", emb.model_name)
    light.upsert_repo(repo(10, "acme/widget", tier=0))
    light.close()
    assert run(root, gh, emb) == 0
    widget = store_of(root, emb).get_repo(10)
    assert widget["tier"] == 1 and widget["readme_sha"] == "sha-10"
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_store_backfill.py tests/test_sync.py -q`
Expected: FAIL (methods missing; the sync test fails on `tier`).

- [ ] **Step 3: Implement in `ghkb/store.py`**

In `repos_without_readme` change the SQL to add `tier = 1`:

```python
        rows = self.db.execute(
            "select * from repos where tier = 1 and readme_sha is null and (? is null or last_trended is null or last_trended != ?) "
            "order by repo_id limit ?",
            (skip_week, skip_week, limit),
        )
```

Add a section after the snapshots methods:

```python
    # -- backfill staging -----------------------------------------------------------------------------------------------
    def put_trend_day(self, day, items, status, error=None) -> None:
        """One archived day: its parsed rows and its status in one transaction, so a crash never leaves rows without a status."""
        with self.db:
            self.db.execute("delete from trend_raw where day = ?", (day,))
            self.db.executemany(
                "insert into trend_raw (day, rank, full_name, gain, stars, description, language) "
                "values (:day, :rank, :full_name, :gain, :stars, :description, :language)",
                [{**item, "day": day} for item in items],
            )
            self.db.execute(
                "insert into backfill_days (day, status, n_items, error) values (?, ?, ?, ?) "
                "on conflict(day) do update set status = excluded.status, n_items = excluded.n_items, error = excluded.error",
                (day, status, len(items), error),
            )

    def day_status(self) -> dict[str, str]:
        return {r["day"]: r["status"] for r in self.db.execute("select day, status from backfill_days")}

    def unresolved_names(self) -> list[str]:
        rows = self.db.execute("select min(full_name) as name from trend_raw group by lower(full_name) order by lower(min(full_name))")
        return [r["name"] for r in rows]

    def adopt_raw(self, full_name, repo_id) -> int:
        """The staged rows of one name become daily snapshots of the repository (two names of one repository merge: lower rank,
        higher stars and gain). first_seen drops to the earliest day, last_trended rises to the latest day's ISO week."""
        with self.db:
            days = self.db.execute("select count(distinct day) from trend_raw where full_name = ? collate nocase", (full_name,)).fetchone()[0]
            self.db.execute(
                "insert into snapshots (repo_id, day, period, rank, stars, gain, captured) "
                "select ?, day, 'd', min(rank), max(stars), max(gain), day from trend_raw where full_name = ? collate nocase group by day "
                "on conflict(repo_id, day, period) do update set rank = min(rank, excluded.rank), "
                "stars = max(stars, excluded.stars), gain = max(gain, excluded.gain)",
                (repo_id, full_name),
            )
            self.db.execute("delete from trend_raw where full_name = ? collate nocase", (full_name,))
            self.db.execute(
                "update repos set first_seen = min(first_seen, coalesce((select min(day) from snapshots where repo_id = repos.repo_id), first_seen)) "
                "where repo_id = ?", (repo_id,),
            )
            last = self.db.execute("select max(day) from snapshots where repo_id = ?", (repo_id,)).fetchone()[0]
            if last:
                week = iso_week(date.fromisoformat(last))
                self.db.execute("update repos set last_trended = ? where repo_id = ? and (last_trended is null or last_trended < ?)", (week, repo_id, week))
        return days

    def drop_raw(self, full_name) -> None:
        with self.db:
            self.db.execute("delete from trend_raw where full_name = ? collate nocase", (full_name,))

    def promote_tiers(self, min_days, max_rank) -> int:
        """Tier 1 for repositories on a weekly list, on at least min_days distinct days, or ranked max_rank or better. Never demotes."""
        with self.db:
            cur = self.db.execute(
                "update repos set tier = 1 where tier = 0 and repo_id in ("
                "select repo_id from snapshots group by repo_id "
                "having sum(period = 'w') > 0 or count(distinct day) >= ? or min(rank) <= ?)",
                (min_days, max_rank),
            )
        return cur.rowcount

    def repos_to_index(self) -> list[dict]:
        return [_repo(r) for r in self.db.execute("select * from repos where sig is null order by repo_id")]
```

- [ ] **Step 4: Implement in `sync.py`**

In `process`, add `"tier": 1` to the upsert:

```python
    store.upsert_repo({**repo, "last_trended": week, "tier": 1, **({} if old else {"first_seen": today.isoformat()})})
```

- [ ] **Step 5: Run the suite, then commit**

Run: `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS.

```bash
git add ghkb/store.py sync.py tests/
git commit -m "feat: backfill staging, tier promotion and README repair limited to tier 1"
```

---

### Task 7: Batched ingest

**Files:**
- Modify: `ghkb/ingest.py`
- Test: `tests/test_ingest.py`

**Interfaces:**
- Produces: `ingest_batch(store, embedder, repos) -> {"ingested": int, "unchanged": int, "failed": [{"repo_id", "error"}]}`: one embedding call for all repositories that need it; a failing repository does not stop the others and keeps its old signature (so it is retried).
- Consumes: `build_chunks`, `signature` (existing).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_ingest.py`; add `ingest_batch` to the existing `from ghkb.ingest import ...` line)

```python
def test_a_batch_embeds_in_one_call_and_a_second_pass_does_nothing(kit):
    store, emb = kit
    calls = []
    real = emb.embed_passages
    emb.embed_passages = lambda texts: calls.append(len(texts)) or real(texts)
    repos = store.all_repos()
    out = ingest_batch(store, emb, repos)
    n = sum(len(build_chunks(r)) for r in repos)
    assert out == {"ingested": 3, "unchanged": 0, "failed": []} and store.count() == n and calls == [n]
    assert ingest_batch(store, emb, store.all_repos()) == {"ingested": 0, "unchanged": 3, "failed": []} and calls == [n, 0]


def test_one_failing_repository_in_a_batch_does_not_stop_the_others(kit, monkeypatch):
    store, emb = kit
    real = store.replace_repo_chunks

    def flaky(repo_id, *args):
        if repo_id == 2:
            raise RuntimeError("boom")
        return real(repo_id, *args)

    monkeypatch.setattr(store, "replace_repo_chunks", flaky)
    out = ingest_batch(store, emb, store.all_repos())
    assert out["ingested"] == 2 and [f["repo_id"] for f in out["failed"]] == [2] and "boom" in out["failed"][0]["error"]
    assert store.get_repo(2)["sig"] is None and store.get_repo(1)["sig"]
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_ingest.py -q`
Expected: FAIL (`ingest_batch` missing).

- [ ] **Step 3: Implement** (append to `ghkb/ingest.py`)

```python
def ingest_batch(store, embedder, repos) -> dict:
    """ingest_repo for many repositories with one embedding call: a repository with no README has a single short chunk, and a
    call each would waste the model's batch. A failure is reported and leaves that repository's old signature, so it is retried."""
    todo = []
    for repo in repos:
        chunks = build_chunks(repo)
        sig = signature(chunks, embedder.model_name)
        if repo.get("sig") != sig:
            todo.append((repo, chunks, sig))
    vectors = embedder.embed_passages([c["text"] for _, chunks, _ in todo for c in chunks])
    done, failed, at = 0, [], 0
    for repo, chunks, sig in todo:
        try:
            store.replace_repo_chunks(repo["repo_id"], chunks, vectors[at:at + len(chunks)], sig)
            done += 1
        except Exception as e:  # noqa: BLE001 - one bad repository must not block the rest
            failed.append({"repo_id": repo["repo_id"], "error": repr(e)})
        at += len(chunks)
    return {"ingested": done, "unchanged": len(repos) - len(todo), "failed": failed}
```

- [ ] **Step 4: Run, then commit**

Run: `.venv-kb/Scripts/python -m pytest tests/test_ingest.py -q`
Expected: PASS.

```bash
git add ghkb/ingest.py tests/test_ingest.py
git commit -m "feat: ingest many repositories with one embedding call"
```

---

### Task 8: `backfill.py`

**Files:**
- Create: `backfill.py`, `tests/helpers_wb.py`, `tests/test_backfill.py`
- Modify: `ghkb/config.py`

**Interfaces:**
- Produces: `backfill.backfill(root=ROOT, web=None, wayback=None, api=None, embedder=None, today=None, since=None, limit=None, delay=WAYBACK_DELAY, sleep=time.sleep) -> int` (exit code); `backfill.dry_run(root=ROOT, wayback=None, today=None, since=None, out=print, sleep=time.sleep) -> int`; `backfill.main(argv=None)`; stage functions `crawl`, `resolve`, `enrich`, `index_all`, `run_stages`. Config constants `BACKFILL_DAYS`, `WAYBACK_DELAY`, `BACKFILL_BATCH`, `TIER_MIN_DAYS`, `TIER_MAX_RANK`.
- Consumes: Tasks 4 to 7; from `sync`: `Busy`, `EXIT`, `_index`, `_log`, `_set_readme`, `locked`, `now`.

- [ ] **Step 1: Add the constants** (`ghkb/config.py`, after `REPAIR_MAX`)

```python
# backfill (spec 2026-10-14)
BACKFILL_DAYS = 730   # how far back the default crawl goes
WAYBACK_DELAY = 1.5   # s between archived pages
BACKFILL_BATCH = 64   # repositories embedded per call when they have no README
TIER_MIN_DAYS = 2     # days trended that make a repository tier 1
TIER_MAX_RANK = 10    # best rank that makes a repository tier 1
```

- [ ] **Step 2: The fake archive** (`tests/helpers_wb.py`)

```python
"""A fake Wayback Machine for the backfill tests: the CDX index and archived trending pages behind one httpx.MockTransport."""
import re

import httpx


class FakeWayback:
    def __init__(self):
        self.captures = {}  # 14-digit stamp -> page html
        self.fail = {}      # stamp -> status to answer instead of the page
        self.requests = []  # every URL asked for

    def transport(self):
        return httpx.MockTransport(self.handle)

    def handle(self, request):
        self.requests.append(str(request.url))
        if request.url.path == "/cdx/search/cdx":
            lo, hi = request.url.params["from"], request.url.params["to"]
            rows = [[s] for s in sorted(self.captures) if lo <= s[:8] <= hi]
            return httpx.Response(200, json=[["timestamp"], *rows]) if rows else httpx.Response(200, text="")
        m = re.fullmatch(r"/web/(\d{14})id_/https://github\.com/trending", request.url.path)
        if not m or m.group(1) not in self.captures:
            return httpx.Response(404)
        if m.group(1) in self.fail:
            return httpx.Response(self.fail[m.group(1)], text="failure")
        return httpx.Response(200, text=self.captures[m.group(1)])
```

- [ ] **Step 3: Write the failing tests** (`tests/test_backfill.py`)

```python
import json
from datetime import date

import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

import backfill  # noqa: E402
import sync  # noqa: E402
from helpers_gh import FakeGitHub, trending_page  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402
from helpers_wb import FakeWayback  # noqa: E402

from ghkb.github import api_client, web_client  # noqa: E402
from ghkb.store import Store, iso_week  # noqa: E402
from ghkb.wayback import wayback_client  # noqa: E402

TODAY = date(2026, 9, 3)
D1, D2 = "20260901120000", "20260902120000"
README = "# Widget\n\nA widget toolkit that renders things.\n\n## Usage\n\n" + "Call widget() to get a gadget. " * 12 + "\n"


@pytest.fixture
def gh():
    g = FakeGitHub()
    g.add_repo("acme/widget", 10, "A widget toolkit", "Rust", ["cli"], 500, README)
    g.add_repo("octo/skills", 11, "Skills for engineers", "Shell", [], 900, "# Skills\n\n" + "Plenty of useful skills here. " * 12)
    return g


@pytest.fixture
def wb():
    w = FakeWayback()
    w.captures[D1] = trending_page([("acme/widget", "A widget toolkit", "Rust", 500, 30), ("octo/skills", "Skills for engineers", "Shell", 900, 20)], phrase="today")
    w.captures[D2] = trending_page([("acme/widget", "A widget toolkit", "Rust", 520, 25)], phrase="today")
    return w


@pytest.fixture
def root(tmp_path):
    return tmp_path


@pytest.fixture(autouse=True)
def rank_alone_never_makes_tier_one(monkeypatch):
    monkeypatch.setattr(backfill, "TIER_MAX_RANK", 0)  # here only two days on the page promote a repository


def run(root, gh, wb, emb, **kw):
    return backfill.backfill(root, web=web_client(gh.transport()), wayback=wayback_client(wb.transport()), api=api_client("tok", gh.transport()),
                             embedder=emb, today=TODAY, delay=0, sleep=lambda s: None, **kw)


def status(root):
    return json.loads((root / "status.json").read_text(encoding="utf-8"))


def test_a_first_run_stores_history_for_every_repository_and_indexes_by_tier(root, gh, wb):
    emb = HashEmbedder()
    assert run(root, gh, wb, emb) == 0
    store = Store(root / "kb", emb.model_name)
    widget, skills = store.get_repo(10), store.get_repo(11)
    assert (widget["tier"], skills["tier"]) == (1, 0)
    assert widget["readme_sha"] == "sha-10" and skills["readme_sha"] is None  # a light repository's README is never fetched
    assert {c["kind"] for c in store.repo_chunks(10)} == {"meta", "readme"} and {c["kind"] for c in store.repo_chunks(11)} == {"meta"}
    assert [(s["day"], s["period"], s["rank"], s["gain"], s["stars"]) for s in store.snapshots(10)] == [
        ("2026-09-02", "d", 1, 25, 520), ("2026-09-01", "d", 1, 30, 500)]
    assert widget["first_seen"] == "2026-09-01" and widget["last_trended"] == iso_week(date(2026, 9, 2))
    assert store.day_status() == {"2026-09-01": "ok", "2026-09-02": "ok"} and store.unresolved_names() == []
    s = status(root)
    assert s["state"] == "idle" and s["stage"] is None and s["repos_total"] == 2 and s["last_ok"] and s["failed"] == 0


def test_a_second_run_asks_the_archive_for_its_index_only_and_embeds_nothing(root, gh, wb):
    emb = HashEmbedder()
    run(root, gh, wb, emb)
    embedded, calls, asked = emb.embedded, gh.api_calls, len(wb.requests)
    assert run(root, gh, wb, emb) == 0
    assert emb.embedded == embedded and gh.api_calls == calls and len(wb.requests) == asked + 1  # the index, and no page


def test_a_limit_reads_the_newest_days_first_and_a_later_run_promotes_what_it_now_sees_twice(root, gh, wb):
    emb = HashEmbedder()
    assert run(root, gh, wb, emb, limit=1) == 0
    store = Store(root / "kb", emb.model_name)
    assert store.day_status() == {"2026-09-02": "ok"} and store.get_repo(10)["tier"] == 0 and store.get_repo(10)["readme_sha"] is None
    store.close()
    assert run(root, gh, wb, emb, limit=1) == 0
    widget = Store(root / "kb", emb.model_name).get_repo(10)
    assert widget["tier"] == 1 and widget["readme_sha"] == "sha-10"


def test_a_page_that_is_not_the_trending_page_is_a_bad_day_and_stores_nothing(root, gh, wb):
    wb.captures[D1] = "<html><body>maintenance</body></html>"
    emb = HashEmbedder()
    assert run(root, gh, wb, emb) == 0
    store = Store(root / "kb", emb.model_name)
    assert store.day_status() == {"2026-09-01": "bad", "2026-09-02": "ok"} and store.get_repo(11) is None


def test_a_page_that_cannot_be_fetched_is_left_for_the_next_run(root, gh, wb):
    wb.fail[D1] = 503
    emb = HashEmbedder()
    assert run(root, gh, wb, emb) == 1
    assert Store(root / "kb", emb.model_name).day_status() == {"2026-09-02": "ok"} and status(root)["state"] == "failed"
    wb.fail.clear()
    assert run(root, gh, wb, emb) == 0
    assert Store(root / "kb", emb.model_name).day_status() == {"2026-09-01": "ok", "2026-09-02": "ok"}


def test_names_that_no_longer_exist_are_dropped_and_a_renamed_repository_keeps_one_row(root, gh, wb):
    gh.add_repo("acme/old", 10, "A widget toolkit", "Rust", ["cli"], 500, README)
    gh.add_repo("acme/new", 10, "A widget toolkit", "Rust", ["cli"], 520, README)  # same id, other name
    wb.captures[D1] = trending_page([("acme/old", "w", "Rust", 500, 30), ("ghost/gone", "x", None, 5, 1), ("bad name", "x", None, 5, 1)], phrase="today")
    wb.captures[D2] = trending_page([("acme/new", "w", "Rust", 520, 25)], phrase="today")
    emb = HashEmbedder()
    assert run(root, gh, wb, emb) == 0
    store = Store(root / "kb", emb.model_name)
    assert store.repo_count() == 1 and store.get_repo(10)["tier"] == 1 and store.unresolved_names() == []
    assert [s["day"] for s in store.snapshots(10)] == ["2026-09-02", "2026-09-01"]


def test_the_rate_limit_stops_the_run_and_the_next_run_resumes(root, gh, wb):
    emb = HashEmbedder()
    gh.limit_after = 1
    assert run(root, gh, wb, emb) == 4
    assert status(root)["state"] == "rate_limited" and status(root)["last_ok"] is None
    store = Store(root / "kb", emb.model_name)
    assert store.day_status() and store.unresolved_names()  # the pages are kept, the names wait
    store.close()
    gh.limit_after = None
    assert run(root, gh, wb, emb) == 0
    assert Store(root / "kb", emb.model_name).repo_count() == 2


def test_without_a_token_it_refuses_to_start(root, monkeypatch, capsys):
    monkeypatch.setattr(backfill, "find_token", lambda: None)
    assert backfill.backfill(root, embedder=HashEmbedder(), today=TODAY) == 1
    assert "GitHub token" in capsys.readouterr().err and not (root / "kb").exists()


def test_a_running_sync_blocks_the_backfill(root, gh, wb):
    with sync.locked(root / "sync.lock"):
        assert run(root, gh, wb, HashEmbedder()) == 3


def test_dry_run_counts_the_archived_days_and_writes_nothing(root, wb):
    out = []
    assert backfill.dry_run(root, wayback=wayback_client(wb.transport()), today=TODAY, out=out.append) == 0
    assert any("2 days archived" in line for line in out) and not (root / "kb").exists() and not (root / "status.json").exists()
```

- [ ] **Step 4: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_backfill.py -q`
Expected: FAIL (`import backfill`).

- [ ] **Step 5: Implement** (`backfill.py`, repository root)

```python
"""Backfill: read archived daily GitHub trending pages (Wayback Machine), store every repository with its daily history, and
index them by tier. Resumable: every stage is driven by what the database still lacks.

usage: python backfill.py [--since YYYY-MM-DD] [--limit N] [--dry-run]
  1. crawl    one archived /trending page a day -> trend_raw (a day with a status is not fetched again; newest days first)
  2. resolve  each repository name -> its details (tier 0) and its daily snapshots
  3. promote  tier 1 for repositories on a weekly list, on TIER_MIN_DAYS days, or ranked TIER_MAX_RANK or better
  4. enrich   tier 1: README, image, chunks, embeddings
  5. index    everything still without chunks (tier 0: the one meta chunk), embedded in batches
--dry-run counts the archived days and writes nothing. Shares sync.lock with sync.py. Needs a GitHub token (GITHUB_TOKEN or
`gh auth token`). Stop the server while it runs if the server cannot see another process's vectors (spec section 10).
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
```

- [ ] **Step 6: Run the backfill tests, then the suite**

Run: `.venv-kb/Scripts/python -m pytest tests/test_backfill.py -q` then `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS. If `test_names_that_no_longer_exist...` fails on `bad name`, check that `get_repo` raises `ValueError` for it (it does: `valid_name`), and that `ValueError` is caught before the generic `Exception` in `resolve`.

- [ ] **Step 7: Commit**

```bash
git add backfill.py ghkb/config.py tests/helpers_wb.py tests/test_backfill.py
git commit -m "feat: resumable backfill of archived daily trending pages, indexed by tier"
```

---

### Task 9: Paged repositories, facets and a capped history

**Files:**
- Modify: `ghkb/store.py`, `ghkb/config.py`, `ghkb/api.py`
- Create: `tests/test_store_page.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Produces on `Store`:
  - `list_page(limit, offset=0, q=None, text_ids=None, lang=None, tier=None, since=None, until=None, sort="gain") -> (total, [card rows without readme_head])`; raises `ValueError` for an unknown sort.
  - `facets() -> {"languages": [{"name","count"}], "first_day", "last_day"}`; `snapshot_count(repo_id) -> int`; `repo_ids_for_chunks(ids) -> set[int]`; `snapshots(repo_id, limit=None)`.
- Produces over HTTP:
  - `GET /api/repos?limit&offset&q&lang&tier&since&until&sort` returns `{total, items}` (cards without `excerpt`).
  - `GET /api/repos` with no `limit` still returns `{generated, repos}` (compatibility until plan 2).
  - `GET /api/facets`.
  - `GET /api/repos/{owner}/{name}[?history=all]` returns `history` (latest 120, or all) plus `history_total`.
- Consumes: Task 1 card fields; `fts_query`, `store.search_fts`.

- [ ] **Step 1: Constants** (`ghkb/config.py`, in the server block)

```python
PAGE_MAX = 200        # most repositories one /api/repos page returns
TEXT_MATCHES = 200    # README chunks the grid search maps to repositories
HISTORY_SHOWN = 120   # snapshots the detail endpoint returns unless asked for all
```

- [ ] **Step 2: Write the failing store tests** (`tests/test_store_page.py`)

```python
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
```

- [ ] **Step 3: Write the failing API tests** (append to `tests/test_api.py`; add `from datetime import date, timedelta` at the top)

```python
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
```

- [ ] **Step 4: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_store_page.py tests/test_api.py -q`
Expected: FAIL.

- [ ] **Step 5: Implement in `ghkb/store.py`**

After `CARD` add:

```python
PAGE = "select " + CARD_FIELDS + "\nfrom repos r"  # a card without the README head: a list of thousands must stay small
SORTS = {  # the only text that ever reaches ORDER BY: user input picks a key, never a fragment
    "gain": "gain is null, gain desc, full_name collate nocase",
    "days": "days_trended desc, full_name collate nocase",
    "rank": "best_rank is null, best_rank, full_name collate nocase",
    "new": "first_seen desc, full_name collate nocase",
    "stars": "stars is null, stars desc, full_name collate nocase",
    "name": "full_name collate nocase",
}
```

Change `snapshots` to take a limit and add `snapshot_count`:

```python
    def snapshots(self, repo_id, limit=None) -> list[dict]:
        rows = self.db.execute(
            "select day, period, rank, stars, gain, captured from snapshots where repo_id = ? order by day desc, period desc limit ?",
            (repo_id, -1 if limit is None else limit),  # -1: no limit
        )
        return [dict(r) for r in rows]

    def snapshot_count(self, repo_id) -> int:
        return self.db.execute("select count(*) from snapshots where repo_id = ?", (repo_id,)).fetchone()[0]
```

Add after `list_cards`:

```python
    def _page_filter(self, q, text_ids, lang, tier, since, until):
        where, args = [], []
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            clause = r"(r.full_name like ? escape '\' or r.description like ? escape '\' or r.topics like ? escape '\'"
            args += [like, like, like]
            if text_ids:
                clause += " or r.repo_id in (select value from json_each(?))"
                args.append(json.dumps(sorted(text_ids)))
            where.append(clause + ")")
        if lang:
            where.append("r.language = ? collate nocase")
            args.append(lang)
        if tier is not None:
            where.append("r.tier = ?")
            args.append(tier)
        if since or until:
            cond = "s.repo_id = r.repo_id" + (" and s.day >= ?" if since else "") + (" and s.day <= ?" if until else "")
            where.append(f"exists (select 1 from snapshots s where {cond})")
            args += [d for d in (since, until) if d]
        return ((" where " + " and ".join(where)) if where else ""), args

    def list_page(self, limit, offset=0, q=None, text_ids=None, lang=None, tier=None, since=None, until=None, sort="gain"):
        """(total, one page of cards without the README head). since/until are ISO dates; text_ids: repositories whose README
        text matched q (the caller maps FTS hits to repositories)."""
        if sort not in SORTS:
            raise ValueError(f"unknown sort {sort!r}")
        cond, args = self._page_filter(q, text_ids, lang, tier, since, until)
        total = self.db.execute("select count(*) from repos r" + cond, args).fetchone()[0]
        rows = self.db.execute(f"select * from ({PAGE}{cond}) order by {SORTS[sort]} limit ? offset ?", [*args, limit, offset])
        return total, [_repo(r) for r in rows]

    def facets(self) -> dict:
        langs = self.db.execute(
            "select language as name, count(*) as count from repos where language is not null "
            "group by language collate nocase order by count desc, name collate nocase limit 200"
        )
        first, last = self.db.execute("select min(day), max(day) from snapshots").fetchone()
        return {"languages": [dict(r) for r in langs], "first_day": first, "last_day": last}

    def repo_ids_for_chunks(self, ids) -> set[int]:
        if not ids:
            return set()
        rows = self.db.execute("select distinct repo_id from chunks where id in (select value from json_each(?))", (json.dumps(list(ids)),))
        return {r[0] for r in rows}
```

- [ ] **Step 6: Implement in `ghkb/api.py`**

Imports: `from typing import Annotated, Literal`; add `HISTORY_SHOWN, PAGE_MAX, TEXT_MATCHES` to the `.config` import; `from .retrieve import fts_query` next to the `hybrid_search` import. Change `_card` to take a flag so pages skip the excerpt:

```python
def _card(row: dict, with_excerpt: bool = True) -> dict:
    """A store card row as the page sees it: the README head becomes a short cleaned excerpt, the image a URL path."""
    card = {
        # ... every existing key (including the Task 1 additions), unchanged, except "excerpt" ...
    }
    if with_excerpt:
        card["excerpt"] = excerpt(row["readme_head"] or "")
    return card
```

Replace `api_repos` and `api_repo`, and add `api_facets`:

```python
    @app.get("/api/repos")
    def api_repos(
        limit: Annotated[int | None, Query(ge=1, le=PAGE_MAX)] = None, offset: Annotated[int, Query(ge=0)] = 0,
        q: Annotated[str | None, Query(max_length=MAX_QUESTION)] = None, lang: Annotated[str | None, Query(max_length=40)] = None,
        tier: Annotated[int | None, Query(ge=0, le=1)] = None, since: date | None = None, until: date | None = None,
        sort: Literal["gain", "days", "rank", "new", "stars", "name"] = "gain",
    ):
        with store_lock:
            if limit is None:  # ponytail: the whole list stays until the viewer pages (plan 2), then this branch goes
                rows = store.list_cards()
                return {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "repos": [_card(r) for r in rows]}
            text_ids = store.repo_ids_for_chunks(store.search_fts(fts_query(q), TEXT_MATCHES)) if q else None
            total, rows = store.list_page(limit, offset, q, text_ids, lang, tier, since and since.isoformat(), until and until.isoformat(), sort)
        return {"total": total, "items": [_card(r, with_excerpt=False) for r in rows]}

    @app.get("/api/facets")
    def api_facets():
        with store_lock:
            return store.facets()

    @app.get("/api/repos/{owner}/{name}")
    def api_repo(owner: str, name: str, history: Literal["all"] | None = None):
        with store_lock:
            row = store.repo_by_name(f"{owner}/{name}")
            if row is None:
                raise HTTPException(404, "no such repository")
            card = store.list_cards(row["repo_id"])[0]
            sections = store.repo_chunks(row["repo_id"], "readme")
            shown = store.snapshots(row["repo_id"], None if history == "all" else HISTORY_SHOWN)
            total = store.snapshot_count(row["repo_id"])
        return {**_card(card), "readme_path": row["readme_path"],
                "sections": [{"n": c["n"], "section": c["section"], "text": c["text"]} for c in sections],
                "history": [_history_row(h) for h in shown], "history_total": total}
```

- [ ] **Step 7: Run the suite, then commit**

Run: `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS (the existing `test_repos_lists_a_card_per_repository` passes through the no-`limit` branch).

```bash
git add ghkb/ tests/
git commit -m "feat: paged, filtered repository list with facets and a capped history"
```

---

### Task 10: Date and language filters for search and ask, and trend info in sources

**Files:**
- Modify: `ghkb/store.py`, `ghkb/config.py`, `ghkb/retrieve.py`, `ghkb/answer.py`, `ghkb/api.py`
- Create: `tests/test_retrieve_filter.py`
- Test: `tests/test_api.py` (the exact key set at line 156 and new tests)

**Interfaces:**
- Produces on `Store`:
  - `repo_ids_where(since=None, until=None, lang=None) -> set[int] | None` (`None` means no filter given).
  - `search_dense(vector, n, allowed=None)` and `search_fts(match, n, allowed=None)` honour `allowed` (empty set means no results).
  - `trend_info(repo_ids) -> {repo_id: {"first_trended", "days_trended"}}`.
- Produces elsewhere:
  - `retrieve.search(..., since=None, until=None, lang=None)`; its results carry `first_trended` and `days_trended` (`None` and `0` when the repository has no snapshots).
  - `source_view` includes both keys when the record has them, and `build_prompt` adds ", first trended <day>, <n> days" after the section.
  - `GET /api/search` and `POST /api/ask` (and `/stream`) accept `since`, `until`, `lang`.
- Consumes: Task 1 snapshots.

- [ ] **Step 1: Constant** (`ghkb/config.py`, in the retrieval block)

```python
FILTER_OVERFETCH = 25  # with a filter the dense search asks for this many times the candidates, then drops what the filter excludes
```

- [ ] **Step 2: Write the failing tests** (`tests/test_retrieve_filter.py`)

```python
import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

from corpus import fill  # noqa: E402
from helpers_kb import HashEmbedder  # noqa: E402

from ghkb.answer import build_prompt, source_view  # noqa: E402
from ghkb.retrieve import search  # noqa: E402
from ghkb.store import Store  # noqa: E402

BOTH = "authentication users and postgres branching"


@pytest.fixture
def kit(tmp_path):
    emb = HashEmbedder()
    store = Store(tmp_path / "kb", emb.model_name)
    fill(store, emb)  # neon: snapshots 2026-10-06 and 2026-10-13; clerk: 2026-10-13; acme/empty: none
    return store, emb


def ids(found):
    return [r["id"] for r in found]


def repos(found):
    return {r["repo_id"] for r in found}


def test_no_filter_means_no_allowed_set(kit):
    store, _ = kit
    assert store.repo_ids_where() is None
    assert store.repo_ids_where(since="2026-10-13") == {1, 2} and store.repo_ids_where(until="2026-10-06") == {1}
    assert store.repo_ids_where(lang="typescript") == {2} and store.repo_ids_where(lang="Rust", since="2026-10-13") == {1}
    assert store.repo_ids_where(since="2026-10-14") == set() and store.repo_ids_where(lang="Cobol") == set()


def test_a_filtered_search_returns_only_the_allowed_repositories_and_their_chunks(kit):
    store, emb = kit
    everything = search(store, emb, BOTH)
    assert repos(everything) == {1, 2}
    only_clerk = search(store, emb, BOTH, lang="TypeScript")
    assert set(ids(only_clerk)) == {i for i in ids(everything) if i.startswith("2:")}
    assert repos(search(store, emb, BOTH, until="2026-10-06")) == {1}
    assert repos(search(store, emb, BOTH, since="2026-10-13")) == {1, 2}


def test_a_filter_that_matches_nothing_gives_nothing(kit):
    store, emb = kit
    assert search(store, emb, "postgres", since="2026-10-14") == [] and search(store, emb, "postgres", lang="Cobol") == []
    assert search(store, emb, "postgres", since="2026-10-07", until="2026-10-12") == []


def test_a_repository_without_a_language_is_found_unfiltered_and_never_by_a_language_filter(kit):
    store, emb = kit
    assert 3 in repos(search(store, emb, "repository with no README"))
    assert 3 not in repos(search(store, emb, "repository with no README", lang="Rust"))


def test_results_say_when_the_repository_first_trended_and_on_how_many_days(kit):
    store, emb = kit
    by_repo = {r["repo_id"]: r for r in search(store, emb, BOTH + " and no readme")}
    assert (by_repo[1]["first_trended"], by_repo[1]["days_trended"]) == ("2026-10-06", 2)
    assert (by_repo[2]["first_trended"], by_repo[2]["days_trended"]) == ("2026-10-13", 1)
    assert (by_repo[3]["first_trended"], by_repo[3]["days_trended"]) == (None, 0)


def test_the_prompt_names_the_trend_only_when_it_is_known(kit):
    store, emb = kit
    found = search(store, emb, "postgres branching")
    prompt = build_prompt("q", [], [source_view(i, r) for i, r in enumerate(found, 1)])
    assert "first trended 2026-10-06, 2 days)" in prompt
    plain = build_prompt("q", [], [source_view(1, {k: v for k, v in found[0].items() if k not in ("first_trended", "days_trended")})])
    assert "first trended" not in plain
```

Append to `tests/test_api.py`, and change the key set at line 156 to
`assert set(results[0]) == {"n", "repo_id", "full_name", "url", "kind", "section", "part", "text", "first_trended", "days_trended"}`:

```python
def test_search_takes_date_and_language_filters(env):
    assert {r["repo_id"] for r in env.client.get("/api/search", params={"q": "authentication postgres"}).json()["results"]} == {1, 2}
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
```

- [ ] **Step 3: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_retrieve_filter.py tests/test_api.py -q`
Expected: FAIL.

- [ ] **Step 4: Implement in `ghkb/store.py`**

Add `from .config import FILTER_OVERFETCH` after the chromadb imports (`ghkb/config.py` imports nothing from the package, so there is no cycle). Replace `search_dense` and `search_fts` and add the two new methods next to them:

```python
    def repo_ids_where(self, since=None, until=None, lang=None):
        """Ids of repositories that trended between the two ISO dates and use the language; None when no filter is given."""
        if not (since or until or lang):
            return None
        where, args = [], []
        if lang:
            where.append("r.language = ? collate nocase")
            args.append(lang)
        if since or until:
            cond = "s.repo_id = r.repo_id" + (" and s.day >= ?" if since else "") + (" and s.day <= ?" if until else "")
            where.append(f"exists (select 1 from snapshots s where {cond})")
            args += [d for d in (since, until) if d]
        return {r[0] for r in self.db.execute("select r.repo_id from repos r where " + " and ".join(where), args)}

    def trend_info(self, repo_ids) -> dict[int, dict]:
        rows = self.db.execute(
            "select repo_id, min(day) as first_day, count(distinct day) as days from snapshots "
            "where repo_id in (select value from json_each(?)) group by repo_id",
            (json.dumps(sorted(set(repo_ids))),),
        )
        return {r["repo_id"]: {"first_trended": r["first_day"], "days_trended": r["days"]} for r in rows}

    def search_dense(self, vector, n, allowed=None) -> list[str]:
        """Nearest chunk ids. With `allowed` (a set of repository ids) the search over-fetches and drops other repositories:
        a Chroma `where ... $in` over thousands of ids is not safe."""
        total = self._col.count()
        if not total or (allowed is not None and not allowed):
            return []
        if allowed is None:
            return self._col.query(query_embeddings=[vector], n_results=min(n, total))["ids"][0]
        got = self._col.query(query_embeddings=[vector], n_results=min(n * FILTER_OVERFETCH, total), include=["metadatas"])
        return [i for i, m in zip(got["ids"][0], got["metadatas"][0]) if m["repo_id"] in allowed][:n]

    def search_fts(self, match, n, allowed=None) -> list[str]:
        """Ids ranked by BM25; a match in the key column weighs double. `match` is an FTS5 MATCH string (see retrieve.fts_query);
        `allowed` limits the chunks to those of the given repositories."""
        if not match or (allowed is not None and not allowed):
            return []
        sql, args = "select id from chunk_fts where chunk_fts match ?", [match]
        if allowed is not None:
            sql += " and id in (select c.id from chunks c where c.repo_id in (select value from json_each(?)))"
            args.append(json.dumps(sorted(allowed)))
        rows = self.db.execute(sql + " order by bm25(chunk_fts, 0.0, 1.0, 2.0) limit ?", [*args, n]).fetchall()
        return [r["id"] for r in rows]
```

- [ ] **Step 5: Implement in `ghkb/retrieve.py`** (replace `search`)

```python
def search(store, embedder, question, top=TOP_K, per_repo=PER_REPO, candidates=CANDIDATES, since=None, until=None, lang=None) -> list[dict]:
    """since and until are ISO dates, lang a language name: only repositories that trended in the range and use the language."""
    if not question.strip():
        return []
    allowed = store.repo_ids_where(since, until, lang)
    dense = store.search_dense(embedder.embed_query(question), candidates, allowed)
    keyword = store.search_fts(fts_query(question), candidates, allowed)
    fused = rrf([dense, keyword])
    records = store.chunks([i for i, _ in fused])
    taken, per = [], {}
    for id_, score in fused:
        rec = records.get(id_)
        if rec is None or per.get(rec["repo_id"], 0) >= per_repo:
            continue
        per[rec["repo_id"]] = per.get(rec["repo_id"], 0) + 1
        taken.append({
            **rec, "score": score,
            "dense_rank": dense.index(id_) + 1 if id_ in dense else None,
            "keyword_rank": keyword.index(id_) + 1 if id_ in keyword else None,
        })
        if len(taken) == top:
            break
    info = store.trend_info({t["repo_id"] for t in taken})
    return [{**t, **info.get(t["repo_id"], {"first_trended": None, "days_trended": 0})} for t in taken]
```

- [ ] **Step 6: Implement in `ghkb/answer.py`**

Replace `source_view`, add `_when`, and change the source header line in `build_prompt`:

```python
def source_view(n: int, rec: dict) -> dict:
    """One retrieved chunk as the page and the prompt see it. `part` is the chunk's number inside the repository (0 = overview)."""
    view = {
        "n": n, "repo_id": rec["repo_id"], "full_name": rec["full_name"], "url": rec["url"], "kind": rec["kind"],
        "section": rec["section"], "part": rec["n"], "text": _clip(rec["text"], SOURCE_CHARS),
    }
    if "first_trended" in rec:  # plain records (tests, older callers) keep the old shape
        view["first_trended"], view["days_trended"] = rec["first_trended"], rec["days_trended"]
    return view


def _when(src: dict) -> str:
    return f", first trended {src['first_trended']}, {src['days_trended']} days" if src.get("first_trended") else ""
```

In `build_prompt`: `lines += [f"[{s['n']}] {s['full_name']} {s['url']} ({where(s)}{_when(s)})", "<<<", _data(s["text"]), ">>>"]`.

- [ ] **Step 7: Implement in `ghkb/api.py`**

Add above `create_app`:

```python
def _iso(d):
    return d.isoformat() if d else None
```

Extend `AskBody` with:

```python
    since: date | None = None
    until: date | None = None
    lang: str | None = Field(default=None, max_length=40)
```

Replace `api_search`:

```python
    @app.get("/api/search")
    def api_search(
        q: Annotated[str, Query(min_length=1, max_length=MAX_QUESTION)], k: Annotated[int, Query(ge=1, le=SEARCH_MAX)] = TOP_K,
        since: date | None = None, until: date | None = None, lang: Annotated[str | None, Query(max_length=40)] = None,
    ):
        with store_lock:
            found = hybrid_search(store, embedder, q, top=k, since=_iso(since), until=_iso(until), lang=lang)
        return {"results": [source_view(i, r) for i, r in enumerate(found, 1)]}
```

and in `run_ask`'s `find()`:

```python
                with store_lock:
                    return hybrid_search(store, embedder, retrieval_query(body.question, history),
                                         since=_iso(body.since), until=_iso(body.until), lang=body.lang)
```

- [ ] **Step 8: Run the suite, then commit**

Run: `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS.

```bash
git add ghkb/ tests/
git commit -m "feat: date and language filters for search and ask, with trend info in the sources"
```

---

### Task 11: Live retrieval check, spec amendments, verification

**Files:**
- Modify: `retrieval_check.py`, `tests/test_retrieval_check.py`, `docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md`

**Interfaces:**
- Produces: `python retrieval_check.py --live` searches the stored index as it is (no copy, no re-embedding), because the normal mode re-embeds every chunk of the store into a temporary folder and would take hours at tens of thousands of chunks.
- Consumes: everything above.

- [ ] **Step 1: Write the failing test** (append to `tests/test_retrieval_check.py`; check its imports first and add what is missing: `json`, `from corpus import fill`, `from helpers_kb import HashEmbedder`, `from ghkb.store import Store`, `import retrieval_check`)

```python
def test_live_mode_searches_the_stored_index_without_touching_it(tmp_path):
    emb = HashEmbedder()
    store = Store(tmp_path / "kb", emb.model_name)
    fill(store, emb)
    chunks, embedded = store.count(), emb.embedded
    store.close()
    questions = tmp_path / "q.json"
    questions.write_text(json.dumps([{"q": "serverless postgres with branching", "expected": ["neondatabase/neon"]}]), encoding="utf-8")
    before = {p.name for p in (tmp_path / "kb").iterdir()}
    assert retrieval_check.main(["--dir", str(tmp_path / "kb"), "--live", "--questions", str(questions)], embedder=emb) == 0
    assert emb.embedded == embedded  # the check embeds queries, never passages
    assert {p.name for p in (tmp_path / "kb").iterdir()} == before and Store(tmp_path / "kb", emb.model_name).count() == chunks
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv-kb/Scripts/python -m pytest tests/test_retrieval_check.py -q`
Expected: FAIL (unrecognized `--live`).

- [ ] **Step 3: Implement** (`retrieval_check.py`): replace `main` and add `_report`

```python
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
```

Also update the module docstring: add `[--live]` to the usage line and one sentence "--live skips the copy and the re-embedding and measures the index as stored (use it on a large store)."

- [ ] **Step 4: Amend the spec** (`docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md`; five exact replacements)

1. Section 4, the `backfill_days` bullet: replace "`status` is `ok`, `bad` or `missing`. A day with a status is not fetched again." with "`status` is `ok` or `bad`; a day with a status is not fetched again. A page that could not be fetched is not recorded, so the next run retries it."
2. Section 5, table row 5: replace "| 5 meta | Tier 0: embed the single `meta` chunk, in batches of 64 (not one call per repository). | `sig` null |" with "| 5 index | Every repository still without chunks (tier 0: its single `meta` chunk), embedded in batches of 64 repositories (not one call per repository). | `sig` null |".
3. Section 6, API: replace "`limit` is capped (default 60, maximum 200)." with "`limit` is capped at 200; until the viewer pages (plan 2), a request without `limit` still returns the whole list in the old shape."
4. Section 6, API: replace "is a 400." with "is refused (HTTP 422, FastAPI's validation answer)."
5. Section 6, Retrieval: replace "Chroma gets `where={\"repo_id\": {\"$in\": ids}}`; FTS joins `chunks`." with "Dense search asks Chroma for 25 times the candidates and drops other repositories (a `where ... $in` over thousands of ids is not safe); FTS restricts `chunks` through `json_each`."

Also add to section 9 (Rollout), after step 3: "4. `python retrieval_check.py --live` measures the stored index without re-embedding it (the normal mode re-embeds everything)."

- [ ] **Step 5: Full verification**

Run: `.venv-kb/Scripts/python -m pytest -q` then `npm test`
Expected: all Python tests pass (about 400; the 3 live tests stay skipped), 22 JS tests pass. If the viewer server is running against the real `kb/`, restart it once so it migrates the database (a backup `kb.v1.bak/` appears next to `kb/`), then open the viewer and confirm the 10 cards, their "Trended N weeks" text and the History tab still work (the compatibility fields keep them alive).

- [ ] **Step 6: Commit**

```bash
git add retrieval_check.py tests/test_retrieval_check.py docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md
git commit -m "feat: live retrieval check for large stores, and spec amendments from the build"
```

---

## After the code: the real run (needs the user's go-ahead, uses the network)

These steps spend GitHub API calls and Wayback requests, and write to the real `kb/`. Do not run them without the user's yes.

1. `.venv-kb/Scripts/python backfill.py --dry-run`: prints the archived day count (about 750 expected) and what is stored.
2. Stop the server if Task 3 showed it cannot see another process's vectors. Then `.venv-kb/Scripts/python backfill.py --limit 30`: about one minute of crawling plus the API calls for the repositories of those 30 days. Read `status.json` and the tail of `sync.log`; check bad days (`select day, status, error from backfill_days where status != 'ok'` in `kb/kb.sqlite`) and the tier split (`select tier, count(*) from repos group by tier`).
3. Start the server and look at the viewer (the full list is still served in the old shape until plan 2; with a few hundred repositories it is fine).
4. The full run: `.venv-kb/Scripts/python backfill.py` once, preferably overnight, rerunning after a `rate_limited` exit (the status shows the reset time). Expect hours of embedding at full depth; tiering should bring that to about a third.
5. Grow `eval/questions.json` from 10 to about 30 hand-written questions (include repositories that only have a `meta` chunk, and a few time-scoped questions to try with `since`/`until` against `/api/search`), then `.venv-kb/Scripts/python retrieval_check.py --live` (bar: 80% hit@5). If tier-0 repositories are missed, lower `TIER_MIN_DAYS` or raise `TIER_MAX_RANK` in `ghkb/config.py` and rerun `backfill.py` (it promotes and enriches only what changed).

## Plan 2 (viewer), to be written after this plan lands

Paging grid with "Load more" calling `/api/repos?limit=60` with debounced `q`, `lang`, sort and date-range controls fed by `/api/facets`; tier-0 card ("no README indexed"); History tab reading `day`/`gain` and "show all" through `?history=all`; the pill showing backfill `stage` and `done/total`; removal of the no-`limit` compatibility branch, the `week`/`week_gain` history shim and any unused card fields; `viewer-logic.test.mjs` updated for the new pure helpers.

---

## Self-review (run against the spec)

- **Spec coverage:** section 4 (schema, tiers, staging, migration) is Tasks 1, 2, 6; section 5 (pipeline, rules, politeness, rate limit, idempotence, status, dry-run, limit) is Tasks 4, 5, 7, 8; section 6 (API, facets, history cap, filters, source lines, eval) is Tasks 9, 10, 11 (eval growth is manual step 5); section 7 (viewer) is plan 2; section 8 (tests) is spread over the tasks; section 9 (rollout) is the task order plus the real-run steps; section 10 item 1 is Task 3. The spec edits in Task 11 record the places where building changed the design (statuses, stage 5 name, 422, dense over-fetch, compatibility mode).
- **Placeholders:** none; every code step has code. One deliberate elision: Task 9 Step 6 writes "every existing key ... unchanged" inside `_card` because the dict is already in `ghkb/api.py` and Task 1 added its new keys; keep them and move only the `excerpt` entry into the `if`.
- **Type consistency:** `put_snapshot(repo_id, day, period, rank, stars, gain, captured)` is used the same in Tasks 1, 6, 9, 10 tests and in `sync.process`; `snapshots(repo_id, limit=None)` grows its parameter in Task 9 without changing Task 1 callers; `parse_trending(page, period, strict)` items use `gain` in Tasks 4 and 8; `ingest_batch` returns `ingested/unchanged/failed` as Task 8 uses it; `search(...)` result keys `first_trended`/`days_trended` match `source_view` and `build_prompt`; `adopt_raw`, `drop_raw`, `unresolved_names`, `put_trend_day`, `day_status`, `promote_tiers`, `repos_to_index` are defined in Task 6 and used in Task 8 with the same names and arguments.
- **Review Focus:** items 1 to 5 each have a named test: bad page (Task 4 lenient test, Task 8 bad-day test), renamed and gone names (Task 6 merge test, Task 8 rename test), interrupted runs and failed migration (Task 8 rate-limit and fetch-failure tests, Task 2 failure test), hostile parameters (Task 9 `test_hostile_search_text_is_inert`, `test_bad_paging_parameters_are_refused`, sort refusal), empty filters (Task 10 tests and the ask test).
