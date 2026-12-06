# ghkb: the rendered README on the left of the repository dialog

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (inline; no subagents unless the user says otherwise). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Opening a card shows the repository's README, rendered, on the left of the dialog instead of the repository image; the right panel keeps Overview and History.

**Architecture:** The server turns the stored raw README into a sanitized node tree (`markdown-it-py` for Markdown, the stdlib `html.parser` for the HTML inside it, one stack machine for both) and sends it as JSON; the page builds the DOM from the tree with its existing `h()` helper and never parses HTML. README images are fetched on demand by the server from GitHub's own hosts, cached under `images/readme/`, and served from there; the page only ever asks for an image by its number. Sanitizing and the image rules are tested with pytest; the pure viewer helpers with `node --test`; the DOM by checking real READMEs in the browser.

**Tech Stack:** Python (`.venv-kb`), `markdown-it-py` 3.0.0 (+ `mdurl` 0.1.2, to be pinned), FastAPI, `httpx` (`MockTransport` in tests), pytest; vanilla JS in the single `viewer.html`, `node --test`.

**Spec:** `docs/superpowers/specs/2026-10-15-ghkb-readme-view-design.md` (committed on branch `readme-view`). This plan runs on that branch. A prototype of the renderer was measured on all 2,300 stored READMEs before this plan was written: 0 failures, 39 s in total (worst 0.34 s), nothing truncated, maximum nesting depth 24, no tag, attribute or link outside the allowlists, hostile inputs (200 KB each of `<!--`, `<div>`, `&`, `[`, `![](`, `<`, a huge table) 0.01 to 1.65 s. The code in Task 2 is that prototype with two fixes it surfaced (an integer `start` on ordered lists crashed 139 READMEs; `https:host/x` without `//` must not become a link).

## How to run things

- Python tests: `.venv-kb/Scripts/python -m pytest -q` (not the system Python: it silently skips the store, api and sync tests). Baseline on this branch: **422 passed, 3 skipped**.
- JS tests: `npm test`. Baseline: **35 passed**.
- Browser checks use the real server (`kb` in `.claude/launch.json`, port 8765) on the real store (2,304 repositories; 2,300 have a README since the thresholds were set to `TIER_MIN_DAYS = 1`). It needs a restart after Task 3 (new routes) and each viewer edit only reloads the page (the HTML is served from disk).
- Commits: conventional, one per task, no attribution lines.

## Global Constraints

- The browser never parses HTML and never receives an image URL: the tree has only the tags and attributes of spec 4.2, images are `/api/repos/{owner}/{name}/readme-image/{n}` with `n` an index.
- No `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval(` or `new Function` except the one icon template (an existing test enforces it).
- The README is rendered from `repos.readme` (raw, stored, at most 200,000 characters). Nothing is refetched from GitHub to render text.
- Limits (spec 4.3): depth 40, 20,000 nodes, 100,000 characters per text node, 60 numbered images per README, link length 2,000, alt and title 300 characters.
- Links: only `http://`, `https://`, `mailto:` and `#…`, opened in a new tab with `rel="noopener noreferrer"`; a relative link resolves to `https://github.com/<owner>/<repo>/blob/<branch>/<path>`.
- Image fetches (spec 6): https, no credentials, port 443, hosts `raw.githubusercontent.com`, `user-images.githubusercontent.com`, `private-user-images.githubusercontent.com`, `camo.githubusercontent.com`, `avatars.githubusercontent.com`, `github-production-user-asset-*.s3.amazonaws.com`, and `github.com` only for `/user-attachments/…`, `/<owner>/<repo>/raw/…` and `/<owner>/<repo>/blob/…?raw=true`; at most 3 redirects, each hop checked; at most 5 MB; PNG, JPEG, GIF or WebP by their first bytes (no SVG); at least 100 bytes; at most 4 in flight; the store lock is never held while fetching; cache file names come from `sha1(url)`, never from URL text.
- Card-image rules in `ghkb/images.py` do not change (their defaults stay: 3,000-byte minimum, no avatars host).
- The server stays on 127.0.0.1 only (unchanged). Keyboard access, 44 px targets (40 px with a fine pointer) and the dark and light themes keep working.

## Review Focus

Failure modes the spec implies but a happy-path test would miss, most likely first. Each has a check in the task named in brackets.

1. **A hostile README.** HTML and entity tricks (`jav&#x09;ascript:`, `JaVaScript:`, `data:`, nested and unbalanced tags, `<script>`/`<style>`/`<svg>`/`<iframe>` bodies, `on*` and `style` attributes), `<details>` split across Markdown, and size or nesting bombs: nothing active reaches the tree, and parsing stays bounded in time. [Task 2 tests, Task 6 sweep]
2. **The image endpoint as a way to reach other servers.** The client sends only a number; a URL can never come from the client; a redirect to a non-GitHub host stops; an oversized, non-image or tiny response is refused; a failing image is not retried on every scroll; ten simultaneous requests for one image fetch it once; the store lock is free during a fetch; a half-written file is never served. [Task 1 and Task 3 tests]
3. **Dialog races and states.** Opening a repository, stepping to another with `[` / `]` while the README is still loading, a late answer for a repository that is no longer open, a failed load (retry), a README that is empty or missing, a very long README (811 KB of tree at most), a `#fragment` link inside the README (it must scroll the README, never be read as a repository address and close the dialog). [Task 5 browser checks]
4. **Section links.** `#owner/name&s=3` from a citation must land on the heading the chunk was cut under, including duplicate headings, headings built by HTML (`<h2>`), and a README whose section is not found (opens at the top, no error). [Task 4 tests, Task 5 browser check]
5. **Nothing else regressed.** Overview, History (with "Show all"), the copy buttons, the keys (`1` and `2` for the tabs, `[` and `]`, `t`, `c`, `?`), the 375 px layout and the old README-tab address. [Task 5 browser checks, Task 6]

---

## File structure

| File | Change |
|---|---|
| `ghkb/images.py` | `fetch_image` takes `allowed` and `min_bytes` (defaults keep the card behaviour) |
| `ghkb/readme_images.py` | new: README host rules and the on-demand image cache |
| `ghkb/readme_render.py` | new: README to sanitized tree, with an in-memory cache |
| `ghkb/api.py` | `GET …/readme`, `GET …/readme-image/{n}`, a `web` parameter for `create_app` |
| `requirements-kb.txt` | pin `markdown-it-py` and `mdurl` |
| `viewer.html` | pure helpers; the README pane; the panel without the README tab; keys, styles, footer |
| `viewer-logic.test.mjs` | tests for the helpers; the README-tab checks replaced |
| `tests/test_readme_images.py`, `tests/test_readme_render.py`, `tests/test_api_readme.py` | new |
| the three specs under `docs/superpowers/specs/` | amendments (Task 6) |

Line numbers below refer to `viewer.html` at commit `aeec47a` (about 1,160 lines); re-read before each edit.

---

### Task 1: README image rules and the on-demand image cache

**Files:**
- Modify: `ghkb/images.py` (`fetch_image`)
- Create: `ghkb/readme_images.py`, `tests/test_readme_images.py`

**Interfaces:**
- Produces: `images.fetch_image(web, url, allowed=host_allowed, min_bytes=IMAGE_MIN_BYTES)`; `readme_images.host_allowed(url) -> bool`; `readme_images.ReadmeImages(web, dest, parallel=4)` with `.file_for(repo_id, url) -> Path | None`; `readme_images.MEDIA` (extension to media type); constant `README_MIN_BYTES = 100`.
- Consumes: `images.ALLOWED_HOSTS`, `images.S3_HOST`, `images.sniff` and the existing `fetch_image` redirect and size logic.

- [ ] **Step 1: Write the failing tests** (`tests/test_readme_images.py`)

