"""Hybrid retrieval: dense and keyword search, reciprocal rank fusion, at most PER_REPO chunks per repository."""
import re

from .config import CANDIDATES, PER_REPO, RRF_K, TOP_K


def fts_query(question: str) -> str:
    """An FTS5 MATCH string from free text: every word as a quoted phrase, OR-ed, so punctuation and operators are inert."""
    words = [w.strip("?!.,;:()[]{}\"'`") for w in question.replace("\x00", "").split()]  # a NUL would end the SQL string
    return " OR ".join('"' + w.replace('"', '""') + '"' for w in words if re.search(r"\w", w))


def rrf(rankings, k=RRF_K) -> list[tuple[str, float]]:
    """Reciprocal rank fusion: ids by descending sum of 1/(k + rank) over the ranked lists (rank starts at 1); ties keep first appearance."""
    score, first = {}, {}
    for ranking in rankings:
        for rank, id_ in enumerate(ranking, 1):
            score[id_] = score.get(id_, 0.0) + 1.0 / (k + rank)
            first.setdefault(id_, len(first))
    return [(i, score[i]) for i in sorted(score, key=lambda i: (-score[i], first[i]))]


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
