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


class Ask:
    def __call__(self, *a, **k):
        return {"text": "x", "model": "m"}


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
    app = create_app(root, store, emb, Ask(), web=httpx.Client(transport=httpx.MockTransport(web)))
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