```python
import threading
import time

import httpx
import pytest

from ghkb import images
from ghkb.readme_images import MEDIA, ReadmeImages, host_allowed

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 200  # 208 bytes: a badge, too small for a card image, fine for a README


@pytest.mark.parametrize("url", [
    "https://raw.githubusercontent.com/o/r/main/a.png",
    "https://user-images.githubusercontent.com/1/a.png",
    "https://private-user-images.githubusercontent.com/1/a.png?jwt=x",
    "https://camo.githubusercontent.com/abc",
    "https://avatars.githubusercontent.com/u/1?v=4",
    "https://github-production-user-asset-6210df.s3.amazonaws.com/1/a.png",
    "https://github.com/user-attachments/assets/abc",
    "https://github.com/o/r/raw/main/a.png",
    "https://github.com/o/r/blob/main/a.png?raw=true",
    "https://github.com/o/r/blob/main/a.png?x=1&raw=True",
])
def test_these_hosts_may_serve_a_readme_image(url):
    assert host_allowed(url)


@pytest.mark.parametrize("url", [
    "http://raw.githubusercontent.com/o/r/main/a.png",          # not https
    "https://img.shields.io/badge/a-b-green",                    # a badge host
    "https://github.com/o/r/blob/main/a.png",                    # an HTML page, not the file
    "https://github.com/o/r/issues/1",
    "https://github.com.evil.example/user-attachments/x",
    "https://raw.githubusercontent.com.evil.example/a.png",
    "https://user:pw@raw.githubusercontent.com/a.png",
    "https://raw.githubusercontent.com:8443/a.png",
    "https://opengraph.githubassets.com/1/o/r",                   # the card-image social preview is not a README image
    "//raw.githubusercontent.com/a.png", "data:image/png;base64,AAAA", "", None,
])
def test_these_may_not(url):
    assert not host_allowed(url)


def test_the_card_image_rules_are_unchanged():
    assert not images.host_allowed("https://avatars.githubusercontent.com/u/1")
    assert images.host_allowed("https://opengraph.githubassets.com/1/o/r")
    web = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=PNG)))
    assert images.fetch_image(web, "https://raw.githubusercontent.com/a.png") is None  # 208 bytes: under the card minimum
    assert images.fetch_image(web, "https://raw.githubusercontent.com/a.png", min_bytes=100) == (PNG, "png")


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_an_image_is_fetched_once_cached_under_a_hashed_name_and_reused(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=PNG)

    store = ReadmeImages(client(handler), tmp_path / "readme")
    url = "https://raw.githubusercontent.com/o/r/main/dir/Weird Name (1).png"
    path = store.file_for(7, url)
    assert path and path.read_bytes() == PNG and path.suffix == ".png" and path.parent == tmp_path / "readme"
    assert path.name.startswith("7-") and "Weird" not in path.name and "/" not in path.name  # the name never comes from the URL
    assert store.file_for(7, url) == path and len(calls) == 1
    assert not list((tmp_path / "readme").glob("*.tmp"))


def test_a_failing_image_is_remembered_and_not_asked_again(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(404)

    store = ReadmeImages(client(handler), tmp_path / "readme")
    url = "https://raw.githubusercontent.com/o/r/main/gone.png"
    assert store.file_for(1, url) is None and store.file_for(1, url) is None and len(calls) == 1


@pytest.mark.parametrize("response", [
    httpx.Response(200, content=b"<html>not an image</html>" * 20),
    httpx.Response(200, content=b"\x89PNG\r\n\x1a\n" + b"\0" * 10),            # under 100 bytes
    httpx.Response(200, content=b"\x89PNG\r\n\x1a\n" + b"\0" * 5_100_000),      # over 5 MB
    httpx.Response(200, content=b"<svg xmlns='http://www.w3.org/2000/svg'/>" * 10),
])
def test_what_is_not_a_small_enough_real_image_is_refused(tmp_path, response):
    store = ReadmeImages(client(lambda r: response), tmp_path / "readme")
    assert store.file_for(1, "https://raw.githubusercontent.com/o/r/main/a.png") is None
    assert not list((tmp_path / "readme").glob("*"))


def test_a_redirect_off_the_allowlist_is_not_followed(tmp_path):
    asked = []

    def handler(request):
        asked.append(request.url.host)
        if request.url.host == "raw.githubusercontent.com":
            return httpx.Response(302, headers={"location": "https://internal.example/secret.png"})
        return httpx.Response(200, content=PNG)

    store = ReadmeImages(client(handler), tmp_path / "readme")
    assert store.file_for(1, "https://raw.githubusercontent.com/o/r/main/a.png") is None
    assert asked == ["raw.githubusercontent.com"]


def test_a_redirect_to_another_github_host_is_followed(tmp_path):
    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": "https://raw.githubusercontent.com/o/r/main/a.png"})
        return httpx.Response(200, content=PNG)

    store = ReadmeImages(client(handler), tmp_path / "readme")
    assert store.file_for(1, "https://github.com/o/r/raw/main/a.png") is not None


def test_many_requests_for_one_image_fetch_it_once(tmp_path):
    calls, gate = [], threading.Event()

    def handler(request):
        calls.append(1)
        gate.wait(2)
        return httpx.Response(200, content=PNG)

    store = ReadmeImages(client(handler), tmp_path / "readme")
    out = []
    threads = [threading.Thread(target=lambda: out.append(store.file_for(1, "https://raw.githubusercontent.com/o/r/main/a.png"))) for _ in range(10)]
    for t in threads:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in threads:
        t.join(5)
    assert len(calls) == 1 and len(out) == 10 and len({p for p in out}) == 1 and out[0] is not None


def test_at_most_four_fetches_run_at_once(tmp_path):
    active, peak, lock = [0], [0], threading.Lock()

    def handler(request):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.15)
        with lock:
            active[0] -= 1
        return httpx.Response(200, content=PNG)

    store = ReadmeImages(client(handler), tmp_path / "readme", parallel=4)
    threads = [threading.Thread(target=store.file_for, args=(1, f"https://raw.githubusercontent.com/o/r/main/{i}.png")) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert 1 < peak[0] <= 4


def test_a_half_written_file_is_never_served(tmp_path):
    dest = tmp_path / "readme"
    dest.mkdir()
    store = ReadmeImages(client(lambda r: httpx.Response(404)), dest)
    url = "https://raw.githubusercontent.com/o/r/main/a.png"
    (dest / (store.name(1, url) + ".tmp")).write_bytes(b"partial")
    assert store.file_for(1, url) is None


def test_media_types():
    assert MEDIA == {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_readme_images.py -q`
Expected: FAIL (`ghkb.readme_images` does not exist).

- [ ] **Step 3: Implement**

`ghkb/images.py`: change `fetch_image` so the allowlist and the minimum size are parameters (defaults keep the card behaviour):

```python
def fetch_image(web, url, allowed=host_allowed, min_bytes=IMAGE_MIN_BYTES):
    """(bytes, extension) or None. Redirects are followed by hand, each hop checked against `allowed` before it is requested."""
    try:
        for _ in range(IMAGE_REDIRECTS + 1):
            if not allowed(url):
                return None
```
and in the last lines of the function `return (bytes(data), ext) if ext and len(data) >= min_bytes else None`. The rest of the function is unchanged.

`ghkb/readme_images.py`:

```python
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
```

- [ ] **Step 4: Run to verify they pass, then the whole suite**

Run: `.venv-kb/Scripts/python -m pytest tests/test_readme_images.py -q` then `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS (existing `test_images.py` tests are unaffected by the new defaults).

- [ ] **Step 5: Commit**

```bash
git add ghkb/images.py ghkb/readme_images.py tests/test_readme_images.py
git commit -m "feat: README image host rules and an on-demand image cache"
```

---

### Task 2: The README renderer

**Files:**
- Create: `ghkb/readme_render.py`, `tests/test_readme_render.py`
- Modify: `requirements-kb.txt`

**Interfaces:**
- Produces: `readme_render.render(markdown, owner, repo, branch, readme_path) -> Rendered`; `Rendered(blocks: list, truncated: bool, image_urls: list[str])`; `readme_render.render_cached(row) -> Rendered` where `row` has `repo_id, readme_sha, readme, owner, name, default_branch, readme_path`; constants `MAX_DEPTH = 40`, `MAX_NODES = 20_000`, `MAX_TEXT = 100_000`, `MAX_IMAGES = 60`, `TAGS`.
- Node shape: a string, or `{"t": tag, "c": [children]}` (void tags `br`, `hr`, `img` have no `c`), plus `"a": {attributes}` when any are kept. Attributes per tag are exactly those of spec 4.2; an `img` node's `a` has `alt`, optional `title`, optional `n`.
- Consumes: `images.resolve`, `images.SVG`, `readme_images.host_allowed` (Task 1).

- [ ] **Step 1: Write the failing tests** (`tests/test_readme_render.py`)

```python
import json
import time

import pytest

from ghkb.readme_render import MAX_IMAGES, MAX_NODES, render, render_cached


def r(md, path="README.md"):
    return render(md, "acme", "widget", "main", path)


def walk(nodes):
    for n in nodes:
        if isinstance(n, str):
            continue
        yield n
        yield from walk(n.get("c", []))


def of(md, tag, path="README.md"):
    return [n for n in walk(r(md, path).blocks) if n["t"] == tag]


def text(node):
    return node if isinstance(node, str) else "".join(text(c) for c in node.get("c", []))


def depth(nodes, d=1):
    return max([d] + [depth(n.get("c", []), d + 1) for n in nodes if not isinstance(n, str)])


def test_markdown_basics():
    out = r("# Title\n\nA **bold** and *soft* and `code` line.\n\n> quoted\n\n- a\n- b\n\n3. c\n4. d\n\n---\n\n```py\nprint(1)\n```\n").blocks
    assert [n["t"] for n in out if not isinstance(n, str)] == ["h1", "p", "blockquote", "ul", "ol", "hr", "pre"]
    assert text(of("# Title", "h1")[0]) == "Title"
    assert [n["t"] for n in of("A **bold** and *soft* and `code`", "strong")] == ["strong"]
    assert of("3. c\n4. d", "ol")[0]["a"] == {"start": 3}  # an int from markdown-it: a regression the sweep found (139 READMEs crashed)
    assert text(of("```py\nprint(1)\n```", "pre")[0]) == "print(1)\n"
    assert of("- a\n- b", "ul")[0]["c"][0]["c"] == ["a"]  # a tight list has no paragraph inside its items


def test_tables_with_alignment_and_strikethrough():
    t = of("| a | b |\n|:--|--:|\n| 1 | 2 |\n\n~~gone~~", "table")[0]
    assert [n["t"] for n in t["c"]] == ["thead", "tbody"]
    cells = [n for n in walk([t]) if n["t"] in ("th", "td")]
    assert [c.get("a", {}).get("align") for c in cells] == ["left", "right", "left", "right"]
    assert text(of("~~gone~~", "del")[0]) == "gone"


def test_the_html_subset_becomes_nodes():
    p = of('<p align="center"><b>x</b> <i>y</i> <a href="https://e.com/a">z</a></p>', "p")[0]
    assert p["a"] == {"align": "center"}
    assert [n["t"] for n in p["c"] if not isinstance(n, str)] == ["strong", "em", "a"]
    assert [n["t"] for n in of("<center>c</center>", "div")] == ["div"] and of("<center>c</center>", "div")[0]["a"] == {"align": "center"}
    assert of('<table><tr><td colspan="2" rowspan="x" style="color:red">c</td></tr></table>', "td")[0]["a"] == {"colspan": 2}


def test_details_split_across_markdown_nests_properly():
    d = of("<details>\n<summary>More</summary>\n\n- item\n\n**bold**\n\n</details>\n\nafter", "details")
    assert len(d) == 1
    kinds = [n["t"] for n in d[0]["c"] if not isinstance(n, str)]
    assert kinds == ["summary", "ul", "p"]
    assert "after" not in text(d[0])
    assert of("<details open><summary>s</summary></details>", "details")[0]["a"] == {"open": True}


def test_stray_and_unbalanced_tags_do_not_break_the_tree():
    out = r("</div></p>text<div><b>open").blocks
    assert "text" in json.dumps(out) and of("</div></p>text<div><b>open", "strong")
    assert r("<p>one<p>two</p></p></p>after").blocks  # no exception, something sensible


