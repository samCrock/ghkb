import os

import pytest

from ghkb.github import web_client
from ghkb.trending import fetch_trending

live = pytest.mark.skipif(not os.environ.get("GHKB_LIVE_TESTS"), reason="set GHKB_LIVE_TESTS=1 to read the real trending page (one request)")


@live
def test_the_real_weekly_page_still_parses():
    items = fetch_trending(web_client())
    assert items, "GitHub's trending page changed shape: the parser in ghkb/trending.py needs an update"
    for i, r in enumerate(items, 1):
        assert r["full_name"].count("/") == 1 and r["stars"] >= 0 and r["gain"] >= 0 and r["rank"] == i
