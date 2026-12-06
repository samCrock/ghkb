"""The knowledge-base store: repositories and snapshots in SQLite, chunks with a keyword index (FTS5), vectors in Chroma."""
import json
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import chromadb
import numpy as np
from chromadb.api.shared_system_client import SharedSystemClient
from chromadb.config import Settings

from .config import FILTER_OVERFETCH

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
PAGE = "select " + CARD_FIELDS + "\nfrom repos r"  # a card without the README head: a list of thousands must stay small
SORTS = {  # the only text that ever reaches ORDER BY: user input picks a key, never a fragment
    "gain": "gain is null, gain desc, full_name collate nocase",
    "days": "days_trended desc, full_name collate nocase",
    "rank": "best_rank is null, best_rank, full_name collate nocase",
    "new": "first_seen desc, full_name collate nocase",
    "stars": "stars is null, stars desc, full_name collate nocase",
    "name": "full_name collate nocase",
}


def iso_week(d: date) -> str:
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


class SchemaError(RuntimeError):
    """The database on disk was made by another version of this code."""


def _collection_name(model: str) -> str:
    return "chunks_" + re.sub(r"[^A-Za-z0-9._-]", "_", model)


def _repo(row) -> dict:
    return {**dict(row), "topics": json.loads(row["topics"])}


def _chunk(row) -> dict:
    return {**dict(row), "key": json.loads(row["key"])}