@pytest.mark.parametrize("md", [
    "<script>alert(1)</script>after", "<style>x{color:red}</style>after", "<svg><text>alert</text></svg>after", "<iframe src=x>alert</iframe>after",
    "<form><input value=alert></form>after", "<textarea>alert</textarea>after", "<math>alert</math>after", "<noscript>alert</noscript>after",
    "<script>\n\nalert(1)\n\n</script>after",  # CommonMark does not end this HTML block at a blank line, but the parser must not either
    "<svg>\n\nalert\n\n</svg>after",             # this one it does end: the text between arrives as Markdown and must still be dropped
])
def test_active_content_and_its_text_are_dropped_and_the_rest_stays(md):
    out = json.dumps(r(md).blocks)
    assert "alert" not in out and "color:red" not in out and "after" in out


def test_event_handlers_styles_classes_and_ids_are_dropped_and_unknown_tags_keep_their_text():
    a = of('<a href="https://e.com" onclick="x()" style="x" class="c" id="i">t</a>', "a")[0]
    assert a["a"] == {"href": "https://e.com"}
    assert of('<img src="https://raw.githubusercontent.com/a/b/main/x.png" onerror="x()" width="9">', "img")[0]["a"].keys() <= {"alt", "title", "n"}
    assert "plain" in json.dumps(r("<blink>plain</blink> <marquee>text</marquee>").blocks)


@pytest.mark.parametrize("href", [
    "javascript:alert(1)", "JaVaScript:alert(1)", " javascript:alert(1)", "java\tscript:alert(1)", "jav&#x09;ascript:alert(1)", "jav&#x0A;ascript:1",
    "data:text/html,<script>1</script>", "vbscript:x", "file:///etc/passwd", "ftp://e.com/x", "https:github.com/x", "http:/x", "//", "",
])
def test_unsafe_or_odd_links_do_not_become_links(href):
    assert not of(f'<a href="{href}">t</a>', "a")
    assert "t" in json.dumps(r(f'<a href="{href}">t</a>').blocks)  # the text stays, only the link goes


@pytest.mark.parametrize("href,want", [
    ("https://e.com/x?y=1#z", "https://e.com/x?y=1#z"), ("http://e.com", "http://e.com"), ("mailto:a@b.c", "mailto:a@b.c"), ("#install", "#install"),
    ("//cdn.e.com/x", "https://cdn.e.com/x"), ("docs/a.md", "https://github.com/acme/widget/blob/main/docs/a.md"),
    ("/LICENSE", "https://github.com/acme/widget/blob/main/LICENSE"), ("./b.md", "https://github.com/acme/widget/blob/main/b.md"),
])
def test_links_that_are_kept(href, want):
    assert of(f'<a href="{href}">t</a>', "a")[0]["a"]["href"] == want


def test_a_relative_link_resolves_from_the_readme_directory_and_cannot_climb_out():
    assert of("[x](c.md)", "a", path="docs/README.md")[0]["a"]["href"] == "https://github.com/acme/widget/blob/main/docs/c.md"
    assert not of("[x](../../../etc/passwd)", "a") and text(of("[x](../../../etc/passwd)", "span")[0]) == "x"


def test_markdown_links_follow_the_same_policy():
    assert not of("[x](javascript:alert(1))", "a")  # markdown-it refuses the link itself: the text stays
    assert of("[x](https://e.com)", "a")[0]["a"] == {"href": "https://e.com"}


def test_images_get_numbers_when_a_github_host_may_serve_them():
    md = ("![a](https://raw.githubusercontent.com/o/r/main/a.png) ![b](docs/b.png \"T\") ![c](https://img.shields.io/badge/x-y-green) "
          "![d](https://raw.githubusercontent.com/o/r/main/d.svg) ![e](https://raw.githubusercontent.com/o/r/main/a.png) ![f](data:image/png;base64,AAAA) "
          '<img src="https://avatars.githubusercontent.com/u/1" alt="g">')
    out = r(md)
    imgs = of(md, "img")
    assert [i["a"].get("n") for i in imgs] == [0, 1, None, None, 0, None, 2]  # the same URL keeps its number; badges, SVG and data: are alt text
    assert [i["a"]["alt"] for i in imgs][:2] == ["a", "b"] and imgs[1]["a"]["title"] == "T"
    assert out.image_urls == ["https://raw.githubusercontent.com/o/r/main/a.png", "https://raw.githubusercontent.com/acme/widget/main/docs/b.png", "https://avatars.githubusercontent.com/u/1"]


def test_at_most_sixty_images_are_numbered():
    md = "\n\n".join(f"![i](https://raw.githubusercontent.com/o/r/main/{i}.png)" for i in range(MAX_IMAGES + 20))
    out = r(md)
    assert len(out.image_urls) == MAX_IMAGES
    assert [i["a"].get("n") for i in of(md, "img")][-1] is None


def test_caps_on_depth_nodes_and_text():
    assert depth(r("<div>" * 200 + "deep" + "</div>" * 200).blocks) <= 42
    big = r("<b>x</b> " * (MAX_NODES + 5000))
    assert big.truncated and sum(1 for _ in walk(big.blocks)) <= MAX_NODES
    huge = r("x" * 150_000)
    assert huge.truncated and len(text({"c": huge.blocks})) <= 100_000
    assert not r("small").truncated


def test_whitespace_between_table_parts_is_not_kept():
    t = of("<table>\n <tr>\n  <td>a</td>\n </tr>\n</table>", "table")[0]
    assert all(not isinstance(c, str) for c in t["c"] + t["c"][0]["c"])


@pytest.mark.parametrize("name,md", [
    ("unclosed comments", "<!--" * 50_000), ("open divs", "<div>" * 40_000), ("unterminated tags", '<a href="' * 20_000), ("ampersands", "&" * 200_000),
    ("brackets", "[" * 100_000), ("image openers", "![](" * 40_000), ("deep list", "".join("  " * i + "- x\n" for i in range(300))), ("blockquotes", ">" * 5_000 + " x"),
    ("script never closed", "<script>" + "x" * 150_000), ("svg never closed", "<svg>\n\n" + "text\n\n" * 20_000), ("huge table", "|a|b|\n|-|-|\n" + "|1|2|\n" * 20_000),
    ("less-than signs", "<" * 200_000), ("declarations", "<!" * 50_000), ("cdata", "<![CDATA[" * 20_000),
])
def test_a_hostile_readme_renders_in_bounded_time(name, md):
    start = time.time()
    out = r(md)
    assert time.time() - start < 6, name
    json.dumps(out.blocks)  # the tree is plain data


def test_output_is_json_and_deterministic():
    md = "# T\n\n<p align=center><img src='a.png'></p>\n\n| a |\n|---|\n| 1 |\n\n[x](y.md)"
    assert json.dumps(r(md).blocks) == json.dumps(r(md).blocks)


def test_the_cache_keys_on_the_repository_and_the_readme_and_keeps_64():
    row = {"repo_id": 1, "readme_sha": "s1", "readme": "# One", "owner": "o", "name": "n", "default_branch": "main", "readme_path": "README.md"}
    first = render_cached(row)
    assert render_cached(dict(row)) is first
    assert render_cached({**row, "readme_sha": "s2", "readme": "# Two"}) is not first
    for i in range(100, 170):
        render_cached({**row, "repo_id": i})
    assert render_cached(row) is not first  # evicted: 64 entries only
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_readme_render.py -q`
Expected: FAIL (`ghkb.readme_render` does not exist).

- [ ] **Step 3: Pin the dependency** (`requirements-kb.txt`, after the `httpx` line)

```
# README rendering (the repository dialog): CommonMark with tables, to a sanitized tree
markdown-it-py==3.0.0
mdurl==0.1.2
```

- [ ] **Step 4: Implement** (`ghkb/readme_render.py`)

```python
"""A README as a sanitized tree (spec 2026-10-15, section 4): Markdown and the HTML subset READMEs use become nodes of a fixed set of
tags, never HTML text. One stack machine takes events from both: markdown-it tokens and html.parser events, so Markdown can sit
inside HTML and the other way round (a <details> and its </details> usually arrive in different tokens)."""
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser

from markdown_it import MarkdownIt

from .images import SVG, resolve
from .readme_images import host_allowed

MAX_DEPTH, MAX_NODES, MAX_TEXT, MAX_IMAGES = 40, 20_000, 100_000, 60
TAGS = {"p", "div", "span", "h1", "h2", "h3", "h4", "h5", "h6", "a", "ul", "ol", "li", "blockquote", "pre", "code", "table", "thead", "tbody", "tr", "th", "td",
        "details", "summary", "em", "strong", "del", "kbd", "sup", "sub"}
ALIAS = {"b": "strong", "i": "em", "s": "del", "strike": "del", "u": "span", "center": "div", "section": "div", "article": "div", "main": "div",
         "header": "div", "footer": "div", "nav": "div", "aside": "div", "figure": "div", "figcaption": "p", "font": "span", "tt": "code", "small": "span", "big": "span"}
DROP = {"script", "style", "svg", "math", "iframe", "object", "form", "textarea", "template", "noscript", "title", "head", "select", "button"}  # their whole content goes
ALIGN_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th"}
SCHEME = re.compile(r"^([a-z][a-z0-9+.-]*):")
WEB = re.compile(r"^https?://", re.I)
MD = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])


@dataclass
class Rendered:
    blocks: list
    truncated: bool
    image_urls: list = field(default_factory=list)


