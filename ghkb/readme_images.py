"""README images (spec 2026-10-15, sections 5 and 6): which GitHub URLs may be fetched for a README, and a cache that fetches each
one once, on demand, and keeps it on disk. The card-image rules in images.py are separate and unchanged."""
import hashlib
import os
import re
import threading
from pathlib import Path
from urllib.parse import urlsplit

from .images import ALLOWED_HOSTS, S3_HOST, fetch_image

README_HOSTS = (ALLOWED_HOSTS - {"opengraph.githubassets.com"}) | {"avatars.githubusercontent.com"}
GITHUB_FILE = re.compile(r"^/(user-attachments/|[^/]+/[^/]+/raw/)")  # first hops that redirect to raw.githubusercontent.com or the S3 host
GITHUB_BLOB = re.compile(r"^/[^/]+/[^/]+/blob/")
README_MIN_BYTES = 100  # badges, icons and avatars are small
MEDIA = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}


def host_allowed(url) -> bool:
    """https, no credentials, the default port, and a GitHub image host (github.com only for attachments, raw files and ?raw=true blobs)."""
    try:
        u = urlsplit(url or "")
        port = u.port
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.username or u.password or port not in (None, 443):
        return False
    if host in README_HOSTS or S3_HOST.match(host):
        return True
    if host != "github.com":
        return False
    return bool(GITHUB_FILE.match(u.path)) or (bool(GITHUB_BLOB.match(u.path)) and "raw=true" in u.query.lower())


class ReadmeImages:
    """file_for(repo_id, url) -> the cached file, fetching it first if needed, or None. One fetch per URL however many requests ask
    at once, at most `parallel` fetches at a time, a failure remembered for the life of the process, files written atomically."""

    def __init__(self, web, dest, parallel=4):
        self.web, self.dest = web, Path(dest)
        self.gate = threading.Semaphore(parallel)
        self.lock = threading.Lock()
        self.busy, self.failed = {}, set()

    def name(self, repo_id, url) -> str:
        return f"{repo_id}-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:12]}"

    def _cached(self, repo_id, url):
        for path in self.dest.glob(self.name(repo_id, url) + ".*"):
            if path.suffix != ".tmp":
                return path
        return None

    def file_for(self, repo_id, url):
        hit = self._cached(repo_id, url)
        if hit:
            return hit
        with self.lock:
            if url in self.failed:
                return None
            wait = self.busy.setdefault(url, threading.Lock())
        with wait:  # the other requests for this image wait here, then find the file
            hit = self._cached(repo_id, url)
            if hit:
                return hit
            with self.lock:
                if url in self.failed:
                    return None
            with self.gate:
                got = fetch_image(self.web, url, host_allowed, README_MIN_BYTES)
            if got is None:
                with self.lock:
                    self.failed.add(url)
                return None
            data, ext = got
            self.dest.mkdir(parents=True, exist_ok=True)
            path = self.dest / f"{self.name(repo_id, url)}.{ext}"
            tmp = self.dest / f"{self.name(repo_id, url)}.tmp"
            tmp.write_bytes(data)
            os.replace(tmp, path)
            return path
