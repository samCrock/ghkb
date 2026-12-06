import base64
import subprocess

import httpx
import pytest

from ghkb.github import (API, GitHubError, RateLimited, RepoGone, api_client, find_token, get_readme, get_repo, valid_name, web_client)

REPO = {"id": 42, "full_name": "Acme/Widget", "name": "Widget", "owner": {"login": "Acme"}, "html_url": "https://github.com/Acme/Widget",
        "description": "A widget", "language": "Rust", "topics": ["cli"], "stargazers_count": 123, "forks_count": 4,
        "pushed_at": "2026-10-12T10:00:00Z", "default_branch": "main"}


def client(handler, token="tok"):
    return api_client(token, transport=httpx.MockTransport(handler))


def test_the_token_comes_from_the_environment_first_then_gh_then_nothing():
    never = lambda *a, **k: (_ for _ in ()).throw(AssertionError("gh must not run"))  # noqa: E731
    assert find_token({"GITHUB_TOKEN": " abc "}, run=never) == "abc"
    ok = lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, stdout="gho_xyz\n")  # noqa: E731
    assert find_token({}, run=ok) == "gho_xyz"
    failed = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, stdout="")  # noqa: E731
    assert find_token({}, run=failed) is None
    assert find_token({"GITHUB_TOKEN": "  "}, run=failed) is None

    def missing(cmd, **k):
        raise FileNotFoundError("gh")

    assert find_token({}, run=missing) is None


def test_the_token_goes_to_the_api_client_only():
    seen = []
    api = client(lambda r: seen.append(r.headers.get("authorization")) or httpx.Response(200, json=REPO), token="secret")
    get_repo(api, "acme/widget")
    assert seen == ["Bearer secret"]
    seen2 = []
    web = web_client(transport=httpx.MockTransport(lambda r: seen2.append((r.headers.get("authorization"), r.headers["user-agent"])) or httpx.Response(200)))
    web.get("https://github.com/trending")
    assert seen2 == [(None, "ghkb/1.0")]
    assert "authorization" not in {k.lower() for k in api_client(None).headers}


def test_a_repository_is_read_into_the_shape_the_store_takes():
    r = get_repo(client(lambda req: httpx.Response(200, json=REPO)), "acme/widget")
    assert r == {"repo_id": 42, "full_name": "Acme/Widget", "owner": "Acme", "name": "Widget", "url": "https://github.com/Acme/Widget",
                 "description": "A widget", "language": "Rust", "topics": ["cli"], "stars": 123, "forks": 4,
                 "pushed_at": "2026-10-12T10:00:00Z", "default_branch": "main"}


def test_missing_optional_fields_become_none_and_empty_lists():
    d = {**REPO, "description": None, "language": None, "topics": None, "default_branch": None}
    r = get_repo(client(lambda req: httpx.Response(200, json=d)), "acme/widget")
    assert (r["description"], r["language"], r["topics"], r["default_branch"]) == (None, None, [], "main")


@pytest.mark.parametrize("name", ["../..", "a/..", "../b", "a/b/c", "a", "", "a b/c", "a/b?x=1", "a/b#f", "a\\b/c", "a/b\n"])
def test_a_hostile_name_is_refused_before_any_request(name):
    assert valid_name(name) is False
    with pytest.raises(ValueError):
        get_repo(client(lambda req: pytest.fail("no request may be sent")), name)
    with pytest.raises(ValueError):
        get_readme(client(lambda req: pytest.fail("no request may be sent")), name)


def test_ordinary_names_are_accepted():
    assert all(valid_name(n) for n in ["acme/widget", "A-b.c/d_e.f", "1/2", "a/.github"])


def test_a_missing_repository_is_gone_not_failed():
    with pytest.raises(RepoGone) as e:
        get_repo(client(lambda req: httpx.Response(404, json={"message": "Not Found"})), "acme/widget")
    assert e.value.status == 404
    with pytest.raises(RepoGone):
        get_repo(client(lambda req: httpx.Response(451)), "acme/widget")


def test_other_errors_carry_the_status_and_never_the_token():
    with pytest.raises(GitHubError) as e:
        get_repo(client(lambda req: httpx.Response(500, text="boom"), token="supersecret"), "acme/widget")
    assert e.value.status == 500 and "supersecret" not in str(e.value) and not isinstance(e.value, (RepoGone, RateLimited))