class Builder:
    def __init__(self, owner, repo, branch, readme_path):
        self.ctx = (owner, repo, branch, readme_path)
        self.root = {"t": "root", "c": []}
        self.stack = [("root", self.root)]  # (source tag, node); node is None past the depth cap: the entry only keeps end tags matched
        self.drop = []
        self.nodes = 0
        self.truncated = False
        self.image_urls, self.numbers = [], {}

    def parent(self):
        for _, node in reversed(self.stack):
            if node is not None:
                return node
        return self.root

    def add(self, node):
        if self.nodes >= MAX_NODES:
            self.truncated = True
            return None
        self.nodes += 1
        self.parent()["c"].append(node)
        return node

    def text(self, s):
        if self.drop or not s:
            return
        parent = self.parent()
        if parent["t"] in ("table", "thead", "tbody", "tr", "ul", "ol") and not s.strip():
            return
        kids = parent["c"]
        if kids and isinstance(kids[-1], str):
            if len(kids[-1]) + len(s) > MAX_TEXT:
                self.truncated = True
                return
            kids[-1] += s
        elif self.nodes < MAX_NODES:
            self.nodes += 1
            kids.append(s[:MAX_TEXT])
            self.truncated |= len(s) > MAX_TEXT
        else:
            self.truncated = True

    def start(self, tag, attrs):
        if tag in DROP:
            self.drop.append(tag)
            return
        if self.drop:
            return
        if tag in ("br", "hr"):
            self.add({"t": tag})
            return
        if tag == "img":
            self.image(attrs.get("src"), attrs.get("alt"), attrs.get("title"))
            return
        t = ALIAS.get(tag, tag)
        if t not in TAGS:
            return  # unknown tag: dropped, its text stays
        node = None if len(self.stack) > MAX_DEPTH else self.add({"t": t, "c": []})
        if node is not None:
            self.attrs(node, attrs)
        self.stack.append((tag, node))

    def attrs(self, node, attrs):
        t, out = node["t"], {}
        if t == "a":
            href = clean_href(attrs.get("href"), self.ctx)
            if href is None:
                node["t"] = "span"
            else:
                out["href"] = href
        start = str(attrs.get("start") or "")  # markdown-it gives an int, an HTML attribute a string
        if t == "ol" and start.isdigit() and len(start) < 7:
            out["start"] = int(start)
        if t in ("td", "th"):
            for k in ("colspan", "rowspan"):
                v = str(attrs.get(k) or "")
                if v.isdigit() and 0 < int(v) <= 100:
                    out[k] = int(v)
        if t in ALIGN_TAGS:
            a = str(attrs.get("align") or "").lower().strip()
            if a in ("left", "center", "right"):
                out["align"] = a
        if t == "details" and "open" in attrs:
            out["open"] = True
        if out:
            node["a"] = out

    def end(self, tag):
        if tag in DROP:
            if tag in self.drop:
                while self.drop and self.drop.pop() != tag:
                    pass
            return
        if self.drop:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return  # a stray end tag matches nothing and is ignored

    def image(self, src, alt, title):
        if self.drop:
            return
        node = self.add({"t": "img", "a": {"alt": (alt or "")[:300]}})
        if node is None:
            return
        if title:
            node["a"]["title"] = title[:300]
        url = resolve(src, *self.ctx)
        if url and not SVG.search(url) and host_allowed(url):
            if url not in self.numbers and len(self.image_urls) < MAX_IMAGES:
                self.numbers[url] = len(self.image_urls)
                self.image_urls.append(url)
            if url in self.numbers:
                node["a"]["n"] = self.numbers[url]


def clean_href(raw, ctx):
    """The link to keep, or None: only http, https, mailto and #fragments; a relative link goes to GitHub's page for that file."""
    s = re.sub(r"[\x00-\x1f\x7f-\x9f]+", "", (raw or "").strip())[:2000]
    probe = re.sub(r"[\x00-\x20\x7f-\x9f]+", "", s)[:40].lower()  # browsers drop whitespace and control characters inside a scheme
    if not s:
        return None
    if s.startswith("#"):
        return s
    m = SCHEME.match(probe)
    if m:
        scheme = m.group(1)
        if scheme in ("http", "https"):
            return s if WEB.match(s) else None
        return s if scheme == "mailto" and s.lower().startswith("mailto:") else None
    if s.startswith("//"):
        return "https:" + s if len(s) > 2 else None
    owner, repo, branch, readme_path = ctx
    raw_url = resolve(s, owner, repo, branch, readme_path)
    prefix = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/"
    if raw_url and raw_url.startswith(prefix):
        return f"https://github.com/{owner}/{repo}/blob/{branch}/" + raw_url[len(prefix):]
    return None


class Html(HTMLParser):
    def __init__(self, b):
        super().__init__(convert_charrefs=False)  # with True the last text of a token waits for the next feed and lands after the Markdown that follows it
        self.b = b

    def handle_starttag(self, tag, attrs):
        self.b.start(tag, {k: (v if v is not None else "") for k, v in attrs})

    def handle_endtag(self, tag):
        self.b.end(tag)

    def handle_data(self, data):
        self.b.text(data)

    def handle_entityref(self, name):
        self.b.text(unescape(f"&{name};"))

    def handle_charref(self, name):
        self.b.text(unescape(f"&#{name};"))


def walk(tokens, b, html):
    for t in tokens:
        ty = t.type
        if ty == "inline":
            walk(t.children or [], b, html)
        elif ty in ("paragraph_open", "paragraph_close") and t.hidden:
            continue  # a tight list item has no paragraph
        elif ty.endswith("_open"):
            attrs = dict(t.attrs or {})
            if "style" in attrs and t.tag in ("th", "td"):
                attrs["align"] = attrs.pop("style").replace("text-align:", "")
            b.start(t.tag, attrs)
        elif ty.endswith("_close"):
            b.end(t.tag)
        elif ty == "text":
            b.text(t.content)
        elif ty == "softbreak":
            b.text("\n")
        elif ty == "hardbreak":
            b.start("br", {})
        elif ty == "code_inline":
            b.start("code", {})
            b.text(t.content)
            b.end("code")
        elif ty in ("fence", "code_block"):
            b.start("pre", {})
            b.start("code", {})
            b.text(t.content)
            b.end("code")
            b.end("pre")
        elif ty == "hr":
            b.start("hr", {})
        elif ty == "image":
            b.image(t.attrGet("src"), t.content, t.attrGet("title"))
        elif ty in ("html_block", "html_inline"):
            html.feed(t.content)


def render(markdown, owner, repo, branch, readme_path) -> Rendered:
    b = Builder(owner, repo, branch, readme_path)
    walk(MD.parse(markdown or ""), b, Html(b))
    return Rendered(b.root["c"], b.truncated, b.image_urls)


_CACHE, _LOCK = OrderedDict(), threading.Lock()


def render_cached(row) -> Rendered:
    """render() for a stored repository row, kept in memory (64 entries) by repository and README."""
    key = (row["repo_id"], row["readme_sha"], len(row["readme"]))
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    rendered = render(row["readme"], row["owner"], row["name"], row["default_branch"] or "main", row["readme_path"])
    with _LOCK:
        _CACHE[key] = rendered
        while len(_CACHE) > 64:
            _CACHE.popitem(last=False)
    return rendered
