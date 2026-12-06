"""Build the chunks of stored repositories and (re-)embed the ones whose signature changed."""
import hashlib
import json

from .chunking import build_chunks
from .config import CHUNKER_VERSION


def signature(chunks, model) -> str:
    """Changes when the embedding model, the chunker version or anything about any chunk (text, key terms, ids, links) changes."""
    payload = json.dumps([model, CHUNKER_VERSION, chunks], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def ingest_repo(store, embedder, repo, force=False) -> dict:
    """`repo` is a fresh store row: its `sig` says what was embedded last time."""
    chunks = build_chunks(repo)
    sig = signature(chunks, embedder.model_name)
    if not force and repo.get("sig") == sig:
        return {"status": "unchanged", "chunks": len(chunks)}
    store.replace_repo_chunks(repo["repo_id"], chunks, embedder.embed_passages([c["text"] for c in chunks]), sig)
    return {"status": "ingested", "chunks": len(chunks)}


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


def ingest_all(store, embedder, force=False) -> dict:
    """Every stored repository, each independently: a failure is reported and the repository is retried on the next run."""
    summary = {"ingested": 0, "unchanged": 0, "chunks": 0, "failed": []}
    for repo in store.all_repos():
        try:
            result = ingest_repo(store, embedder, repo, force)
            summary[result["status"]] += 1
            summary["chunks"] += result["chunks"]
        except Exception as e:  # noqa: BLE001 - one bad repository must not block the rest
            summary["failed"].append({"repo_id": repo["repo_id"], "error": repr(e)})
    return summary
