import time

import httpx
import pytest

from ghkb.config import IMAGE_MAX_BYTES, IMAGE_MIN_BYTES
from ghkb.images import candidates, fetch_image, host_allowed, pick_image, resolve, save_image, sniff

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 4000
JPG = b"\xff\xd8\xff\xe0" + b"\0" * 4000
GIF = b"GIF89a" + b"\0" * 4000
WEBP = b"RIFF\0\0\0\0WEBP" + b"\0" * 4000
RAW = "https://raw.githubusercontent.com/acme/widget/main"
S3 = "https://github-production-user-asset-6210df.s3.amazonaws.com/1/a.png"


@pytest.mark.parametrize("url", [
    "https://raw.githubusercontent.com/a/b/main/x.png", "https://user-images.githubusercontent.com/1/a.png",
    "https://private-user-images.githubusercontent.com/1/a.png?jwt=x", "https://camo.githubusercontent.com/abc",
    "https://github.com/user-attachments/assets/abc", S3, "https://opengraph.githubassets.com/1/a/b",
])
def test_github_hosts_are_allowed(url):
    assert host_allowed(url)


@pytest.mark.parametrize("url", [
    "http://raw.githubusercontent.com/a/b/main/x.png", "https://evil.example/x.png", "https://127.0.0.1/x.png", "https://localhost/x.png",
    "https://[::1]/x.png", "https://192.168.1.5/x.png", "https://github.com/acme/widget/raw/main/x.png", "https://github.com/user-attachment/assets/x",
    "https://raw.githubusercontent.com.evil.example/x.png", "https://evil.example/raw.githubusercontent.com/x.png",
    "https://user@raw.githubusercontent.com/x.png", "https://raw.githubusercontent.com:8443/x.png", "https://raw.githubusercontent.com:99999/x.png",
    "https://github-production-user-asset-1.s3.amazonaws.com.evil.example/a.png", "https://other-bucket.s3.amazonaws.com/a.png",
    "data:image/png;base64,AAAA", "file:///etc/passwd", "ftp://raw.githubusercontent.com/x.png", "//raw.githubusercontent.com/x.png", "", "not a url",
])
def test_everything_else_is_refused(url):
    assert not host_allowed(url)


def test_relative_paths_resolve_against_the_readmes_own_directory():
    assert resolve("./assets/logo.png", "acme", "widget", "main", "README.md") == f"{RAW}/assets/logo.png"
    assert resolve("img/a b.png", "acme", "widget", "main", "docs/README.md") == f"{RAW}/docs/img/a%20b.png"
    assert resolve("/static/x.png", "acme", "widget", "main", "docs/README.md") == f"{RAW}/static/x.png"
    assert resolve("../img/x.png?raw=true#f", "acme", "widget", "main", "docs/README.md") == f"{RAW}/img/x.png"
    assert resolve("//user-images.githubusercontent.com/1/a.png", "a", "b", "main", "README.md") == "https://user-images.githubusercontent.com/1/a.png"
    assert resolve("https://x.example/a.png", "a", "b", "main", "README.md") == "https://x.example/a.png"  # absolute: judged later by host_allowed


@pytest.mark.parametrize("src", ["../../x.png", "../x.png", "a/../../x.png", "/../x.png", "", "."])
def test_a_path_that_climbs_out_of_the_repository_is_dropped(src):
    assert resolve(src, "acme", "widget", "main", "README.md") is None


def test_candidates_come_in_readme_order_allowed_only_deduplicated_and_capped():
    md = "\n".join([
        "[![Build](https://img.shields.io/badge/x.svg)](https://ci.example)",           # not an allowed host
        "![logo](./assets/logo.png)",                                                    # first usable
        '<img src="http://127.0.0.1/secret.png">',                                       # internal and not https
        '<p><img alt="x" width="100" src="docs/two.png"></p>',
        "![again](./assets/logo.png)",                                                   # duplicate
        "![vector](./assets/logo.svg)",                                                  # svg is never used
        "![cdn](https://cdn.example/x.png)", "![t](https://github.com/user-attachments/assets/abc)",
        "![4](a4.png) ![5](a5.png) ![6](a6.png) ![7](a7.png)",
    ])
    got = candidates(md, "acme", "widget", "main", "README.md")
    assert got == [f"{RAW}/assets/logo.png", f"{RAW}/docs/two.png", "https://github.com/user-attachments/assets/abc", f"{RAW}/a4.png", f"{RAW}/a5.png"]


def test_markdown_titles_and_angle_brackets_do_not_break_candidates():
    md = '![x](./a.png "a title") ![y](<./b.png>)'
    assert candidates(md, "acme", "widget", "main", "README.md") == [f"{RAW}/a.png", f"{RAW}/b.png"]


