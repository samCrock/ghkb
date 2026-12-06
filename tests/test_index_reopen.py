"""The server holds Chroma open while a sync (another process) writes to it; the old handle then fails on the new ids."""
import subprocess
import sys
import threading

from ghkb.service import KB
from ghkb.store import Store

WRITER = """
import sys, chromadb
from chromadb.config import Settings
col = chromadb.PersistentClient(path=sys.argv[1], settings=Settings(anonymized_telemetry=False)).get_collection(sys.argv[2])
col.upsert(ids=["new:meta:0", "new:readme:1"], embeddings=[[0.5] * 8, [0.6] * 8],
           metadatas=[{"repo_id": 99, "kind": "meta"}, {"repo_id": 99, "kind": "readme"}])
"""


def test_reopen_index_sees_what_another_process_wrote(tmp_path):
    store = Store(tmp_path / "kb", "test-model")
    store._col.upsert(ids=[f"old:meta:{i}" for i in range(30)], embeddings=[[0.1 + i * 0.01] * 8 for i in range(30)],
                      metadatas=[{"repo_id": i, "kind": "meta"} for i in range(30)])
    ids, _ = store.repo_vectors()  # the handle is warm, as in a running server
    assert 99 not in ids
    subprocess.run([sys.executable, "-c", WRITER, str(tmp_path / "kb" / "chroma"), store._col.name], check=True)
    store.reopen_index()
    ids, vectors = store.repo_vectors()
    assert 99 in ids and len(ids) == len(vectors) == 31


class StubStore:
    def __init__(self):
        self.version, self.reopened = 1, 0

    def fingerprint(self):
        return (self.version,)

    def reopen_index(self):
        self.reopened += 1


def test_the_index_is_reopened_only_when_the_data_changed(tmp_path):
    stub = StubStore()
    kb = KB(tmp_path, stub, None)
    kb.refresh_index()
    kb.refresh_index()
    assert stub.reopened == 0  # nothing happened since it was opened
    stub.version = 2  # a sync wrote
    kb.refresh_index()
    kb.refresh_index()
    assert stub.reopened == 1


def test_refreshing_the_index_waits_for_the_kb_lock(tmp_path):
    stub = StubStore()
    kb = KB(tmp_path, stub, None)
    stub.version = 2
    done = threading.Event()
    with kb.lock:
        threading.Thread(target=lambda: (kb.refresh_index(), done.set()), daemon=True).start()
        assert not done.wait(0.3) and stub.reopened == 0  # a query that holds the lock never has its handle swapped under it
    assert done.wait(5) and stub.reopened == 1
