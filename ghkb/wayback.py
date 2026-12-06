"""Archived copies of GitHub's trending page from the Wayback Machine. Read-only, no credentials."""
import re
import time

import httpx

CDX = "https://web.archive.org/cdx/search/cdx"
RAW = "https://web.archive.org/web/{ts}id_/https://github.com/trending"  # id_: the page as archived, without the toolbar
UA = "ghkb/1.0"
STAMP = re.compile(r"^\d{14}\Z")
RETRY = (429, 502, 503, 504)


class WaybackError(RuntimeError):
    """The archive did not give a usable answer."""


def wayback_client(transport=None) -> httpx.Client:
    """Redirects are followed: the archive answers a date with a redirect to the nearest capture."""
    return httpx.Client(headers={"User-Agent": UA}, timeout=60, follow_redirects=True, transport=transport)


def _get(client, url, sleep, params=None, tries=4, wait=2.0):
    last = "no attempt"
    for i in range(tries):
        try:
            r = client.get(url, params=params)
        except httpx.TransportError as e:
            last = repr(e)
        else:
            if r.status_code == 200:
                return r
            if r.status_code not in RETRY:
                raise WaybackError(f"{url}: HTTP {r.status_code}")
            last = f"HTTP {r.status_code}"
        if i < tries - 1:
            sleep(wait * 2**i)
    raise WaybackError(f"{url}: {last} after {tries} tries")


def cdx_stamps(client, start, end, sleep=time.sleep) -> list[str]:
    """One 14-digit capture stamp per day that has a 200 capture of /trending between the two dates (YYYY-MM-DD)."""
    r = _get(client, CDX, sleep, params={
        "url": "github.com/trending", "from": start.replace("-", ""), "to": end.replace("-", ""),
        "output": "json", "fl": "timestamp", "filter": "statuscode:200", "collapse": "timestamp:8",
    })
    if not r.text.strip():
        return []
    try:
        rows = r.json()[1:]  # the first row is the header
    except ValueError as e:
        raise WaybackError(f"the archive index is not JSON: {e}") from e
    return [row[0] for row in rows if row and STAMP.match(row[0])]


def fetch_capture(client, stamp, sleep=time.sleep) -> str:
    if not STAMP.match(stamp):
        raise ValueError(f"not a capture stamp: {stamp!r}")
    return _get(client, RAW.format(ts=stamp), sleep).text


def stamp_day(stamp) -> str:
    return f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