```

- [ ] **Step 5: Run to verify they pass, then the suite**

Run: `.venv-kb/Scripts/python -m pytest tests/test_readme_render.py -q` then `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS. If a parametrized hostile case exceeds 6 s, read which one before changing anything (the prototype's worst was 1.65 s on this machine).
- [ ] **Step 6: Commit**

```bash
git add ghkb/readme_render.py tests/test_readme_render.py requirements-kb.txt
git commit -m "feat: render a README into a sanitized node tree"
```

---

### Task 3: The README and image endpoints

**Files:**
- Modify: `ghkb/api.py`
- Create: `tests/test_api_readme.py`

**Interfaces:**
- Produces: `GET /api/repos/{owner}/{name}/readme` returns `{"blocks": [...], "truncated": bool}`, or `{"blocks": [], "truncated": false, "reason": "not-indexed"}` (tier 0) / `"none"` (tier 1 with an empty README); 404 for an unknown repository. `GET /api/repos/{owner}/{name}/readme-image/{n}` returns the image (`Content-Type` from `MEDIA`, `X-Content-Type-Options: nosniff`, `Cache-Control: max-age=86400`); 404 for an unknown repository, a number beyond the README's numbered images, or a failed fetch; 422 for a negative or non-integer number. `create_app(root, store, embedder, ask, isolation=…, web=None)`: `web` is the httpx client the image fetches use (default `ghkb.github.web_client()`, created when the app is built).
- Consumes: `readme_render.render_cached`, `MAX_IMAGES`; `readme_images.ReadmeImages`, `MEDIA` (Tasks 1 and 2).

- [ ] **Step 1: Write the failing tests** (`tests/test_api_readme.py`)

```python
import pytest

pytest.importorskip("chromadb", reason="run the suite with .venv-kb/Scripts/python", exc_type=ImportError)

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from helpers_kb import HashEmbedder, repo  # noqa: E402

from ghkb.api import create_app  # noqa: E402
from ghkb.store import Store  # noqa: E402

BASE = "http://127.0.0.1:8765"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 200
README = (
    "# Widget\n\nIntro with ![logo](docs/logo.png) and ![badge](https://img.shields.io/badge/a-b-green).\n\n"
    "<details>\n<summary>More</summary>\n\n- one\n\n</details>\n\n![shot](https://raw.githubusercontent.com/acme/widget/main/shot.png)\n"
)


class Web:
    """A fake image host that counts what the server asks for."""

    def __init__(self):
        self.asked, self.status = [], 200

    def __call__(self, request):
        self.asked.append(str(request.url))
        return httpx.Response(self.status, content=PNG) if self.status == 200 else httpx.Response(self.status)


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "repo"
    (root / "images").mkdir(parents=True)
    emb = HashEmbedder()
    store = Store(tmp_path / "store", emb.model_name, shared=True)
    store.upsert_repo(repo(1, "acme/widget", readme=README, readme_sha="s1", readme_path="README.md", default_branch="main", tier=1))
    store.upsert_repo(repo(2, "acme/light", tier=0))
    store.upsert_repo(repo(3, "acme/empty", readme="", readme_sha="", tier=1))
    web = Web()
    app = create_app(root, store, emb, lambda *a, **k: {"text": "x", "model": "m"}, web=httpx.Client(transport=httpx.MockTransport(web)))
    return type("Env", (), {"client": TestClient(app, base_url=BASE), "web": web, "root": root, "store": store})


def test_the_readme_comes_back_as_a_tree_with_numbered_images(env):
    d = env.client.get("/api/repos/acme/widget/readme").json()
    assert d["truncated"] is False and "reason" not in d
    kinds = [n["t"] for n in d["blocks"] if not isinstance(n, str)]
    assert kinds[0] == "h1" and "details" in kinds
    imgs = []

    def collect(nodes):
        for n in nodes:
            if not isinstance(n, str):
                if n["t"] == "img":
                    imgs.append(n["a"])
                collect(n.get("c", []))

    collect(d["blocks"])
    assert [i.get("n") for i in imgs] == [0, None, 1]  # the relative image and the raw.githubusercontent one are served, the badge is alt text
    assert "http" not in str([i for i in imgs])  # the page never receives an image URL
    assert env.client.get("/api/repos/ACME/Widget/readme").status_code == 200  # names are case-insensitive


def test_a_repository_without_a_readme_says_why(env):
    assert env.client.get("/api/repos/acme/light/readme").json() == {"blocks": [], "truncated": False, "reason": "not-indexed"}
    assert env.client.get("/api/repos/acme/empty/readme").json() == {"blocks": [], "truncated": False, "reason": "none"}
    assert env.client.get("/api/repos/nobody/nothing/readme").status_code == 404


def test_an_image_is_fetched_from_github_cached_and_served(env):
    r = env.client.get("/api/repos/acme/widget/readme-image/0")
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png" and r.headers["x-content-type-options"] == "nosniff" and "max-age" in r.headers["cache-control"]
    assert env.web.asked == ["https://raw.githubusercontent.com/acme/widget/main/docs/logo.png"]  # the README's relative path, resolved by the server
    assert env.client.get("/api/repos/acme/widget/readme-image/0").content == PNG and len(env.web.asked) == 1
    assert env.client.get("/api/repos/acme/widget/readme-image/1").status_code == 200
    assert env.web.asked[-1] == "https://raw.githubusercontent.com/acme/widget/main/shot.png"
    assert list((env.root / "images" / "readme").glob("1-*.png")) and not list((env.root / "images" / "readme").glob("*.tmp"))


def test_only_a_number_can_name_an_image(env):
    assert env.client.get("/api/repos/acme/widget/readme-image/2").status_code == 404      # past the numbered images
    assert env.client.get("/api/repos/acme/widget/readme-image/-1").status_code == 422
    assert env.client.get("/api/repos/acme/widget/readme-image/x").status_code == 422
    assert env.client.get("/api/repos/acme/widget/readme-image/60").status_code == 422     # beyond the cap of numbered images
    assert env.client.get("/api/repos/acme/widget/readme-image/0", params={"url": "https://evil.example/x.png"}).status_code == 200
    assert not any("evil" in a for a in env.web.asked)                                    # a query parameter is ignored
    assert env.client.get("/api/repos/nobody/nothing/readme-image/0").status_code == 404
    assert env.client.get("/api/repos/acme/light/readme-image/0").status_code == 404


def test_a_failed_fetch_is_a_404_and_is_not_repeated(env):
    env.web.status = 404
    assert env.client.get("/api/repos/acme/widget/readme-image/0").status_code == 404
    assert env.client.get("/api/repos/acme/widget/readme-image/0").status_code == 404
    assert len(env.web.asked) == 1


def test_a_changed_readme_is_rendered_again(env):
    first = env.client.get("/api/repos/acme/widget/readme").json()
    env.store.upsert_repo({"repo_id": 1, "readme": "# Other\n", "readme_sha": "s2"})
    second = env.client.get("/api/repos/acme/widget/readme").json()
    assert first != second and second["blocks"][0]["c"] == ["Other"]


def test_the_readme_routes_do_not_shadow_the_detail_route(env):
    assert env.client.get("/api/repos/acme/widget").status_code == 200
    assert "sections" in env.client.get("/api/repos/acme/widget").json()
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_api_readme.py -q`
Expected: FAIL (`create_app` takes no `web`; the routes do not exist).

- [ ] **Step 3: Implement** (`ghkb/api.py`)

Imports: add `from fastapi import Path as PathParam`; `from .github import web_client`; `from .readme_images import MEDIA, ReadmeImages`; `from .readme_render import MAX_IMAGES, render_cached`. Change the signature and add the cache object at the top of `create_app`:

```python
def create_app(root, store, embedder, ask, isolation=lambda: [], web=None) -> FastAPI:
    """ask(prompt, system, model) -> {"text", "model"}; isolation() -> problems (empty = the CLI has no tools); web: the client README images are fetched with."""
    root = Path(root)
    ...
    readme_images = ReadmeImages(web or web_client(), root / "images" / "readme")
```
(keep the lines that were already there; `readme_images` goes after `root = Path(root)` is set). Add the two routes after `api_repo`:

```python
    @app.get("/api/repos/{owner}/{name}/readme")
    def api_readme(owner: str, name: str):
        with store_lock:
            row = store.repo_by_name(f"{owner}/{name}")
        if row is None:
            raise HTTPException(404, "no such repository")
        if not row["readme"]:
            return {"blocks": [], "truncated": False, "reason": "not-indexed" if row["tier"] == 0 else "none"}
        done = render_cached(row)  # parsing needs no lock on the store
        return {"blocks": done.blocks, "truncated": done.truncated}

    @app.get("/api/repos/{owner}/{name}/readme-image/{n}")
    def api_readme_image(owner: str, name: str, n: Annotated[int, PathParam(ge=0, lt=MAX_IMAGES)]):
        with store_lock:
            row = store.repo_by_name(f"{owner}/{name}")
        if row is None or not row["readme"]:
            raise HTTPException(404, "no such image")
        urls = render_cached(row).image_urls  # the server names the URL, from the README: the client only sends a number
        if n >= len(urls):
            raise HTTPException(404, "no such image")
        path = readme_images.file_for(row["repo_id"], urls[n])  # a network fetch, with no lock on the store held
        if path is None:
            raise HTTPException(404, "the image could not be fetched")
        return FileResponse(path, media_type=MEDIA[path.suffix[1:]], headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "max-age=86400"})
```

- [ ] **Step 4: Run to verify they pass, then the suite**

Run: `.venv-kb/Scripts/python -m pytest tests/test_api_readme.py -q` then `.venv-kb/Scripts/python -m pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ghkb/api.py tests/test_api_readme.py
git commit -m "feat: README and README image endpoints"
```

---

### Task 4: Viewer helpers for headings, section links and README text

**Files:**
- Modify: `viewer.html` (the `kb-logic` block)
- Modify: `viewer-logic.test.mjs`

**Interfaces:**
- Produces, as function declarations inside `kb-logic` (so tests read them from the vm context): `slug(text)`, `nodeText(node)`, `headingIds(blocks) -> Map(node -> id)`, `findHeadingId(blocks, ids, text) -> id | null`, `lastHeading(path)`, `sectionHeading(sections, n) -> text | null`, `readmeText(blocks) -> string`.
- Removes: `readmeOnly` (nothing uses it after Task 5; its test goes too).
- Consumes: `norm` (already in the block).

- [ ] **Step 1: Write the failing tests** (`viewer-logic.test.mjs`)

Add `slug, nodeText, headingIds, findHeadingId, lastHeading, sectionHeading, readmeText` to the destructuring on line 14, drop `readmeOnly` from it, delete the test `a search hit that none of the card's own text explains was in the README` (it tests `readmeOnly`), and append:

```js
test("a heading's id follows GitHub's rule: lower case, punctuation dropped, spaces to hyphens", () => {
	assert.equal(slug("Getting Started"), "getting-started");
	assert.equal(slug("What's new? (v2.0)"), "whats-new-v20");
	assert.equal(slug("Crème brûlée"), "creme-brulee");
	assert.equal(slug("日本語 の 見出し"), "日本語-の-見出し");
	assert.equal(slug("  --  "), "--");
	assert.equal(slug(""), "");
	assert.equal(slug(null), "");
});

test("the text of a tree node, children included", () => {
	assert.equal(nodeText({ t: "h2", c: ["Install ", { t: "code", c: ["npm"] }, { t: "img", a: { alt: "x" } }] }), "Install npm");
	assert.equal(nodeText("plain"), "plain");
	assert.equal(nodeText({ t: "br" }), "");
});

test("headings get ids in document order, and a repeated heading gets a number", () => {
	const h = (t, text) => ({ t, c: [text] });
	const blocks = [h("h1", "Title"), { t: "p", c: ["x"] }, h("h2", "Install"), { t: "details", c: [h("h2", "Install"), h("h3", "Install")] }, h("h2", "!!!"), h("h2", "")];
	const ids = headingIds(blocks);
	assert.deepEqual([...ids.values()], ["title", "install", "install-1", "install-2", "section", "section-1"]);
	assert.equal(ids.get(blocks[2]), "install");
	assert.equal(ids.size, 6);
	assert.equal(headingIds([]).size, 0);
});

test("a heading is found by its text, ignoring case and punctuation, first one first", () => {
	const h = (text) => ({ t: "h2", c: [text] });
	const blocks = [h("Intro"), h("Install"), h("Install")];
	const ids = headingIds(blocks);
	assert.equal(findHeadingId(blocks, ids, "install"), "install");
	assert.equal(findHeadingId(blocks, ids, "Install!"), "install");
	assert.equal(findHeadingId(blocks, ids, "Nothing like it"), null);
	assert.equal(findHeadingId(blocks, ids, ""), null);
	assert.equal(findHeadingId(blocks, ids, null), null);
});

test("a cited chunk number names the heading it was cut under", () => {
	const sections = [{ n: 1, section: "Widget" }, { n: 2, section: "Install > Docker" }, { n: 3, section: null }];
	assert.equal(lastHeading("Install > Docker"), "Docker");
	assert.equal(lastHeading("Docker"), "Docker");
	assert.equal(lastHeading(null), "");
	assert.equal(sectionHeading(sections, 2), "Docker");
	assert.equal(sectionHeading(sections, 1), "Widget");
	for (const bad of [3, 9, 0, null, undefined]) assert.equal(sectionHeading(sections, bad), null, String(bad));
	assert.equal(sectionHeading(undefined, 1), null);
});

test("the plain text of a README keeps its paragraphs, list items and line breaks", () => {
	const blocks = [{ t: "h1", c: ["T"] }, { t: "p", c: ["a", { t: "br" }, "b ", { t: "strong", c: ["c"] }] }, { t: "ul", c: [{ t: "li", c: ["one"] }, { t: "li", c: ["two"] }] }, { t: "pre", c: [{ t: "code", c: ["x = 1\n"] }] }];
	assert.equal(readmeText(blocks), "T\n\na\nb c\n\n- one\n- two\n\nx = 1");
	assert.equal(readmeText([]), "");
});
```

- [ ] **Step 2: Run to verify they fail**

Run: `npm test`
Expected: FAIL (the new names are `undefined` in the context).

- [ ] **Step 3: Implement** (`viewer.html`, inside `/* kb-logic:start */ … /* kb-logic:end */`)

Delete `readmeOnly` with its comment, and add after `topicHits`:

```js
// the id a heading gets, and what an in-page link (#install) points at: GitHub's rule, lower case, punctuation dropped, spaces to hyphens
function slug(text) {
	return norm(String(text ?? "")).replace(/[^\p{L}\p{N}\s-]/gu, "").trim().replace(/\s+/g, "-");
}
// the text of a tree node and of everything under it (an image counts as nothing)
function nodeText(n) {
	return typeof n === "string" ? n : (n.c ?? []).map(nodeText).join("");
}
// unique ids for the headings of a README tree, in document order: "install", then "install-1" for a second heading with the same text
function headingIds(blocks) {
	const ids = new Map(), seen = new Map();
	const visit = (n) => {
		if (typeof n === "string") return;
		if (/^h[1-6]$/.test(n.t)) {
			const base = slug(nodeText(n)) || "section", k = seen.get(base) ?? 0;
			seen.set(base, k + 1);
			ids.set(n, k ? `${base}-${k}` : base);
		}
		(n.c ?? []).forEach(visit);
	};
	blocks.forEach(visit);
	return ids;
}
// the id of the first heading whose text matches `text` (case, accents and punctuation ignored), or null
function findHeadingId(blocks, ids, text) {
	const want = slug(text);
	if (!want) return null;
	for (const [node, id] of ids) if (slug(nodeText(node)) === want) return id;
	return null;
}
// "Install > Docker" -> "Docker": a README chunk cites the whole heading path, the page looks for the last heading
function lastHeading(path) {
	return String(path ?? "").split(" > ").pop().trim();
}
// the heading a cited chunk number was cut under, from the detail endpoint's sections, or null
function sectionHeading(sections, n) {
	const s = (sections ?? []).find((x) => x.n === n);
	return s?.section ? lastHeading(s.section) : null;
}
// a README as plain text for copying: a blank line between blocks, one line per list item and per <br>
function readmeText(blocks) {
	const walk = (n) => {
		if (typeof n === "string") return n;
		if (n.t === "br") return "\n";
		const inner = (n.c ?? []).map(walk).join("");
		if (n.t === "li") return `- ${inner.trim()}\n`;
		return /^(p|h[1-6]|ul|ol|blockquote|pre|table|details|div|tr)$/.test(n.t) ? `\n\n${inner}\n\n` : inner;
	};
	return blocks.map(walk).join("").replace(/\n{3,}/g, "\n\n").trim();
}
```

- [ ] **Step 4: Run to verify they pass**

Run: `npm test`
Expected: PASS. Run the parse check: `node -e "const h=require('fs').readFileSync('viewer.html','utf8'); const s=h.split('<script>')[1].split('</script>')[0]; new Function(s); console.log('script parses')"`.

- [ ] **Step 5: Commit**

```bash
git add viewer.html viewer-logic.test.mjs
git commit -m "feat: viewer helpers for README headings, section links and copy text"
```

---

### Task 5: The README pane in the dialog

**Files:**
- Modify: `viewer.html` (markup untouched; script and styles)
- Modify: `viewer-logic.test.mjs`

**Interfaces:**
- Consumes (Task 3): `GET /api/repos/{owner}/{name}/readme` and `…/readme-image/{n}`. Consumes (Task 4): `headingIds`, `findHeadingId`, `sectionHeading`, `readmeText`, `slug`. Existing: `DETAILS`, `PENDING`, `state`, `h()`, `reveal()`, `copy()`, `toast()`, `focusKey()`, `show()`, `openLinked()`.
- Produces: `READMES` (lower-case full name to `{ blocks, truncated, reason, ids }`, `{ error }` or `{ loading }`; 30 entries at most), `readmeDom(node, ids, r)`, `readmePane(r)`, `loadReadme(r)`, `paintReadme()`, `drawPanel()`; `TABS` is Overview and History; `state.tab` is `"overview"` or `"history"`.

- [ ] **Step 1: Write the failing static tests** (`viewer-logic.test.mjs`)

Replace the test `a repository without a README says why, and the repository arrows need a repository in the list` (it still holds in spirit; keep its second assertion) and add:

```js
test("the README is the left pane: the tree is built into elements from a fixed list, and the page never parses HTML", () => {
	assert.match(html, /api\(`\/api\/repos\/\$\{encodeURIComponent\(r\.owner\)\}\/\$\{encodeURIComponent\(r\.name\)\}\/readme`\)/);
	assert.match(html, /\/readme-image\/\$\{a\.n\}/);
	assert.doesNotMatch(html, /readmeView|id=`sec-|\.sec\b/); // the old README tab and its sections are gone
	const uses = html.match(/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function|DOMParser|createContextualFragment/g) ?? [];
	assert.deepEqual(uses, ["innerHTML"]); // still only the icon template
});

