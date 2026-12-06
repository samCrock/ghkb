"""Read access to the knowledge base for every front end (the HTTP routes and the MCP tools): one lock, plain dicts, no HTTP."""
import json
import threading
from pathlib import Path

from .answer import source_view
from .config import HISTORY_SHOWN, TEXT_MATCHES, TOP_K
from . import semmap
from .retrieve import fts_query
from .retrieve import search as hybrid_search


def _iso(d):
    return d.isoformat() if d else None


def card_view(row: dict) -> dict:
    """A store card row as the page sees it: the image is a URL path."""
    return {
        "id": row["repo_id"], "full_name": row["full_name"], "owner": row["owner"], "name": row["name"], "url": row["url"],
        "description": row["description"], "language": row["language"], "topics": row["topics"], "stars": row["stars"],
        "forks": row["forks"], "week_gain": row["week_gain"], "rank": row["rank"], "weeks_trended": row["weeks_trended"],
        "first_seen": row["first_seen"], "last_trended": row["last_trended"],
        "tier": row["tier"], "days_trended": row["days_trended"], "best_rank": row["best_rank"],
        "gain": row["gain"], "gain_period": row["gain_period"],
        "image": f"/images/{row['image']}" if row["image"] else None,
    }


class KB:
    """The store and the embedder behind one lock: the shared SQLite connection and the embedder serve one caller at a time."""

    def __init__(self, root, store, embedder):
        self.root, self.store, self.embedder = Path(root), store, embedder
        self.lock = threading.Lock()
        self._map_guard = threading.Lock()
        self._map = {"key": None, "data": None, "error": None, "running": None}  # the semantic map: computed once per state of the data
        self._index_key = self._data_key()  # the state of the data the vector index was opened at

    def status(self) -> dict:
        try:
            return json.loads((self.root / "status.json").read_text(encoding="utf-8-sig"))  # -sig: an editor may have added a BOM
        except (OSError, ValueError):
            return {"state": "never"}

    def repos(self, limit, offset=0, q=None, lang=None, tier=None, since=None, until=None, sort="gain") -> dict:
        with self.lock:
            text_ids = self.store.repo_ids_for_chunks(self.store.search_fts(fts_query(q), TEXT_MATCHES)) if q else None
            total, rows = self.store.list_page(limit, offset, q, text_ids, lang, tier, _iso(since), _iso(until), sort)
        return {"total": total, "items": [card_view(r) for r in rows]}

    def facets(self) -> dict:
        with self.lock:
            return self.store.facets()

    def cards(self, repo_ids) -> list[dict]:
        """Cards for these repositories, in the order given (an id that no longer exists is skipped)."""
        with self.lock:
            return [card_view(c) for i in repo_ids for c in self.store.list_cards(i)]

    def repo_row(self, full_name):
        with self.lock:
            return self.store.repo_by_name(full_name)

    def repo(self, full_name, full_history=False):
        with self.lock:
            row = self.store.repo_by_name(full_name)
            if row is None:
                return None
            card = self.store.list_cards(row["repo_id"])[0]
            sections = self.store.repo_chunks(row["repo_id"], "readme")
            shown = self.store.snapshots(row["repo_id"], None if full_history else HISTORY_SHOWN)
            total = self.store.snapshot_count(row["repo_id"])
        return {**card_view(card), "readme_path": row["readme_path"],
                "sections": [{"n": c["n"], "section": c["section"], "text": c["text"]} for c in sections],
                "history": shown, "history_total": total}

    def search(self, query, top=TOP_K, since=None, until=None, lang=None) -> list[dict]:
        self.refresh_index()
        with self.lock:
            found = hybrid_search(self.store, self.embedder, query, top=top, since=_iso(since), until=_iso(until), lang=lang)
        return [source_view(i, r) for i, r in enumerate(found, 1)]

    def _data_key(self):
        return (*self.store.fingerprint(), self.status().get("finished"))  # no KB lock: the map must not queue behind a slow page query

    _map_key = _data_key

    def refresh_index(self):
        """Reopen the vector index if the data changed since it was opened. A sync runs in another process (the viewer's Sync now,
        the scheduled task); the open Chroma handle does not see what it wrote and fails on the new chunks. Waits for any query
        that holds the lock, so a handle is never replaced under one."""
        with self.lock:
            key = self._data_key()
            if key != self._index_key:
                self.store.reopen_index()
                self._index_key = key

    def semantic_map(self) -> dict:
        """The map if it is ready for the current data, else {"state": "pending"} and a background computation is started
        (numpy work of a few seconds that must not hold the lock or the event loop). A failed computation is raised once, then retried."""
        key, m = self._map_key(), self._map
        with self._map_guard:
            if m["data"] is not None and m["key"] == key:
                return m["data"]
            if m["error"] is not None and m["key"] == key:
                err, m["error"] = m["error"], None
                raise err
            if m["running"] != key:
                m["running"] = key
                threading.Thread(target=self._compute_map, args=(key,), daemon=True, name="semantic-map").start()
        return {"state": "pending"}

    def _compute_map(self, key):
        try:
            self.refresh_index()
            ids, vectors = self.store.repo_vectors()  # no KB lock: Chroma serialises its own reads and the rows come from a connection of their own
            cards = self.store.map_rows()
            items = [{**cards[i], "id": i} for i in ids if i in cards]
            vectors = vectors[[n for n, i in enumerate(ids) if i in cards]] if len(items) != len(ids) else vectors
            points, clusters, edges = semmap.build(items, vectors)
            data = {"state": "ready", "clusters": clusters, "edges": edges, "items": [
                {"id": it["id"], "full_name": it["full_name"], "language": it["language"], "stars": it["stars"], "gain": it["gain"],
                 "gain_period": it["gain_period"], "rank": it["rank"], "description": (it["description"] or "")[:160], "topics": (it["topics"] or [])[:6],
                 "image": f"/images/{it['image']}" if it["image"] else None, **p}
                for it, p in zip(items, points)]}
            result, error = data, None
        except Exception as e:  # noqa: BLE001 - reported to the caller on its next request
            result, error = None, e
        with self._map_guard:
            self._map.update(key=key, data=result, error=error, running=None)
