"""Small file helpers: atomic JSON writes and a content hash for cache signatures."""
import hashlib
import json
import os
from pathlib import Path


def write_json_atomic(path, obj) -> None:
    """Write JSON next to the target and replace it, so a reader never sees a half-written file."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def sha16(path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()[:16]
