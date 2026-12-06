import httpx
import pytest

from ghkb.wayback import CDX, WaybackError, cdx_stamps, fetch_capture, stamp_day, wayback_client


def client(handler):
    return wayback_client(httpx.MockTransport(handler))


def test_the_index_lists_one_stamp_per_day_and_asks_for_collapsed_200s():
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json=[["timestamp"], ["20241001120000"], ["20241002130000"]])

    assert cdx_stamps(client(handler), "2024-10-01", "2024-10-31") == ["20241001120000", "20241002130000"]
    p = seen[0].params
    assert str(seen[0]).startswith(CDX) and p["url"] == "github.com/trending" and p["from"] == "20241001" and p["to"] == "20241031"
    assert p["collapse"] == "timestamp:8" and p["filter"] == "statuscode:200" and p["output"] == "json"


def test_an_empty_index_is_an_empty_list():
    assert cdx_stamps(client(lambda r: httpx.Response(200, text="")), "2024-10-01", "2024-10-31") == []


def test_a_temporary_failure_is_retried_with_a_growing_wait():
    answers = iter([503, 429, 200])
    sleeps = []

    def handler(request):
        status = next(answers)
        return httpx.Response(status, text="<html>page</html>")

    assert fetch_capture(client(handler), "20241001120000", sleep=sleeps.append) == "<html>page</html>"
    assert sleeps == [2.0, 4.0]


def test_it_gives_up_after_four_tries():
    sleeps = []
    with pytest.raises(WaybackError, match="503"):
        fetch_capture(client(lambda r: httpx.Response(503)), "20241001120000", sleep=sleeps.append)
    assert sleeps == [2.0, 4.0, 8.0]


def test_a_permanent_failure_is_not_retried():
    sleeps = []
    with pytest.raises(WaybackError, match="404"):
        fetch_capture(client(lambda r: httpx.Response(404)), "20241001120000", sleep=sleeps.append)
    assert sleeps == []


def test_a_stamp_that_is_not_fourteen_digits_never_reaches_a_url():
    asked = []
    with pytest.raises(ValueError):
        fetch_capture(client(lambda r: asked.append(r) or httpx.Response(200, text="x")), "2024/../x")
    assert asked == []


def test_the_day_of_a_stamp():
    assert stamp_day("20241001120000") == "2024-10-01"
