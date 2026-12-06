"""A README as a sanitized tree (spec 2026-10-15, section 4): Markdown and the HTML subset READMEs use become nodes of a fixed set of
tags, never HTML text. One stack machine takes events from both: markdown-it tokens and html.parser events, so Markdown can sit
inside HTML and the other way round (a <details> and its </details> usually arrive in different tokens)."""
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser

from markdown_it import MarkdownIt

from .images import SVG, resolve
from .readme_images import host_allowed

MAX_DEPTH, MAX_NODES, MAX_TEXT, MAX_IMAGES = 40, 20_000, 100_000, 60
TAGS = {"p", "div", "span", "h1", "h2", "h3", "h4", "h5", "h6", "a", "ul", "ol", "li", "blockquote", "pre", "code", "table", "thead", "tbody", "tr", "th", "td",
        "details", "summary", "em", "strong", "del", "kbd", "sup", "sub"}
ALIAS = {"b": "strong", "i": "em", "s": "del", "strike": "del", "u": "span", "center": "div", "section": "div", "article": "div", "main": "div",
         "header": "div", "footer": "div", "nav": "div", "aside": "div", "figure": "div", "figcaption": "p", "font": "span", "tt": "code", "small": "span", "big": "span"}
DROP = {"script", "style", "svg", "math", "iframe", "object", "form", "textarea", "template", "noscript", "title", "head", "select", "button"}  # their whole content goes
ALIGN_TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th"}
SCHEME = re.compile(r"^([a-z][a-z0-9+.-]*):")
WEB = re.compile(r"^https?://", re.I)
MD = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])


@dataclass
class Rendered:
    blocks: list
    truncated: bool
    image_urls: list = field(default_factory=list)


class Builder:
    def __init__(self, owner, repo, branch, readme_path):
        self.ctx = (owner, repo, branch, readme_path)
        self.root = {"t": "root", "c": []}
        self.stack = [("root", self.root)]  # (source tag, node); node is None past the depth cap: the entry only keeps end tags matched
        self.drop = []
        self.nodes = 0
        self.truncated = False
        self.image_urls, self.numbers = [], {}

    def parent(self):
        for _, node in reversed(self.stack):
            if node is not None:
                return node
        return self.root

    def add(self, node):
        if self.nodes >= MAX_NODES:
            self.truncated = True
            return None
        self.nodes += 1
        self.parent()["c"].append(node)
        return node

    def text(self, s):
        if self.drop or not s:
            return
        parent = self.parent()
        if parent["t"] in ("table", "thead", "tbody", "tr", "ul", "ol") and not s.strip():
            return
        kids = parent["c"]
        if kids and isinstance(kids[-1], str):
            if len(kids[-1]) + len(s) > MAX_TEXT:
                self.truncated = True
                return
            kids[-1] += s
        elif self.nodes < MAX_NODES:
            self.nodes += 1
            kids.append(s[:MAX_TEXT])
            self.truncated |= len(s) > MAX_TEXT
        else:
            self.truncated = True

    def start(self, tag, attrs):
        if tag in DROP:
            self.drop.append(tag)
            return
        if self.drop:
            return
        if tag in ("br", "hr"):
            self.add({"t": tag})
            return
        if tag == "img":
            self.image(attrs.get("src"), attrs.get("alt"), attrs.get("title"))
            return
        t = ALIAS.get(tag, tag)
        if t not in TAGS:
            return  # unknown tag: dropped, its text stays
        if tag == "center":
            attrs = {**attrs, "align": "center"}
        node = None if len(self.stack) > MAX_DEPTH else self.add({"t": t, "c": []})
        if node is not None:
            self.attrs(node, attrs)
        self.stack.append((tag, node))

    def attrs(self, node, attrs):
        t, out = node["t"], {}
        if t == "a":
            href = clean_href(attrs.get("href"), self.ctx)
            if href is None:
                node["t"] = "span"
            else:
                out["href"] = href
        start = str(attrs.get("start") or "")  # markdown-it gives an int, an HTML attribute a string
        if t == "ol" and start.isdigit() and len(start) < 7:
            out["start"] = int(start)
        if t in ("td", "th"):
            for k in ("colspan", "rowspan"):
                v = str(attrs.get(k) or "")
                if v.isdigit() and 0 < int(v) <= 100:
                    out[k] = int(v)
        if t in ALIGN_TAGS:
            a = str(attrs.get("align") or "").lower().strip()
            if a in ("left", "center", "right"):
                out["align"] = a
        if t == "details" and "open" in attrs:
            out["open"] = True
        if out:
            node["a"] = out

    def end(self, tag):
        if tag in DROP:
            if tag in self.drop:
                while self.drop and self.drop.pop() != tag:
                    pass
            return
        if self.drop:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return  # a stray end tag matches nothing and is ignored

    def image(self, src, alt, title):
        if self.drop:
            return
        node = self.add({"t": "img", "a": {"alt": (alt or "")[:300]}})
        if node is None:
            return
        if title:
            node["a"]["title"] = title[:300]
        url = resolve(src, *self.ctx)
        if url and not SVG.search(url) and host_allowed(url):
            if url not in self.numbers and len(self.image_urls) < MAX_IMAGES:
                self.numbers[url] = len(self.image_urls)
                self.image_urls.append(url)
            if url in self.numbers:
                node["a"]["n"] = self.numbers[url]


