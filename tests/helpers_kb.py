"""Stand-ins for the model and the row builders, so store/retrieval/ingest tests need no model download."""
import hashlib
import math
import re


class HashEmbedder:
    """Deterministic substitute for a sentence model: a hashed bag of words, so texts that share words are close."""

    model_name = "intfloat/multilingual-e5-base"

    def __init__(self, dims=128):
        self.dims = dims
        self.embedded = 0  # passages embedded so far (to prove unchanged repositories are not re-embedded)

    def _vec(self, text):
        v = [0.0] * self.dims
        for w in re.findall(r"\w+", text.lower()):
            v[int(hashlib.md5(w.encode("utf-8")).hexdigest(), 16) % self.dims] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_passages(self, texts):
        self.embedded += len(texts)
        return [self._vec(t) for t in texts]

    def embed_query(self, question):
        return self._vec(question)


def repo(repo_id=1, full_name="acme/widget", **fields):
    """The smallest repository row the store accepts."""
    owner, name = full_name.split("/")
    return {"repo_id": repo_id, "full_name": full_name, "owner": owner, "name": name,
            "url": f"https://github.com/{full_name}", "first_seen": "2026-10-13", **fields}


def chunk(id_, repo_id=1, text="some text", key=(), kind="readme", n=1, section=None, **fields):
    return {"id": id_, "repo_id": repo_id, "kind": kind, "n": n, "full_name": "acme/widget",
            "url": "https://github.com/acme/widget", "section": section, "key": list(key), "text": text, **fields}
