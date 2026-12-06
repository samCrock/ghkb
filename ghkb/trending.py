"""Read GitHub's weekly trending page. It is an unofficial interface: any surprise stops the run (SourceBroken) so a partial
parse never silently skips repositories."""
import html
import re

TRENDING_URL = "https://github.com/trending?since=weekly"

ARTICLE = re.compile(r'<article class="Box-row">(.*?)</article>', re.S)
NAME = re.compile(r'<h2[^>]*>.*?<a[^>]*href="/([^"/?#]+/[^"/?#]+)"', re.S)
DESC = re.compile(r'<p class="col-9[^>]*>(.*?)</p>', re.S)
LANG = re.compile(r'itemprop="programmingLanguage">([^<]+)<')
STARS = re.compile(r'href="/[^"]+/stargazers"[^>]*>\s*(?:<svg.*?</svg>)?\s*([\d,]+)', re.S)
GAINS = {  # the text after the gain number, by period
    "daily": re.compile(r"([\d,]+)\s+stars\s+today"),
    "weekly": re.compile(r"([\d,]+)\s+stars\s+this\s+week"),
    "monthly": re.compile(r"([\d,]+)\s+stars\s+this\s+month"),
}


class SourceBroken(Exception):
    """The trending page did not look like the trending page."""


def _int(text: str) -> int:
    return int(text.replace(",", ""))


def parse_trending(page: str, period: str = "weekly", strict: bool = True) -> list[dict]:
    """Strict (the live sync): any surprise raises SourceBroken. Lenient (the archive backfill): unreadable articles are skipped
    and a page with none returns [], because old pages are best effort."""
    gain_re = GAINS[period]
    articles = ARTICLE.findall(page or "")
    if not articles:
        if not strict:
            return []
        raise SourceBroken("the trending page has no repositories (its markup changed, or GitHub answered something else)")
    out, bad = [], 0
    for rank, art in enumerate(articles, 1):
        name, stars, gain = NAME.search(art), STARS.search(art), gain_re.search(art)
        if not (name and stars and gain):
            bad += 1
            continue
        desc, lang = DESC.search(art), LANG.search(art)
        out.append({
            "full_name": name.group(1),
            "description": html.unescape(re.sub(r"\s+", " ", desc.group(1))).strip() if desc else None,
            "language": lang.group(1).strip() if lang else None,
            "stars": _int(stars.group(1)), "gain": _int(gain.group(1)), "rank": rank,
        })
    if bad and strict:
        raise SourceBroken(f"{bad} of {len(articles)} repositories on the trending page lack a name, star count or weekly gain")
    return out


def fetch_trending(web) -> list[dict]:
    """`web` is an httpx.Client without credentials (the token is for api.github.com only)."""
    r = web.get(TRENDING_URL)
    if r.status_code != 200:
        raise SourceBroken(f"the trending page answered {r.status_code}")
    return parse_trending(r.text)
