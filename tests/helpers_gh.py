"""A fake GitHub for the sync tests: the trending page, the REST API and the image hosts behind one httpx.MockTransport."""
import base64
import re

import httpx

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 4000


def article(full_name, description, language, stars, gain, phrase="this week"):
    owner, name = full_name.split("/")
    desc = f'<p class="col-9 color-fg-muted my-1 tmp-pr-4">\n      {description}\n    </p>' if description else ""
    lang = f'<span itemprop="programmingLanguage">{language}</span>' if language else ""
    return f"""<article class="Box-row">
  <h2 class="h3 lh-condensed">
    <a href="/{full_name}" class="Link"><svg class="octicon"><path d="M2 2"/></svg>
      <span class="text-normal">
        {owner} /
</span>
      {name}</a>  </h2>
    {desc}
  <div class="f6 color-fg-muted mt-2">
      {lang}
      <a href="/{full_name}/stargazers" class="Link"><svg class="octicon"><path d="M1 1"/></svg>
        {stars:,}</a>
      <span class="d-inline-block float-sm-right">
        <svg class="octicon"><path d="M1 1"/></svg>
        {gain:,} stars {phrase}
</span>  </div>
</article>"""


def trending_page(rows, phrase="this week"):
    """rows: (full_name, description, language, stars, gain); phrase: the text after the gain ("this week" or "today")"""
    return "<html><body>" + "".join(article(*r, phrase=phrase) for r in rows) + "</body></html>"


def history_weeks(counts):
    """counts: {date: stars that day} -> the star history endpoint's weeks (Sunday-first days, newest week first)."""
    from datetime import datetime, time, timedelta, timezone

    weeks = {}
    for day, n in counts.items():
        sunday = day - timedelta(days=(day.weekday() + 1) % 7)
        weeks.setdefault(sunday, [0] * 7)[(day - sunday).days] = n
    return [{"week": int(datetime.combine(s, time(), timezone.utc).timestamp()), "total": sum(d), "days": d}
            for s, d in sorted(weeks.items(), reverse=True)]


class FakeGitHub:
    def __init__(self):
        self.page = trending_page([])
        self.repos = {}      # lower-case full_name -> {"data": api repository json, "readme": text|None, "sha": str}
        self.images = {}     # url -> bytes
        self.fail = {}       # api path -> status to answer instead of the data
        self.seen = []       # (host, authorization header) of every request
        self.api_calls = 0
        self.limit_after = None  # answer "rate limit" once this many API calls were made
        self.search = []     # full names the search endpoint answers, in order
        self.history = {}    # lower-case full_name -> star history weeks (newest first)
        self.queries = []    # the q parameter of every search request
        self.search_meta = {}  # full_name -> fields overriding its search item (size, forks_count)

    def add_repo(self, full_name, repo_id, description=None, language=None, topics=(), stars=100, readme=None, sha=None, branch="main", forks=1):
        owner, name = full_name.split("/")
        self.repos[full_name.lower()] = {
            "data": {"id": repo_id, "full_name": full_name, "name": name, "owner": {"login": owner}, "html_url": f"https://github.com/{full_name}",
                     "description": description, "language": language, "topics": list(topics), "stargazers_count": stars, "forks_count": forks,
                     "pushed_at": "2026-10-12T10:00:00Z", "default_branch": branch},
            "readme": readme, "sha": sha or f"sha-{repo_id}",
        }

    def transport(self):
        return httpx.MockTransport(self.handle)

    def handle(self, request):
        host, path = request.url.host, request.url.path
        self.seen.append((host, request.headers.get("authorization")))
        if host == "github.com" and path == "/trending":
            return httpx.Response(200, text=self.page)
        if host == "api.github.com":
            return self._api(path, request)
        if str(request.url) in self.images:
            return httpx.Response(200, content=self.images[str(request.url)], headers={"content-type": "image/png"})
        return httpx.Response(404)

    def _api(self, path, request):
        self.api_calls += 1
        if self.limit_after is not None and self.api_calls > self.limit_after:
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1791900000"}, json={"message": "rate limit"})
        if path in self.fail:
            return httpx.Response(self.fail[path], text="failure")
        if path == "/search/repositories":
            self.queries.append(request.url.params["q"])
            per, page = int(request.url.params.get("per_page", 30)), int(request.url.params.get("page", 1))
            names = self.search[(page - 1) * per:page * per]
            items = [{"full_name": n, "size": 100, **{k: self.repos[n.lower()]["data"][k] for k in ("stargazers_count", "forks_count")}}
                     for n in names]
            return httpx.Response(200, json={"total_count": len(self.search), "items": [{**i, **self.search_meta.get(i["full_name"], {})} for i in items]})
        h = re.fullmatch(r"/repos/([^/]+/[^/]+)/stargazers/history", path)
        if h:
            return httpx.Response(200, json=self.history.get(h.group(1).lower(), []))
        m = re.fullmatch(r"/repos/([^/]+/[^/]+?)(/readme)?", path)
        repo = self.repos.get(m.group(1).lower()) if m else None
        if not repo:
            return httpx.Response(404, json={"message": "Not Found"})
        if not m.group(2):
            return httpx.Response(200, json=repo["data"])
        if repo["readme"] is None:
            return httpx.Response(404, json={"message": "Not Found"})
        body = base64.b64encode(repo["readme"].encode("utf-8")).decode("ascii")
        return httpx.Response(200, json={"sha": repo["sha"], "path": "README.md", "encoding": "base64", "content": body})
