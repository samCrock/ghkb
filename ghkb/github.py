"""GitHub REST client for the sync: repository details and READMEs. The token is sent to api.github.com and nowhere else."""
import base64
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone

import httpx

from .config import README_STORE_MAX

API = "https://api.github.com"
UA = "ghkb/1.0"
NAME = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\Z")


class GitHubError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class RepoGone(GitHubError):
    """404 or 451: the repository no longer exists (or is blocked)."""


class RateLimited(GitHubError):
    def __init__(self, status, reset):
        super().__init__(status, f"GitHub API rate limit reached (resets at {reset or 'an unknown time'})")
        self.reset = reset


def find_token(env=None, run=subprocess.run):
    """GITHUB_TOKEN, else `gh auth token`, else None (anonymous: 60 API calls an hour)."""
    env = os.environ if env is None else env
    if env.get("GITHUB_TOKEN"):
        return env["GITHUB_TOKEN"].strip() or None
    try:
        p = run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    token = (p.stdout or "").strip()
    return token if p.returncode == 0 and token else None


def api_client(token, transport=None) -> httpx.Client:
    """The only client that ever holds the token. httpx drops Authorization on a redirect to another origin."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": UA, "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(base_url=API, headers=headers, timeout=30, follow_redirects=True, transport=transport)


def web_client(transport=None) -> httpx.Client:
    """For the trending page and images: no credentials, redirects are followed by hand so every hop can be checked."""
    return httpx.Client(headers={"User-Agent": UA}, timeout=30, follow_redirects=False, transport=transport)


def valid_name(full_name) -> bool:
    """owner/name made of the characters GitHub allows, and no dot-only part: it goes into a URL path."""
    return bool(NAME.match(full_name or "")) and all(part not in (".", "..") for part in full_name.split("/"))


def _reset(value):
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _check(r):
    if r.status_code in (403, 429) and (r.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in r.headers):
        raise RateLimited(r.status_code, _reset(r.headers.get("x-ratelimit-reset")))
    if r.status_code in (404, 451):
        raise RepoGone(r.status_code, f"{r.request.url.path}: HTTP {r.status_code}")
    if r.status_code >= 400:
        raise GitHubError(r.status_code, f"{r.request.url.path}: HTTP {r.status_code}")


def get_repo(client, full_name) -> dict:
    if not valid_name(full_name):
        raise ValueError(f"not a repository name: {full_name!r}")
    r = client.get(f"/repos/{full_name}")
    _check(r)
    d = r.json()
    return {
        "repo_id": d["id"], "full_name": d["full_name"], "owner": d["owner"]["login"], "name": d["name"], "url": d["html_url"],
        "description": d.get("description"), "language": d.get("language"), "topics": d.get("topics") or [],
        "stars": d["stargazers_count"], "forks": d["forks_count"], "pushed_at": d.get("pushed_at"),
        "default_branch": d.get("default_branch") or "main",
    }


def get_readme(client, full_name):
    """{"sha", "path", "text"}, or None when the repository has no README. A README above the contents API's size limit comes
    back with no content: it keeps its sha and an empty text."""
    if not valid_name(full_name):
        raise ValueError(f"not a repository name: {full_name!r}")
    r = client.get(f"/repos/{full_name}/readme")
    if r.status_code == 404:
        return None
    _check(r)
    d = r.json()
    text = ""
    if d.get("encoding") == "base64":
        text = base64.b64decode(d.get("content") or "").decode("utf-8", "replace")[:README_STORE_MAX]
    return {"sha": d["sha"], "path": d["path"], "text": text}


def search_new_repos(client, since, min_stars, max_pages) -> list[dict]:
    """{"full_name", "stars", "forks", "size" (KB)} of repositories created on or after `since` with at least `min_stars`, most
    starred first. A name that is not a valid owner/name is dropped (it would go into a URL path)."""
    names = []
    for page in range(1, max_pages + 1):
        r = client.get("/search/repositories", params={"q": f"created:>={since.isoformat()} stars:>={min_stars}", "sort": "stars",
                                                       "order": "desc", "per_page": 100, "page": page})
        _check(r)
        items = r.json().get("items") or []
        names += [{"full_name": i["full_name"], "stars": i.get("stargazers_count") or 0, "forks": i.get("forks_count") or 0,
                   "size": i.get("size") or 0} for i in items if valid_name(i.get("full_name"))]
        if len(items) < 100:
            break
    return names


def star_gains(client, full_name, today) -> tuple[int, int]:
    """(stars on the better of today and yesterday, stars over the last seven days) from the star history endpoint, which
    counts stars per day without naming who starred. Its day boundaries are GitHub's, not necessarily UTC."""
    if not valid_name(full_name):
        raise ValueError(f"not a repository name: {full_name!r}")
    r = client.get(f"/repos/{full_name}/stargazers/history")
    _check(r)
    per_day = {}
    for w in r.json() or []:
        sunday = datetime.fromtimestamp(w["week"], timezone.utc).date()
        for i, n in enumerate(w["days"]):
            per_day[sunday + timedelta(days=i)] = n
    day = max(per_day.get(today, 0), per_day.get(today - timedelta(days=1), 0))
    return day, sum(per_day.get(today - timedelta(days=i), 0) for i in range(7))