def test_the_file_type_is_read_from_the_first_bytes_not_the_name():
    assert [sniff(b) for b in (PNG, JPG, GIF, WEBP)] == ["png", "jpg", "gif", "webp"]
    assert sniff(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>") is None and sniff(b"") is None and sniff(b"RIFF\0\0\0\0WAVE") is None


def web(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def serve(files):
    """handler answering {url: (status, body, headers)} and recording every url asked."""
    asked = []

    def handler(request):
        asked.append(str(request.url))
        status, body, headers = files.get(str(request.url), (404, b"", {}))
        return httpx.Response(status, content=body, headers=headers)

    handler.asked = asked
    return handler


def test_an_image_is_downloaded_and_typed():
    h = serve({f"{RAW}/a.png": (200, PNG, {})})
    assert fetch_image(web(h), f"{RAW}/a.png") == (PNG, "png")


def test_a_redirect_to_another_allowed_host_is_followed_and_to_an_unlisted_one_is_not():
    h = serve({"https://github.com/user-attachments/assets/x": (302, b"", {"location": S3}), S3: (200, PNG, {}),
               "https://github.com/user-attachments/assets/evil": (302, b"", {"location": "https://evil.example/a.png"}),
               "https://evil.example/a.png": (200, PNG, {})})
    assert fetch_image(web(h), "https://github.com/user-attachments/assets/x") == (PNG, "png")
    assert fetch_image(web(h), "https://github.com/user-attachments/assets/evil") is None
    assert "https://evil.example/a.png" not in h.asked  # the hop is refused before it is requested


def test_a_redirect_loop_and_a_redirect_to_http_end_quietly():
    loop = serve({f"{RAW}/a.png": (302, b"", {"location": f"{RAW}/a.png"})})
    assert fetch_image(web(loop), f"{RAW}/a.png") is None and len(loop.asked) <= 4
    down = serve({f"{RAW}/a.png": (301, b"", {"location": "http://raw.githubusercontent.com/a.png"})})
    assert fetch_image(web(down), f"{RAW}/a.png") is None and len(down.asked) == 1


def test_things_that_are_not_good_images_are_refused():
    files = {
        f"{RAW}/svg": (200, b"<svg xmlns='http://www.w3.org/2000/svg'>" + b" " * 4000 + b"</svg>", {}),
        f"{RAW}/tiny": (200, PNG[:100], {}),
        f"{RAW}/html": (200, b"<html>" + b" " * 4000, {}),
        f"{RAW}/big": (200, PNG + b"\0" * IMAGE_MAX_BYTES, {}),
        f"{RAW}/missing": (404, b"", {}),
        f"{RAW}/error": (500, b"boom", {}),
        f"{RAW}/liar": (200, PNG, {"content-length": str(IMAGE_MAX_BYTES + 1)}),
    }
    for name in files:
        assert fetch_image(web(serve(files)), name) is None, name
    assert IMAGE_MIN_BYTES <= len(PNG)


def test_a_network_error_is_a_refusal_not_a_crash():
    def boom(request):
        raise httpx.ConnectError("down")

    assert fetch_image(web(boom), f"{RAW}/a.png") is None


def test_saving_names_the_file_after_the_repository_and_drops_an_older_extension(tmp_path):
    assert save_image(tmp_path / "images", 7, PNG, "png") == "7.png"
    assert save_image(tmp_path / "images", 7, JPG, "jpg") == "7.jpg"
    assert sorted(p.name for p in (tmp_path / "images").iterdir()) == ["7.jpg"]
    save_image(tmp_path / "images", 70, PNG, "png")  # another repository whose id starts the same way
    assert sorted(p.name for p in (tmp_path / "images").iterdir()) == ["7.jpg", "70.png"]


REPO = {"repo_id": 5, "owner": "acme", "name": "widget", "default_branch": "main"}


def test_the_first_readme_image_that_downloads_wins(tmp_path):
    h = serve({f"{RAW}/b.png": (200, PNG, {})})  # a.png is a 404, b.png works
    md = "![a](a.png) ![b](b.png) ![c](c.png)"
    assert pick_image(web(h), REPO, md, "README.md", tmp_path) == ("5.png", "readme")
    assert (tmp_path / "5.png").read_bytes() == PNG and f"{RAW}/c.png" not in h.asked


def test_without_a_usable_readme_image_the_social_preview_is_the_fallback(tmp_path):
    social = "https://opengraph.githubassets.com/1/acme/widget"
    h = serve({social: (200, JPG, {})})
    assert pick_image(web(h), REPO, "no images here", "README.md", tmp_path) == ("5.jpg", "social")
    assert pick_image(web(h), REPO, None, None, tmp_path) == ("5.jpg", "social")


def test_no_image_at_all_is_none_and_nothing_is_written(tmp_path):
    assert pick_image(web(serve({})), REPO, "![a](a.png)", "README.md", tmp_path) == (None, "none")
    assert list(tmp_path.iterdir()) == []


def test_hostile_readme_images_never_leave_github(tmp_path):
    h = serve({})
    md = '![a](http://127.0.0.1:8080/x.png) ![b](https://localhost/x.png) <img src="https://169.254.169.254/latest/meta-data"> ![c](https://evil.example/x.png)'
    pick_image(web(h), REPO, md, "README.md", tmp_path)
    assert h.asked == ["https://opengraph.githubassets.com/1/acme/widget"]  # only the fallback, which is on the allowlist


def test_a_url_httpx_refuses_is_a_refusal_not_a_crash():
    assert fetch_image(web(serve({})), "https://raw.githubusercontent.com/a/b/main/c\x01.png") is None


@pytest.mark.parametrize("hostile", ["![" * 20000, "<img " * 8000, "![x](" * 20000], ids=["image-openers", "img-openers", "link-openers"])
def test_hostile_readmes_give_candidates_in_linear_time(hostile):
    started = time.monotonic()
    candidates(hostile, "a", "b", "main", "README.md")
    assert time.monotonic() - started < 1
