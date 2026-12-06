"""Turn a stored repository into the chunks that are embedded: one `meta` chunk and the README split by heading (spec 6.4)."""
import re

from .config import CHUNK_MAX, CHUNK_MIN, EXCERPT_CHARS, MAX_README_CHUNKS

FENCE = re.compile(r"^\s*(```|~~~)")
# no pattern below may scan to the end of the text from every start: a hostile README full of "[" or "<!--" must stay linear
IMG = re.compile(r"!\[[^\[\]]*\]\([^)]*\)")
EMPTY_LINK = re.compile(r"\[\s*\]\([^)]*\)")  # what a linked badge leaves once its image is gone
LINK = re.compile(r"\[([^\[\]]+)\]\([^)]*\)")
TAG = re.compile(r"</?[A-Za-z][^<>]*>")  # ponytail: a tag split over two lines survives; READMEs rarely do that
REF_DEF = re.compile(r"^\s*\[[^\]]+\]:\s+\S+.*$")
HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")  # levels 1 to 3; setext (underlined) headings are not recognised


def _strip_comments(md: str) -> str:
    """Remove <!-- ... --> (a str.find loop: the regex form is quadratic on many unterminated openers). An unterminated one stays as text."""
    out, i = [], 0
    while True:
        a = md.find("<!--", i)
        b = md.find("-->", a + 4) if a >= 0 else -1
        if b < 0:
            out.append(md[i:])
            return "".join(out)
        out.append(md[i:a])
        i = b + 3


def clean_readme(md: str) -> str:
    """Drop images, badges, comments, raw HTML tags and link definitions; keep link text. Fenced code is left alone."""
    md = _strip_comments((md or "").replace("\r\n", "\n"))
    out, fenced = [], False
    for line in md.split("\n"):
        if FENCE.match(line):
            fenced = not fenced
            out.append(line)
        elif fenced:
            out.append(line)
        elif not REF_DEF.match(line):
            line = LINK.sub(r"\1", EMPTY_LINK.sub("", IMG.sub("", line)))
            out.append(TAG.sub("", line).rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def sections(text: str) -> list[tuple[str, str]]:
    """(heading path, body) in document order; text before the first heading has the path ''. A # line inside a code fence is text."""
    out, path, buf, head, fenced = [], [], [], "", False

    def flush():
        body = "\n".join(buf).strip()
        if body:
            out.append((head, body))
        buf.clear()

    for line in text.split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        m = None if fenced else HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            while path and path[-1][0] >= level:
                path.pop()
            path.append((level, m.group(2).strip()))
            head = " > ".join(t for _, t in path)[:200]  # a heading as long as a chunk would leave no room for text (and made _split loop forever)
        else:
            buf.append(line)
    flush()
    return out


def _render(head: str, body: str) -> str:
    return f"{head}\n{body}" if head else body


def _split(body: str, limit: int) -> list[str]:
    """Pieces of at most `limit` characters, cut at blank lines; one paragraph longer than the limit is cut at a space."""
    limit = max(limit, CHUNK_MIN)  # never zero or negative: the cut below would then never shorten the paragraph
    pieces, cur = [], ""
    for para in re.split(r"\n\s*\n", body):
        while len(para) > limit:
            cut = para.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if cur:
                pieces.append(cur)
                cur = ""
            pieces.append(para[:cut])
            para = para[cut:].lstrip()
        if cur and len(cur) + 2 + len(para) > limit:
            pieces.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur:
        pieces.append(cur)
    return [p for p in pieces if p.strip()]


def _record(repo: dict, kind: str, n: int, section, key: list, text: str) -> dict:
    return {"id": f"{repo['repo_id']}:{kind}:{n}", "repo_id": repo["repo_id"], "kind": kind, "n": n, "full_name": repo["full_name"],
            "url": repo["url"], "section": section or None, "key": key, "text": text}


def readme_chunks(repo: dict, md: str) -> list[dict]:
    """README chunks numbered from 1. A section shorter than CHUNK_MIN joins the next one and is cited by its first section."""
    out, carry = [], None  # carry: (heading, text) of short sections waiting to join the next piece
    for head, body in sections(clean_readme(md)):
        for piece in _split(body, CHUNK_MAX - len(head) - 1):
            text = _render(head, piece)
            cite = head
            if carry:
                cite, text = carry[0], f"{carry[1]}\n\n{text}"
                carry = None
            if len(text) < CHUNK_MIN:
                carry = (cite, text)
            else:
                out.append((cite, text))
    if carry:
        out.append(carry)
    return [_record(repo, "readme", n, head, [], text) for n, (head, text) in enumerate(out[:MAX_README_CHUNKS], 1)]


def meta_chunk(repo: dict) -> dict:
    desc, topics, lang = repo.get("description"), repo.get("topics") or [], repo.get("language")
    lines = [f"{repo['full_name']} — {desc}" if desc else repo["full_name"]]
    if topics:
        lines.append("Topics: " + ", ".join(topics))
    if lang:
        lines.append("Language: " + lang)
    key = list(dict.fromkeys(k for k in [repo["full_name"], repo["name"], repo["owner"], *topics, lang] if k))
    return _record(repo, "meta", 0, None, key, "\n".join(lines))


def build_chunks(repo: dict) -> list[dict]:
    return [meta_chunk(repo), *readme_chunks(repo, repo.get("readme") or "")]


def excerpt(md: str, n: int = EXCERPT_CHARS) -> str:
    """The start of the cleaned README, for the grid search."""
    return clean_readme(md)[:n].rstrip()
