"""A fake Wayback Machine for the backfill tests: the CDX index and archived trending pages behind one httpx.MockTransport."""
import re

import httpx


class FakeWayback:
    def __init__(self):
        self.captures = {}  # 14-digit stamp -> page html
        self.fail = {}      # stamp -> status to answer instead of the page
        self.requests = []  # every URL asked for

    def transport(self):
        return httpx.MockTransport(self.handle)

    def handle(self, request):
        self.requests.append(str(request.url))
        if request.url.path == "/cdx/search/cdx":
            lo, hi = request.url.params["from"], request.url.params["to"]
            rows = [[s] for s in sorted(self.captures) if lo <= s[:8] <= hi]
            return httpx.Response(200, json=[["timestamp"], *rows]) if rows else httpx.Response(200, text="")
        m = re.fullmatch(r"/web/(\d{14})id_/https://github\.com/trending", request.url.path)
        if not m or m.group(1) not in self.captures:
            return httpx.Response(404)
        if m.group(1) in self.fail:
            return httpx.Response(self.fail[m.group(1)], text="failure")
        return httpx.Response(200, text=self.captures[m.group(1)])
