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
