from pathlib import Path

import httpx
import pytest
from helpers_gh import trending_page

from ghkb.trending import TRENDING_URL, SourceBroken, fetch_trending, parse_trending

PAGE = (Path(__file__).parent / "fixtures" / "trending_weekly.html").read_text(encoding="utf-8")
DAILY = (Path(__file__).parent / "fixtures" / "trending_daily.html").read_text(encoding="utf-8")


def test_the_page_parses_into_ranked_repositories():
    assert parse_trending(PAGE) == [
        {"full_name": "acme/widget", "description": "A widget & gadget toolkit", "language": "C++", "stars": 34200, "gain": 27263, "rank": 1},
        {"full_name": "octo/skills", "description": "Skills for real engineers", "language": "Shell", "stars": 288991, "gain": 11139, "rank": 2},
        {"full_name": "plain/bare", "description": None, "language": None, "stars": 8460, "gain": 845, "rank": 3},
    ]


def test_a_page_without_articles_is_a_broken_source():
    with pytest.raises(SourceBroken, match="no repositories"):
        parse_trending("<html><body>Something else entirely</body></html>")
    with pytest.raises(SourceBroken):
        parse_trending("")


@pytest.mark.parametrize("cut", ['href="/acme/widget/stargazers"', "27,263 stars this week", 'href="/acme/widget" class="Link"'])
def test_one_article_missing_a_required_field_breaks_the_whole_page(cut):
    broken = PAGE.replace(cut, "XX", 1)  # a silent partial parse would skip repositories
    with pytest.raises(SourceBroken, match="1"):
        parse_trending(broken)


def web(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), headers={"User-Agent": "ghkb/1.0"})


def test_fetch_asks_for_the_weekly_page_once_without_a_token():
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("user-agent"), request.headers.get("authorization")))
        return httpx.Response(200, text=PAGE)

    assert len(fetch_trending(web(handler))) == 3
    assert seen == [(TRENDING_URL, "ghkb/1.0", None)]


def test_a_page_that_is_not_200_is_a_broken_source():
    with pytest.raises(SourceBroken, match="503"):
        fetch_trending(web(lambda r: httpx.Response(503, text="down")))


def test_a_daily_page_reads_stars_today_and_a_weekly_reader_refuses_it():
    page = trending_page([("acme/widget", "A widget", "Rust", 500, 30), ("octo/skills", None, None, 900, 20)], phrase="today")
    assert [(r["full_name"], r["gain"], r["rank"]) for r in parse_trending(page, "daily")] == [("acme/widget", 30, 1), ("octo/skills", 20, 2)]
    with pytest.raises(SourceBroken):
        parse_trending(page)  # weekly is the default


def test_lenient_mode_skips_what_it_cannot_read_and_never_raises():
    page = trending_page([("acme/widget", "A widget", "Rust", 500, 30), ("octo/skills", "S", "Shell", 900, 20)], phrase="today")
    broken = page.replace("30 stars today", "", 1)
    rows = parse_trending(broken, "daily", strict=False)
    assert [(r["full_name"], r["rank"]) for r in rows] == [("octo/skills", 2)]  # the rank is the position on the page
    assert parse_trending("<html>maintenance</html>", "daily", strict=False) == [] and parse_trending("", "daily", strict=False) == []
    with pytest.raises(SourceBroken):
        parse_trending(broken, "daily")


def test_an_archived_daily_page_from_2024_parses():
    rows = parse_trending(DAILY, "daily")
    assert len(rows) == 3 and rows[0]["full_name"] == "mediar-ai/screenpipe"
    assert all(r["gain"] > 0 and r["stars"] > 0 for r in rows)