class Store:
    def __init__(self, directory, model, shared=False):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self._path = directory / "kb.sqlite"
        # timeout: a second writer waits for the first instead of failing. shared: the server uses one connection from its
        # worker threads and serialises access with its own lock
        self.db = sqlite3.connect(directory / "kb.sqlite", timeout=60, check_same_thread=not shared)
        self.db.row_factory = sqlite3.Row
        try:
            self._check_version(directory)
        except Exception:
            self.db.close()
            raise
        self.db.executescript(SCHEMA)
        self.db.execute(f"pragma user_version = {SCHEMA_VERSION}")
        self._index = (str(directory / "chroma"), _collection_name(model))
        self._open_index()

    def _open_index(self):
        path, name = self._index
        client = chromadb.PersistentClient(path=path, settings=Settings(anonymized_telemetry=False))
        self._col = client.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})

    def reopen_index(self):
        """Open the vector index again from disk. Another process (the sync) may have written to it since this one opened it;
        the old handle then counts the new chunks but fails to read them ("Error finding id")."""
        SharedSystemClient.clear_system_cache()  # else PersistentClient hands back the same in-memory state
        self._open_index()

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

    def close(self):
        self.db.close()

    # -- repositories ---------------------------------------------------------------------------------------------------
    def upsert_repo(self, fields: dict) -> None:
        """Insert the repository or update only the given fields. A new row needs full_name, owner, name, url and first_seen."""
        unknown = set(fields) - set(REPO_COLUMNS)
        if unknown or "repo_id" not in fields:
            raise ValueError(f"repository fields must include repo_id and only known columns (unknown: {sorted(unknown)})")
        row = {**fields}
        if "topics" in row:
            row["topics"] = json.dumps(row["topics"], ensure_ascii=False)
        cols = list(row)
        with self.db:
            if self.db.execute("select 1 from repos where repo_id = ?", (row["repo_id"],)).fetchone():
                sets = ", ".join(f"{c} = :{c}" for c in cols if c != "repo_id")
                if sets:
                    self.db.execute(f"update repos set {sets} where repo_id = :repo_id", row)
            else:  # an upsert statement would check NOT NULL on the partial row first, so insert and update stay apart
                self.db.execute(f"insert into repos ({', '.join(cols)}) values ({', '.join(':' + c for c in cols)})", row)

    def get_repo(self, repo_id):
        row = self.db.execute("select * from repos where repo_id = ?", (repo_id,)).fetchone()
        return _repo(row) if row else None

    def repo_by_name(self, full_name):
        row = self.db.execute("select * from repos where full_name = ? collate nocase", (full_name,)).fetchone()
        return _repo(row) if row else None

    def all_repos(self) -> list[dict]:
        return [_repo(r) for r in self.db.execute("select * from repos order by repo_id")]

    def repos_without_readme(self, limit, skip_week=None) -> list[dict]:
        """Repositories whose README was never fetched. skip_week: those already handled in that week's run are left out (their README was just tried)."""
        rows = self.db.execute(
            "select * from repos where tier = 1 and readme_sha is null and (? is null or last_trended is null or last_trended != ?) "
            "order by repo_id limit ?",
            (skip_week, skip_week, limit),
        )
        return [_repo(r) for r in rows]

    def repo_count(self) -> int:
        return self.db.execute("select count(*) from repos").fetchone()[0]

    def list_cards(self, repo_id=None) -> list[dict]:
        if repo_id is None:
            rows = self.db.execute(CARD + " order by r.repo_id")
        else:
            rows = self.db.execute(CARD + " where r.repo_id = ?", (repo_id,))
        return [_repo(r) for r in rows]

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

    def _read(self, sql):
        """Rows of a query on a connection of its own (read-only): it neither waits for nor blocks the shared connection, whose
        lock the page queries can hold for a long time. Only the semantic map uses it."""
        with closing(sqlite3.connect(self._path.as_uri() + "?mode=ro", uri=True, timeout=60)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(sql).fetchall()

    def fingerprint(self) -> tuple[int, int]:
        """(repositories, chunks): changes whenever a sync adds or removes anything."""
        row = self._read("select (select count(*) from repos) as r, (select count(*) from chunks) as c")[0]
        return row["r"], row["c"]

    def map_rows(self) -> dict[int, dict]:
        """Every repository with the fields the map shows, keyed by id. The latest snapshot of each comes from one window query:
        list_page(-1) runs its correlated lookups once per row and takes over a minute on thousands of repositories."""
        rows = self._read(
            "select r.repo_id, r.full_name, r.description, r.language, r.topics, r.stars, r.image, s.gain, s.period as gain_period, s.rank "
            "from repos r left join (select repo_id, gain, period, rank, row_number() over (partition by repo_id order by day desc, period desc) as n "
            "from snapshots) s on s.repo_id = r.repo_id and s.n = 1"
        )
        return {r["repo_id"]: _repo(r) for r in rows}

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

    # -- snapshots ------------------------------------------------------------------------------------------------------
    def put_snapshot(self, repo_id, day, period, rank, stars, gain, captured) -> None:
        with self.db:
            self.db.execute(
                "insert into snapshots (repo_id, day, period, rank, stars, gain, captured) values (?, ?, ?, ?, ?, ?, ?) "
                "on conflict(repo_id, day, period) do update set rank = excluded.rank, stars = excluded.stars, "
                "gain = excluded.gain, captured = excluded.captured",
                (repo_id, day, period, rank, stars, gain, captured),
            )

    def snapshots(self, repo_id, limit=None) -> list[dict]:
        rows = self.db.execute(
            "select day, period, rank, stars, gain, captured from snapshots where repo_id = ? order by day desc, period desc limit ?",
            (repo_id, -1 if limit is None else limit),  # -1: no limit
        )
        return [dict(r) for r in rows]

    def snapshot_count(self, repo_id) -> int:
        return self.db.execute("select count(*) from snapshots where repo_id = ?", (repo_id,)).fetchone()[0]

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

    # -- chunks ---------------------------------------------------------------------------------------------------------
    def count(self) -> int:
        return self.db.execute("select count(*) from chunks").fetchone()[0]

    def replace_repo_chunks(self, repo_id, chunks, vectors, sig) -> None:
        """Make the stored chunks of the repository exactly `chunks`; its signature is written last, so a failure leaves the
        old signature and the repository is retried. SQLite changes are all-or-nothing; stale vectors are removed only after
        the new ones are in."""
        if len(chunks) != len(vectors):
            raise ValueError("one vector per chunk")
        with self.db:
            self.db.execute("begin immediate")  # the write lock first: two ingests of one repository would otherwise read the same old ids and leave ghost rows
            if not self.db.execute("select 1 from repos where repo_id = ?", (repo_id,)).fetchone():
                raise ValueError(f"unknown repository {repo_id}")
            old = [r["id"] for r in self.db.execute("select id from chunks where repo_id = ?", (repo_id,))]
            self.db.executemany("delete from chunk_fts where id = ?", [(i,) for i in old])
            self.db.execute("delete from chunks where repo_id = ?", (repo_id,))
            for c in chunks:
                self.db.execute(INSERT_CHUNK, {**c, "key": json.dumps(c["key"], ensure_ascii=False)})
                self.db.execute("insert into chunk_fts (id, text, key) values (?, ?, ?)", (c["id"], c["text"], "\n".join(c["key"])))
            if chunks:
                self._col.upsert(
                    ids=[c["id"] for c in chunks], embeddings=vectors,
                    metadatas=[{"repo_id": c["repo_id"], "kind": c["kind"]} for c in chunks],
                )
            kept = {c["id"] for c in chunks}
            stale = [i for i in old if i not in kept]
            if stale:
                self._col.delete(ids=stale)
            self.db.execute("update repos set sig = ? where repo_id = ?", (sig, repo_id))

    def repo_vectors(self, batch=5000, meta_weight=2.0):
        """(repo_ids, matrix): one unit-length row per repository with vectors, ordered by id. The row is the repository's meta
        chunk (description and topics) weighted `meta_weight` plus the mean of its README chunks: on this data the meta chunk
        alone keeps same-topic repositories closest, and the README mean adds detail without drowning it. Read from Chroma in batches."""
        parts, offset = {}, 0  # repo_id -> [meta sum, meta count, readme sum, readme count]
        while True:
            got = self._col.get(include=["embeddings", "metadatas"], limit=batch, offset=offset)
            if not len(got["ids"]):
                break
            for m, v in zip(got["metadatas"], got["embeddings"]):
                p = parts.setdefault(m["repo_id"], [0.0, 0, 0.0, 0])
                slot = 0 if m["kind"] == "meta" else 2
                p[slot] = p[slot] + np.asarray(v, dtype=np.float64)
                p[slot + 1] += 1
            offset += batch
        ids = sorted(parts)
        if not ids:
            return [], np.zeros((0, 0))

        def unit(v):
            return v / max(float(np.linalg.norm(v)), 1e-12)

        rows = [meta_weight * unit(parts[i][0]) * (parts[i][1] > 0) + unit(parts[i][2]) * (parts[i][3] > 0) for i in ids]
        return ids, np.array([unit(r) for r in rows])

    def chunks(self, ids) -> dict[str, dict]:
        if not ids:
            return {}
        rows = self.db.execute(f"select * from chunks where id in ({','.join('?' * len(ids))})", list(ids)).fetchall()
        return {r["id"]: _chunk(r) for r in rows}

    def repo_chunks(self, repo_id, kind=None) -> list[dict]:
        if kind is None:
            rows = self.db.execute("select * from chunks where repo_id = ? order by n", (repo_id,))
        else:
            rows = self.db.execute("select * from chunks where repo_id = ? and kind = ? order by n", (repo_id, kind))
        return [_chunk(r) for r in rows]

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
        """Nearest chunk ids. With `allowed` (a set of repository ids) the search over-fetches and drops other repositories
        (a Chroma `where ... $in` over thousands of ids is not safe), and looks further down the ranking while too few
        chunks survive: a filter that keeps 1% of the index would otherwise return a fraction of what was asked for."""
        total = self._col.count()
        if not total or (allowed is not None and not allowed):
            return []
        if allowed is None:
            return self._col.query(query_embeddings=[vector], n_results=min(n, total))["ids"][0]
        k = min(n * FILTER_OVERFETCH, total)
        while True:
            got = self._col.query(query_embeddings=[vector], n_results=k, include=["metadatas"])
            kept = [i for i, m in zip(got["ids"][0], got["metadatas"][0]) if m["repo_id"] in allowed]
            if len(kept) >= n or k >= total:
                return kept[:n]
            k = min(k * 4, total)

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