test("the page's element list is the server's tag list", () => {
	const py = readFileSync(new URL("./ghkb/readme_render.py", import.meta.url), "utf8");
	const serverTags = [...py.split("TAGS = {")[1].split("}")[0].matchAll(/"([a-z0-9]+)"/g)].map((m) => m[1]).sort();
	const pageTags = [...html.split("const README_ELEMENTS = new Set([")[1].split("])")[0].matchAll(/"([a-z0-9]+)"/g)].map((m) => m[1]).sort();
	assert.deepEqual(pageTags, serverTags);
});

test("links in a README are checked again in the page, open in a new tab and never change the address", () => {
	assert.match(html, /\^\(https\?:\|mailto:\|#\)/);
	assert.match(html, /rel: "noopener noreferrer"/);
	assert.match(html, /e\.preventDefault\(\);\s*scrollToHeading/);
});

test("the dialog has two tabs, and the keys 1 and 2 switch them", () => {
	assert.match(html, /const TABS = \[\["overview", "Overview"\], \["history", "History"\]\]/);
	assert.match(html, /\/\^\[12\]\$\/\.test\(e\.key\)/);
	assert.doesNotMatch(html, /\[1-3\]/);
});

test("a late README never paints into another repository's dialog", () => {
	assert.match(html, /state\.repo === r && dlg\.open\) \{ paintReadme\(\)/);
});
```
and add `import { readFileSync } ...` is already at the top of the file (line 3).

- [ ] **Step 2: Run to verify they fail**

Run: `npm test`
Expected: FAIL (the page still has `readmeView`, the three tabs and no `READMEs`).

- [ ] **Step 3: Replace the README code** (`viewer.html`, script)

1. `TABS` (line 566):

```js
const TABS = [["overview", "Overview"], ["history", "History"]];
```
2. Delete `readmeView` (lines 633-639). In `overviewView`, change the README row to read `["README", r.tier === 0 ? "not indexed (it only trended briefly)" : "indexed"]` (unchanged text; keep).
3. `panel()` (lines 663-690): remove the README branches. The body line becomes `else body = historyView(r, d);`, the `what` map `{ overview: "summary", history: "history" }`, and the copied text `k === "overview" ? repoText(r, null) : !d || d.error ? "" : d.history.map(...)` (the existing history mapping). Its hint line stays.
4. `refresh()` redraws only the right panel, so the README keeps its scroll position when a tab changes or the history grows:

```js
// the right panel alone: the README on the left keeps its scroll position
function drawPanel() {
	const old = $(".panel", dlg);
	if (old) old.replaceWith(panel(state.repo, tokens()));
}
function refresh() {
	const key = focusKey();
	drawPanel();
	if (key) $(key, dlg)?.focus();
	jumpToSection();
}
```
5. `openRepo` and `openLinked`: the README is always visible, so `openRepo` is just `state.tab = "overview"; show(r);` and in `openLinked` the `state.tab = "readme";` line becomes `state.tab = "overview";` (`show(r, l.s)` stays).
6. `jumpToSection` (lines 605-609) becomes:

```js
// an address with a section: once the README tree and the sections have both arrived, scroll to the heading the chunk was cut under (not found: stay at the top)
function jumpToSection() {
	if (state.jump == null || !state.repo) return;
	const k = state.repo.full_name.toLowerCase(), st = READMES.get(k), d = DETAILS.get(k), box = $("#rd", dlg);
	if (!st?.blocks || !d?.sections || !box) return; // the other one arrives later and tries again
	const head = sectionHeading(d.sections, state.jump), id = head && findHeadingId(st.blocks, st.ids, head);
	const el = id && box.querySelector(`[id="${CSS.escape(id)}"]`);
	if (el) reveal(box, el);
	state.jump = null;
}
```
7. Add the README pane code after `jumpToSection` (it uses `h`, `reveal`, `copy`, `toast`):

```js
/* ==== the README on the left ===================================================================== */
const READMES = new Map(); // lower-case full name -> { blocks, truncated, reason, ids } | { error } | { loading: true }, 30 at most
// the elements a tree node may become: the server only sends these tags, and anything else is skipped here too
const README_ELEMENTS = new Set(["p", "div", "span", "h1", "h2", "h3", "h4", "h5", "h6", "a", "ul", "ol", "li", "blockquote", "pre", "code", "table", "thead", "tbody", "tr", "th", "td", "details", "summary", "em", "strong", "del", "kbd", "sup", "sub"]);
const imageAlt = (alt) => h("span", { class: "rd-alt" }, alt ? `[${alt}]` : "[image]");
function readmeImage(a, r) {
	if (!Number.isInteger(a.n)) return imageAlt(a.alt); // not served: a badge, an SVG, past the cap
	const img = h("img", { src: `/api/repos/${encodeURIComponent(r.owner)}/${encodeURIComponent(r.name)}/readme-image/${a.n}`, alt: a.alt ?? "", title: a.title, loading: "lazy", decoding: "async" });
	img.addEventListener("error", () => img.replaceWith(imageAlt(a.alt)), { once: true });
	return img;
}
// a link to a heading inside the README scrolls the README; it must never touch the address, which names repositories
function scrollToHeading(href) {
	let id = href.slice(1);
	try { id = decodeURIComponent(id); } catch {}
	const box = $("#rd", dlg), el = box && (box.querySelector(`[id="${CSS.escape(id)}"]`) ?? box.querySelector(`[id="${CSS.escape(slug(id))}"]`));
	if (el) reveal(box, el);
}
function readmeDom(n, ids, r) {
	if (typeof n === "string") return n;
	const a = n.a ?? {};
	if (n.t === "br" || n.t === "hr") return h(n.t);
	if (n.t === "img") return readmeImage(a, r);
	if (!README_ELEMENTS.has(n.t)) return null;
	const props = {};
	if (a.align) props.class = `al-${a.align}`;
	if (a.colspan) props.colspan = a.colspan;
	if (a.rowspan) props.rowspan = a.rowspan;
	if (a.start != null) props.start = a.start;
	if (a.open) props.open = true;
	if (ids.has(n)) props.id = ids.get(n);
	if (n.t === "a") {
		if (typeof a.href === "string" && /^(https?:|mailto:|#)/i.test(a.href)) {
			props.href = a.href;
			if (a.href.startsWith("#")) props.onclick = (e) => { e.preventDefault(); scrollToHeading(a.href); };
			else { props.target = "_blank"; props.rel = "noopener noreferrer"; }
		} else return h("span", {}, ...(n.c ?? []).map((c) => readmeDom(c, ids, r)));
	}
	return h(n.t, props, ...(n.c ?? []).map((c) => readmeDom(c, ids, r)));
}
function readmePane(r) {
	const st = READMES.get(r.full_name.toLowerCase());
	let body;
	if (!st || st.loading) body = h("p", { class: "none", role: "status" }, "Loading the README…");
	else if (st.error) body = h("p", { class: "none" }, `Could not load the README: ${st.error} `, h("button", { class: "btn", type: "button", onclick: () => retryReadme(r) }, "Try again"));
	else if (st.reason) {
		const art = r.image ? h("img", { class: "rd-pic", src: r.image, alt: `Image from the README of ${r.full_name}` }) : h("div", { class: "ph big", "aria-hidden": "true" }, [...r.name][0]?.toUpperCase() ?? "?");
		body = h("div", { class: "rd-empty" }, art, h("p", { class: "none" }, st.reason === "not-indexed" ? "The README is not indexed: this repository only trended briefly. Open it on GitHub to read it." : "This repository has no README."));
	} else body = h("article", { class: "rd-body" }, ...st.blocks.map((n) => readmeDom(n, st.ids, r)), st.truncated ? h("p", { class: "none" }, "This README is very long: the rest is not shown. Open it on GitHub to read all of it.") : null);
	return h("div", { class: "rd", id: "rd", tabindex: "0", role: "region", "aria-label": `README of ${r.full_name}` }, body);
}
function paintReadme() {
	const old = $("#rd", dlg);
	if (old) old.replaceWith(readmePane(state.repo));
	const copyBtn = $("#copyreadme", dlg), st = READMES.get(state.repo.full_name.toLowerCase());
	if (copyBtn) copyBtn.hidden = !st?.blocks?.length;
}
async function loadReadme(r) {
	const k = r.full_name.toLowerCase(), cur = READMES.get(k);
	if (cur && !cur.error) return;
	READMES.delete(k);
	READMES.set(k, { loading: true });
	if (READMES.size > 30) READMES.delete(READMES.keys().next().value);
	try {
		const d = await api(`/api/repos/${encodeURIComponent(r.owner)}/${encodeURIComponent(r.name)}/readme`);
		READMES.set(k, { blocks: d.blocks, truncated: !!d.truncated, reason: d.reason ?? null, ids: headingIds(d.blocks) });
	} catch (err) { READMES.set(k, { error: err.message }); }
	if (state.repo === r && dlg.open) { paintReadme(); jumpToSection(); } // an answer for a repository that is no longer open paints nothing
}
function retryReadme(r) {
	READMES.delete(r.full_name.toLowerCase());
	paintReadme();
	loadReadme(r);
}
```
8. `show()` (lines 577-587) also starts the README: add `loadReadme(r);` after `loadDetail(r);`.
9. `draw()` (lines 692-705): the stage is a header with the copy button, the README pane and the repository arrows. Replace the `media` line and the `dlg.replaceChildren(...)` line:

```js
	const copyBtn = h("button", { class: "btn", id: "copyreadme", type: "button", "aria-label": "Copy README text", title: "Copy README text (C)", hidden: true, onclick: () => { const st = READMES.get(r.full_name.toLowerCase()); if (st?.blocks?.length) copy(readmeText(st.blocks), "Copied README text"); } }, svg("copy"), h("span", { class: "lbl" }, "Copy README text"));
	const bar = at >= 0 && list.length > 1 && h("div", { class: "bar" }, h("div", { class: "posts", role: "group", "aria-label": "Repositories" },
		iconBtn("up", "Previous repository ([)", () => step(-1), "ghost"), iconBtn("down", "Next repository (])", () => step(1), "ghost")));
	dlg.replaceChildren(head, h("div", { class: "dbody" }, h("div", { class: "stage" }, h("div", { class: "rdhead" }, h("span", {}, "README"), copyBtn), readmePane(r), bar), panel(r, t)));
	paintReadme();
```
(delete the old `const media = …` line and the old `const bar = …` statement it replaces; `paintReadme()` runs after the dialog is built so the copy button shows when the README is already cached.)
10. Keys: in the `keydown` handler (lines 825-831): `else if (e.key === "c") { const b = $("#copyreadme", dlg); if (b && !b.hidden) b.click(); else toast("No README to copy"); }`, `else if (e.key === "t") $("#rd", dlg)?.focus();`, and `/^[12]$/.test(e.key)` for the tabs. In `SHORTCUTS` (lines 798-802): "Text and copying" becomes `[[["c"], "Copy the README text"], [["C"], "Copy the name and link"], [["t"], "Move into the README, to scroll or select it"], [["1", "2"], "Switch tab: Overview, History"], [["Home", "End"], "First or last tab, while on the tabs"]]`.
11. Footer (in `init`): append to the footer sentence ` Opening a README fetches its GitHub-hosted images through this computer's server.`

- [ ] **Step 4: Replace the dialog styles** (`viewer.html`, CSS)

Delete the `.view` and `.view img, .view video` rules (lines 126-127), the `.sec`, `.sec h3` and `.sec .prose` rules (lines 216-218) and, in the `@media (max-width: 860px)` block, `.view { padding: 8px; }` (line 195). Change `.dbody` in that block to `grid-template-rows: minmax(0, 50%) minmax(0, 1fr);` and its comment to `/* the README takes the upper half, the panel the lower */`. Add after the `.bar` rule (line 128):

```css
.rdhead { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 0 12px 0 20px; min-height: 48px; border-bottom: 1px solid var(--line); font-size: var(--t-sm); font-weight: 600; color: var(--muted); }
.rd { flex: 1; min-height: 0; overflow: auto; padding: 8px 28px 32px; font-size: var(--t-md); line-height: 1.6; overflow-wrap: anywhere; }
.rd:focus-visible { outline-offset: -2px; }
.rd-body { max-width: var(--measure); margin: 0 auto; }
.rd-empty { display: grid; justify-items: center; gap: 12px; padding: 24px 0; }
.rd-pic { max-width: min(100%, 24rem); border-radius: var(--radius-sm); }
.rd h1, .rd h2, .rd h3, .rd h4, .rd h5, .rd h6 { margin: 1.4em 0 .5em; line-height: 1.25; }
.rd h1 { font-size: var(--t-xl); }
.rd h2 { font-size: var(--t-lg); padding-bottom: .25em; border-bottom: 1px solid var(--line); }
.rd h3 { font-size: var(--t-md); }
.rd h4, .rd h5, .rd h6 { font-size: var(--t-sm); }
.rd p, .rd ul, .rd ol, .rd blockquote, .rd pre, .rd table, .rd details { margin: 0 0 1em; }
.rd ul, .rd ol { padding-left: 1.5em; }
.rd blockquote { padding: 0 1em; color: var(--muted); border-left: 3px solid var(--line-strong); }
.rd code { padding: .1em .35em; font: .9em var(--mono); background: var(--surface-2); border-radius: 4px; }
.rd pre { padding: 12px 14px; overflow: auto; white-space: pre; background: var(--surface-2); border-radius: var(--radius-sm); }
.rd pre code { padding: 0; font-size: var(--t-sm); background: none; }
.rd table { display: block; max-width: 100%; overflow: auto; border-collapse: collapse; font-size: var(--t-sm); }
.rd th, .rd td { padding: 6px 10px; text-align: left; vertical-align: top; border: 1px solid var(--line); }
.rd th { background: var(--surface-2); }
.rd img { max-width: 100%; height: auto; vertical-align: middle; }
.rd a { color: var(--accent); }
.rd hr { margin: 1.5em 0; border: 0; border-top: 1px solid var(--line); }
.rd details > summary { font-weight: 600; cursor: pointer; }
.rd .al-center { text-align: center; }
.rd .al-right { text-align: right; }
.rd .al-left { text-align: left; }
.rd-alt { color: var(--muted); font-size: var(--t-sm); }
```
(the existing `@container … .lbl { display: none }` rule for narrow headers stays as it is.)

- [ ] **Step 5: Run the tests**

Run: `npm test` and the parse check from Task 4.
Expected: PASS.

- [ ] **Step 6: Restart the server and check it in the browser against the real store**

The new routes need a restart: `preview_stop` the running `kb` server, `preview_start` `{name: "kb"}`, wait for `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8765/api/facets` to print 200. Pick four READMEs that stress different things:

```bash
.venv-kb/Scripts/python - <<'EOF'
import sqlite3
db = sqlite3.connect("file:kb/kb.sqlite?mode=ro", uri=True)
def pick(label, sql):
    r = db.execute(sql).fetchone(); print(f"{label:28s} {r[0]}  ({r[1]})")
pick("html header + badges", "select full_name, length(readme) from repos where readme like '%<p align=\"center\">%' and readme like '%img.shields.io%' order by length(readme) limit 1 offset 20")
pick("long table", "select full_name, length(readme) from repos where readme like '%|---%' order by (length(readme) - length(replace(readme, '|', ''))) desc limit 1")
pick("nested details", "select full_name, length(readme) from repos where readme like '%<details>%' order by (length(readme) - length(replace(readme, '<details>', ''))) desc limit 1")
pick("very long", "select full_name, length(readme) from repos order by length(readme) desc limit 1")
pick("no readme", "select full_name, tier from repos where readme is null or readme = '' limit 1")
EOF
```
Then, in the browser (read the page with `javascript_tool` and `get_page_text`, screenshot where useful):

1. Open each of the four. The left pane shows the README: headings, lists, tables scrolling sideways inside the pane, code in boxes, collapsible sections opening, centred headers, images that loaded (not broken boxes), alt text where an image could not be served. No `<p align=`, `![`, or `|---|` text visible. The right panel shows Overview and History only; History "Show all" still works and does not reset the README's scroll position.
2. The very long README opens without freezing the page (time the open with `performance.now()` around the click and the next paint; it should be well under a second) and the "very long" note shows if the tree was truncated.
3. A tier-0 or empty README repository (the "no README" one) shows the placeholder or the image and the explanation, and the copy button is hidden.
4. Click a `#anchor` link inside a README: the README scrolls to the heading, the address does not change, the dialog stays open. Click an external link: a new tab opens with `rel="noopener noreferrer"` (check the attribute).
5. Step with `[` and `]` while a long README is loading: the dialog ends on the last repository, and the earlier README never paints into it.
6. The section link: take a cited source from the Ask page's sources, or build `#<owner>/<name>&s=<n>` for a repository whose `sections` has heading text (read it from `/api/repos/<owner>/<name>`), open it: the README scrolls to that heading. A section number that does not exist opens at the top with no error.
7. Keys: `1` and `2` switch the tabs, `3` does nothing, `t` moves focus into the README (a visible ring), `c` copies the README text (check `navigator.clipboard.readText()` or the toast), `?` lists the new text.
8. Stop the server briefly and open a card: "Could not load the README: … Try again"; restart and click Try again: it loads.
9. `resize_window` to `mobile` (375 px): the dialog stacks with the README on top (about half) and the panel below, no sideways page scroll; back to `desktop`. Toggle the theme: the README is readable in both.
10. `read_console_messages` with `onlyErrors`: none that the page itself caused (a failed image fetch from the server's side is a 404 on `readme-image`, which the page turns into alt text: expected for badges served from other hosts, which are never requested).

Fix what fails before committing.

- [ ] **Step 7: Commit**

```bash
git add viewer.html viewer-logic.test.mjs
git commit -m "feat: the README, rendered, on the left of the repository dialog"
```

---

### Task 6: The real-data sweep, spec amendments, final checks

**Files:**
- Modify: `docs/superpowers/specs/2026-10-13-ghkb-design.md`, `docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md`, `docs/superpowers/specs/2026-10-15-ghkb-readme-view-design.md`
- Not committed: the sweep script (run it, read it, throw it away)

- [ ] **Step 1: Sweep every stored README through the real module**

```bash
.venv-kb/Scripts/python - <<'EOF'
import json, re, sqlite3, time
from collections import Counter
from ghkb.readme_render import TAGS, render

db = sqlite3.connect("file:kb/kb.sqlite?mode=ro", uri=True)
rows = db.execute("select full_name, owner, name, default_branch, readme_path, readme from repos where readme is not null and readme != ''").fetchall()
ok_tags = TAGS | {"br", "hr", "img", "root", "span"}
fails, bad, st, worst, sizes = [], [], Counter(), (0, ""), []
t_all = time.time()

def check(n, who):
    if isinstance(n, str):
        return
    st["nodes"] += 1
    if n["t"] not in ok_tags:
        bad.append((who, n["t"]))
    for k, v in n.get("a", {}).items():
        if k == "href" and not re.match(r"(https?://|mailto:|#)", v):
            bad.append((who, "href", v[:50]))
        if k in ("on", "style", "class", "id", "src"):
            bad.append((who, "attr", k))
    if n["t"] == "img":
        st["img"] += 1
        st["img_numbered"] += "n" in n["a"]
    for c in n.get("c", []):
        check(c, who)

for full, owner, name, branch, path, text in rows:
    t0 = time.time()
    try:
        r = render(text, owner, name, branch or "main", path)
    except Exception as e:
        fails.append((full, repr(e)[:80]))
        continue
    dt = time.time() - t0
    worst = max(worst, (dt, full))
    st["truncated"] += r.truncated
    sizes.append(len(json.dumps(r.blocks)))
    for n in r.blocks:
        check(n, full)
sizes.sort()
print(f"{len(rows)} READMEs in {time.time()-t_all:.1f}s; failures {len(fails)} {fails[:2]}; worst {worst[0]:.2f}s {worst[1]}; truncated {st['truncated']}")
print(f"unexpected output: {len(bad)} {bad[:3]}")
print(f"images {st['img']}, numbered {st['img_numbered']} ({st['img_numbered']/max(st['img'],1):.0%}); tree JSON median {sizes[len(sizes)//2]//1000} KB, p90 {sizes[int(len(sizes)*.9)]//1000} KB, max {sizes[-1]//1000} KB")
EOF
```
Expected: 0 failures, 0 unexpected output, nothing truncated, every README under about a second, the numbered share of images roughly a quarter to a third (the prototype measured 23% with the card-image host rules; the README rules add `github.com` raw and `?raw=true` links). Put the measured numbers in the spec (step 2).

- [ ] **Step 2: Amend the specs**

In `docs/superpowers/specs/2026-10-15-ghkb-readme-view-design.md`: replace the evidence row "What the proxy can serve" and the section 10 item 2 percentages with the measured numbers from step 1 (a sentence "Measured on the built renderer, 2026-10-15: …"), and add under section 9 a line "As built: the dialog's left pane, `drawPanel` redraws the right panel alone so the README keeps its scroll position."

In `docs/superpowers/specs/2026-10-13-ghkb-design.md`: in section 2 (non-goals) remove "rendering README Markdown or HTML," from the list and add "(the repository dialog renders the README: see `2026-10-15-ghkb-readme-view-design.md`)"; in section 8 (viewer) change the detail-dialog sentence that lists the README tab to say the README is the left pane and the tabs are Overview and History; where the spec says viewing makes no third-party request, add "(the server fetches a README's images from GitHub's own hosts, once each, when the README is opened)". Find these lines first with `grep -n "rendering README\|README tab\|third-party" docs/superpowers/specs/2026-10-13-ghkb-design.md`.

In `docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md`: in section 7 add a bullet "The dialog's tabs are Overview and History (keys 1 and 2); the README is the left pane (see `2026-10-15-ghkb-readme-view-design.md`)."

- [ ] **Step 3: Full verification**

Run: `.venv-kb/Scripts/python -m pytest -q` and `npm test`.
Expected: all Python tests pass (422 baseline plus the new files: about 520, 3 skipped) and all JS tests pass (35 baseline, minus the one removed, plus about 11 new). Both counts go in the final message. Run `git status --short`: only the spec files are modified. Leave the server running on 8765 for the user.

- [ ] **Step 4: Commit**

```bash
git add docs/superpowers/specs/
git commit -m "docs: record the rendered README in the earlier specs, with measured numbers"
```

---

## Not in this plan (deliberate)

- SVG images, badge hosts other than GitHub's, emoji shortcodes, footnotes, task-list checkboxes, linking bare URLs, highlighting search words in the README (spec sections 2 and 10).
- Removing `chunking.excerpt`, `Store.list_cards()` without an id and the README head in `CARD` (already listed as unused by plan 2); the detail endpoint's `sections` stay because the section links and the heading lookup use them.
- A cap on the size of `images/readme/` (it is a cache: delete the folder at any time).

---

## Self-review (against the spec)

- **Spec coverage:** goal and right-panel change: Task 5. Endpoint, tree, tags and attributes, how a README becomes a tree, images and numbering, limits: Tasks 2 and 3. Image endpoint, caching, failure memory, headers, host rules, concurrency: Tasks 1 and 3. Viewer: the pane, links, headings and section jump, keys, states, narrow screens, footer: Tasks 4 and 5. Testing list: Tasks 1 to 4 (pytest, node), Task 5 (browser), Task 6 (sweep). Pinning the dependency: Task 2. Amendments to earlier specs: Task 6.
- **Placeholders:** none.
- **Type consistency:** `Rendered(blocks, truncated, image_urls)` is what `render`, `render_cached` and both routes use; the node shape (`t`, `a`, `c`) matches the viewer's `readmeDom`; image numbers are `a.n` in the tree and `{n}` in the route, validated against `MAX_IMAGES`; `ReadmeImages.file_for(repo_id, url)` is called with the row's `repo_id` and the URL derived from the tree; `headingIds` returns a `Map` keyed by node, which `readmeDom` reads with `ids.has(n)` and `findHeadingId(blocks, ids, text)` iterates.
- **Review Focus:** 1: the parametrized active-content, href and hostile-time tests and the sweep. 2: `test_readme_images.py` (hosts, redirects, size, type, one fetch, four at once, memo, atomic file) and `test_api_readme.py` (number only, ignored query parameter, 404s). 3 and 5: Task 5 step 6 checks 1 to 10. 4: Task 4's heading and section tests and Task 5 check 6.