def test_an_exhausted_limit_says_when_it_resets():
    h = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1791900000"}
    with pytest.raises(RateLimited) as e:
        get_repo(client(lambda req: httpx.Response(403, headers=h, json={"message": "rate limit"})), "acme/widget")
    assert e.value.reset == "2026-10-13T14:00:00+00:00" and "2026-10-13" in str(e.value)
    with pytest.raises(RateLimited) as e:
        get_repo(client(lambda req: httpx.Response(429, headers={"retry-after": "60"})), "acme/widget")
    assert e.value.reset is None
    with pytest.raises(GitHubError) as e:  # a plain 403 (not a limit) is an ordinary error
        get_repo(client(lambda req: httpx.Response(403, json={"message": "forbidden"})), "acme/widget")
    assert not isinstance(e.value, RateLimited)


def readme_body(text, sha="abc", path="README.md", encoding="base64"):
    return {"sha": sha, "path": path, "encoding": encoding, "content": base64.b64encode(text.encode("utf-8")).decode("ascii")}


def test_a_readme_is_decoded_with_its_sha_and_path():
    r = get_readme(client(lambda req: httpx.Response(200, json=readme_body("# Hi\nüñí", sha="s1", path="docs/README.md"))), "acme/widget")
    assert r == {"sha": "s1", "path": "docs/README.md", "text": "# Hi\nüñí"}


def test_no_readme_is_none_and_a_huge_one_is_capped(monkeypatch):
    assert get_readme(client(lambda req: httpx.Response(404)), "acme/widget") is None
    monkeypatch.setattr("ghkb.github.README_STORE_MAX", 10)
    assert get_readme(client(lambda req: httpx.Response(200, json=readme_body("x" * 100))), "acme/widget")["text"] == "x" * 10


def test_a_readme_too_big_for_the_contents_api_has_an_empty_text_but_keeps_its_sha():
    body = {"sha": "big", "path": "README.md", "encoding": "none", "content": ""}
    assert get_readme(client(lambda req: httpx.Response(200, json=body)), "acme/widget") == {"sha": "big", "path": "README.md", "text": ""}


def test_requests_go_to_the_api_host_with_the_documented_headers():
    seen = []
    get_repo(client(lambda req: seen.append(req) or httpx.Response(200, json=REPO)), "acme/widget")
    assert str(seen[0].url) == f"{API}/repos/acme/widget" and seen[0].headers["accept"] == "application/vnd.github+json"


def test_the_search_asks_for_new_repositories_by_stars_and_pages_until_a_short_page():
    from datetime import date

    from ghkb.github import search_new_repos

    seen, names = [], [f"o/r{i}" for i in range(103)] + ["../bad"]

    def handler(req):
        seen.append(dict(req.url.params))
        per, page = int(req.url.params["per_page"]), int(req.url.params["page"])
        return httpx.Response(200, json={"items": [{"full_name": n} for n in names[(page - 1) * per:page * per]]})

    found = search_new_repos(client(handler), date(2026, 10, 4), 200, max_pages=5)
    assert [f["full_name"] for f in found] == names[:103]  # the hostile name is dropped before it can reach a URL
    assert found[0] == {"full_name": "o/r0", "stars": 0, "forks": 0, "size": 0}
    assert [s["page"] for s in seen] == ["1", "2"] and seen[0]["q"] == "created:>=2026-10-04 stars:>=200"
    assert seen[0]["sort"] == "stars" and seen[0]["order"] == "desc" and seen[0]["per_page"] == "100"
    assert len(search_new_repos(client(handler), date(2026, 10, 4), 200, max_pages=1)) == 100


def test_star_gains_are_the_best_of_the_last_two_days_and_the_sum_of_the_last_seven():
    from datetime import date, timedelta

    from helpers_gh import history_weeks

    from ghkb.github import star_gains

    today = date(2026, 10, 18)  # a Sunday: the newest week has one day
    counts = {today: 686, today - timedelta(1): 507, today - timedelta(6): 10, today - timedelta(7): 999}
    seen = []
    api = client(lambda req: seen.append(req.url.path) or httpx.Response(200, json=history_weeks(counts)))
    assert star_gains(api, "Gathin23/tv-vibehack", today) == (686, 686 + 507 + 10)
    assert seen == ["/repos/Gathin23/tv-vibehack/stargazers/history"]
    assert star_gains(client(lambda req: httpx.Response(200, json=[])), "a/b", today) == (0, 0)
    with pytest.raises(RepoGone):
        star_gains(client(lambda req: httpx.Response(404)), "a/b", today)
    with pytest.raises(ValueError):
        star_gains(client(lambda req: httpx.Response(200, json=[])), "../x", today)