def clean_href(raw, ctx):
    """The link to keep, or None: only http, https, mailto and #fragments; a relative link goes to GitHub's page for that file."""
    s = re.sub(r"[\x00-\x1f\x7f-\x9f]+", "", (raw or "").strip())[:2000]
    probe = re.sub(r"[\x00-\x20\x7f-\x9f]+", "", s)[:40].lower()  # browsers drop whitespace and control characters inside a scheme
    if not s:
        return None
    if s.startswith("#"):
        return s
    m = SCHEME.match(probe)
    if m:
        scheme = m.group(1)
        if scheme in ("http", "https"):
            return s if WEB.match(s) else None
        return s if scheme == "mailto" and s.lower().startswith("mailto:") else None
    if s.startswith("//"):
        return "https:" + s if len(s) > 2 else None
    owner, repo, branch, readme_path = ctx
    raw_url = resolve(s, owner, repo, branch, readme_path)
    prefix = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/"
    if raw_url and raw_url.startswith(prefix):
        return f"https://github.com/{owner}/{repo}/blob/{branch}/" + raw_url[len(prefix):]
    return None


class Html(HTMLParser):
    def __init__(self, b):
        super().__init__(convert_charrefs=False)  # with True the last text of a token waits for the next feed and lands after the Markdown that follows it
        self.b = b

    def handle_starttag(self, tag, attrs):
        self.b.start(tag, {k: (v if v is not None else "") for k, v in attrs})

    def handle_endtag(self, tag):
        self.b.end(tag)

    def handle_data(self, data):
        self.b.text(data)

    def handle_entityref(self, name):
        self.b.text(unescape(f"&{name};"))

    def handle_charref(self, name):
        self.b.text(unescape(f"&#{name};"))


def walk(tokens, b, html):
    for t in tokens:
        ty = t.type
        if ty == "inline":
            walk(t.children or [], b, html)
        elif ty in ("paragraph_open", "paragraph_close") and t.hidden:
            continue  # a tight list item has no paragraph
        elif ty.endswith("_open"):
            attrs = dict(t.attrs or {})
            if "style" in attrs and t.tag in ("th", "td"):
                attrs["align"] = attrs.pop("style").replace("text-align:", "")
            b.start(t.tag, attrs)
        elif ty.endswith("_close"):
            b.end(t.tag)
        elif ty == "text":
            b.text(t.content)
        elif ty == "softbreak":
            b.text("\n")
        elif ty == "hardbreak":
            b.start("br", {})
        elif ty == "code_inline":
            b.start("code", {})
            b.text(t.content)
            b.end("code")
        elif ty in ("fence", "code_block"):
            b.start("pre", {})
            b.start("code", {})
            b.text(t.content)
            b.end("code")
            b.end("pre")
        elif ty == "hr":
            b.start("hr", {})
        elif ty == "image":
            b.image(t.attrGet("src"), t.content, t.attrGet("title"))
        elif ty in ("html_block", "html_inline"):
            html.feed(t.content)


def render(markdown, owner, repo, branch, readme_path) -> Rendered:
    b = Builder(owner, repo, branch, readme_path)
    walk(MD.parse(markdown or ""), b, Html(b))
    return Rendered(b.root["c"], b.truncated, b.image_urls)


_CACHE, _LOCK = OrderedDict(), threading.Lock()


def render_cached(row) -> Rendered:
    """render() for a stored repository row, kept in memory (64 entries) by repository and README."""
    key = (row["repo_id"], row["readme_sha"], len(row["readme"]))
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    rendered = render(row["readme"], row["owner"], row["name"], row["default_branch"] or "main", row["readme_path"])
    with _LOCK:
        _CACHE[key] = rendered
        while len(_CACHE) > 64:
            _CACHE.popitem(last=False)
    return rendered
