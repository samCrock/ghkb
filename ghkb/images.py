"""Card images (spec 6.5): pick one image from a README, download it only from GitHub's own hosts, check what arrived, and save it
under a name that never comes from the URL. Anything else (other hosts, http, SVG, tiny or huge files) is refused."""
import logging
import os
import posixpath
import re
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

import httpx

from .config import IMAGE_CANDIDATES, IMAGE_MAX_BYTES, IMAGE_MIN_BYTES, IMAGE_REDIRECTS

log = logging.getLogger(__name__)
ALLOWED_HOSTS = {
    "raw.githubusercontent.com", "user-images.githubusercontent.com", "private-user-images.githubusercontent.com",
    "camo.githubusercontent.com", "opengraph.githubassets.com",
}
S3_HOST = re.compile(r"^github-production-user-asset-[a-z0-9]+\.s3\.amazonaws\.com$")  # where /user-attachments/ redirects to
# every run is bounded: an unbounded one rescans to the end of the README from each "![" or "<img", which a hostile README makes quadratic
IMG_REF = re.compile(r"""!\[[^\[\]]{0,300}+\]\(\s*<?([^)\s>]{1,1000}+)>?[^)]{0,200}+\)|<img\b[^<>]{0,1000}?\bsrc\s*=\s*["']([^"']{1,1000}+)["']""", re.I)  # possessive: no backtracking over the same text
SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)
SVG = re.compile(r"\.svg(\?|#|$)", re.I)


def host_allowed(url) -> bool:
    """https, no credentials, the default port, and a host on the allowlist (github.com only under /user-attachments/)."""
    try:
        u = urlsplit(url or "")
        port = u.port
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.username or u.password or port not in (None, 443):
        return False
    if host in ALLOWED_HOSTS or S3_HOST.match(host):
        return True
    return host == "github.com" and u.path.startswith("/user-attachments/")


def resolve(src, owner, repo, branch, readme_path):
    """An absolute URL for an image reference, or None. Relative paths are taken from the README's own directory (a leading /
    means the repository root) and map onto raw.githubusercontent.com; a path that climbs out of the repository is dropped."""
    src = (src or "").strip()
    if src.startswith("//"):
        return "https:" + src
    if SCHEME.match(src):
        return src  # absolute: host_allowed() decides
    path = src.split("#")[0].split("?")[0]
    path = path.lstrip("/") if path.startswith("/") else posixpath.join(posixpath.dirname(readme_path or ""), path)
    path = posixpath.normpath(path)
    if not src or path in (".", "") or path.startswith(".."):
        return None
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{quote(path, safe='/%')}"


def candidates(md, owner, repo, branch, readme_path) -> list[str]:
    """Allowed image URLs in README order, without repeats and without SVG, at most IMAGE_CANDIDATES."""
    out = []
    for m in IMG_REF.finditer(md or ""):
        raw = m.group(1) or m.group(2)
        url = resolve(raw, owner, repo, branch, readme_path)
        if url and not SVG.search(url) and host_allowed(url) and url not in out:
            out.append(url)
            if len(out) == IMAGE_CANDIDATES:
                break
    return out


def sniff(data: bytes):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def fetch_image(web, url, allowed=host_allowed, min_bytes=IMAGE_MIN_BYTES):
    """(bytes, extension) or None. Redirects are followed by hand, each hop checked against `allowed` before it is requested."""
    try:
        for _ in range(IMAGE_REDIRECTS + 1):
            if not allowed(url):
                return None
            with web.stream("GET", url) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    location = r.headers.get("location")
                    if not location:
                        return None
                    url = urljoin(url, location)
                    continue
                if r.status_code != 200 or int(r.headers.get("content-length") or 0) > IMAGE_MAX_BYTES:
                    return None
                data = bytearray()
                for part in r.iter_bytes():
                    data += part
                    if len(data) > IMAGE_MAX_BYTES:
                        return None
            ext = sniff(bytes(data[:16]))
            return (bytes(data), ext) if ext and len(data) >= min_bytes else None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:  # InvalidURL is not an HTTPError: a control character in a README link raised it
        log.debug("image fetch failed %s: %r", url, e)
        return None
    return None


def save_image(dest: Path, repo_id: int, data: bytes, ext: str) -> str:
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    name = f"{repo_id}.{ext}"
    for old in dest.glob(f"{repo_id}.*"):
        if old.name != name:
            old.unlink()
    tmp = dest / (name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dest / name)
    return name


def pick_image(web, repo, readme_text, readme_path, dest):
    """(file name, "readme") for the first README image that downloads, else (file name, "social") for the social preview,
    else (None, "none"). `repo` needs repo_id, owner, name and default_branch."""
    for url in candidates(readme_text or "", repo["owner"], repo["name"], repo["default_branch"], readme_path):
        got = fetch_image(web, url)
        if got:
            return save_image(dest, repo["repo_id"], *got), "readme"
    got = fetch_image(web, f"https://opengraph.githubassets.com/1/{repo['owner']}/{repo['name']}")
    if got:
        return save_image(dest, repo["repo_id"], *got), "social"
    return None, "none"
