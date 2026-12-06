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
