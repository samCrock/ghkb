import json
import time

import pytest

from ghkb.readme_render import MAX_IMAGES, MAX_NODES, render, render_cached


def r(md, path="README.md"):
    return render(md, "acme", "widget", "main", path)


def walk(nodes):
    for n in nodes:
        if isinstance(n, str):
            continue
        yield n
        yield from walk(n.get("c", []))


def of(md, tag, path="README.md"):
    return [n for n in walk(r(md, path).blocks) if n["t"] == tag]


def text(node):
    return node if isinstance(node, str) else "".join(text(c) for c in node.get("c", []))


def depth(nodes, d=1):
    return max([d] + [depth(n.get("c", []), d + 1) for n in nodes if not isinstance(n, str)])


def test_markdown_basics():
    out = r("# Title\n\nA **bold** and *soft* and `code` line.\n\n> quoted\n\n- a\n- b\n\n3. c\n4. d\n\n---\n\n```py\nprint(1)\n```\n").blocks
    assert [n["t"] for n in out if not isinstance(n, str)] == ["h1", "p", "blockquote", "ul", "ol", "hr", "pre"]
    assert text(of("# Title", "h1")[0]) == "Title"
    assert [n["t"] for n in of("A **bold** and *soft* and `code`", "strong")] == ["strong"]
    assert of("3. c\n4. d", "ol")[0]["a"] == {"start": 3}  # an int from markdown-it: a regression the sweep found (139 READMEs crashed)
    assert text(of("```py\nprint(1)\n```", "pre")[0]) == "print(1)\n"
    assert of("- a\n- b", "ul")[0]["c"][0]["c"] == ["a"]  # a tight list has no paragraph inside its items


def test_tables_with_alignment_and_strikethrough():
    t = of("| a | b |\n|:--|--:|\n| 1 | 2 |\n\n~~gone~~", "table")[0]
    assert [n["t"] for n in t["c"]] == ["thead", "tbody"]
    cells = [n for n in walk([t]) if n["t"] in ("th", "td")]
    assert [c.get("a", {}).get("align") for c in cells] == ["left", "right", "left", "right"]
    assert text(of("~~gone~~", "del")[0]) == "gone"


def test_the_html_subset_becomes_nodes():
    p = of('<p align="center"><b>x</b> <i>y</i> <a href="https://e.com/a">z</a></p>', "p")[0]
    assert p["a"] == {"align": "center"}
    assert [n["t"] for n in p["c"] if not isinstance(n, str)] == ["strong", "em", "a"]
    assert [n["t"] for n in of("<center>c</center>", "div")] == ["div"] and of("<center>c</center>", "div")[0]["a"] == {"align": "center"}
    assert of('<table><tr><td colspan="2" rowspan="x" style="color:red">c</td></tr></table>', "td")[0]["a"] == {"colspan": 2}


def test_details_split_across_markdown_nests_properly():
    d = of("<details>\n<summary>More</summary>\n\n- item\n\n**bold**\n\n</details>\n\nafter", "details")
    assert len(d) == 1
    kinds = [n["t"] for n in d[0]["c"] if not isinstance(n, str)]
    assert kinds == ["summary", "ul", "p"]
    assert "after" not in text(d[0])
    assert of("<details open><summary>s</summary></details>", "details")[0]["a"] == {"open": True}


def test_stray_and_unbalanced_tags_do_not_break_the_tree():
    out = r("</div></p>text<div><b>open").blocks
    assert "text" in json.dumps(out) and of("</div></p>text<div><b>open", "strong")
    assert r("<p>one<p>two</p></p></p>after").blocks  # no exception, something sensible


@pytest.mark.parametrize("md", [
    "<script>alert(1)</script>after", "<style>x{color:red}</style>after", "<svg><text>alert</text></svg>after", "<iframe src=x>alert</iframe>after",
    "<form><input value=alert></form>after", "<textarea>alert</textarea>after", "<math>alert</math>after", "<noscript>alert</noscript>after",
    "<script>\n\nalert(1)\n\n</script>after",  # CommonMark does not end this HTML block at a blank line, but the parser must not either
    "<svg>\n\nalert\n\n</svg>after",             # this one it does end: the text between arrives as Markdown and must still be dropped
])
def test_active_content_and_its_text_are_dropped_and_the_rest_stays(md):
    out = json.dumps(r(md).blocks)
    assert "alert" not in out and "color:red" not in out and "after" in out


def test_event_handlers_styles_classes_and_ids_are_dropped_and_unknown_tags_keep_their_text():
    a = of('<a href="https://e.com" onclick="x()" style="x" class="c" id="i">t</a>', "a")[0]
    assert a["a"] == {"href": "https://e.com"}
    assert of('<img src="https://raw.githubusercontent.com/a/b/main/x.png" onerror="x()" width="9">', "img")[0]["a"].keys() <= {"alt", "title", "n"}
    assert "plain" in json.dumps(r("<blink>plain</blink> <marquee>text</marquee>").blocks)


@pytest.mark.parametrize("href", [
    "javascript:alert(1)", "JaVaScript:alert(1)", " javascript:alert(1)", "java\tscript:alert(1)", "jav&#x09;ascript:alert(1)", "jav&#x0A;ascript:1",
    "data:text/html,<script>1</script>", "vbscript:x", "file:///etc/passwd", "ftp://e.com/x", "https:github.com/x", "http:/x", "//", "",
])
def test_unsafe_or_odd_links_do_not_become_links(href):
    assert not of(f'<a href="{href}">t</a>', "a")
    assert "t" in json.dumps(r(f'<a href="{href}">t</a>').blocks)  # the text stays, only the link goes


@pytest.mark.parametrize("href,want", [
    ("https://e.com/x?y=1#z", "https://e.com/x?y=1#z"), ("http://e.com", "http://e.com"), ("mailto:a@b.c", "mailto:a@b.c"), ("#install", "#install"),
    ("//cdn.e.com/x", "https://cdn.e.com/x"), ("docs/a.md", "https://github.com/acme/widget/blob/main/docs/a.md"),
    ("/LICENSE", "https://github.com/acme/widget/blob/main/LICENSE"), ("./b.md", "https://github.com/acme/widget/blob/main/b.md"),
])
def test_links_that_are_kept(href, want):
    assert of(f'<a href="{href}">t</a>', "a")[0]["a"]["href"] == want


def test_a_relative_link_resolves_from_the_readme_directory_and_cannot_climb_out():
    assert of("[x](c.md)", "a", path="docs/README.md")[0]["a"]["href"] == "https://github.com/acme/widget/blob/main/docs/c.md"
    assert not of("[x](../../../etc/passwd)", "a") and text(of("[x](../../../etc/passwd)", "span")[0]) == "x"


def test_markdown_links_follow_the_same_policy():
    assert not of("[x](javascript:alert(1))", "a")  # markdown-it refuses the link itself: the text stays
    assert of("[x](https://e.com)", "a")[0]["a"] == {"href": "https://e.com"}


def test_images_get_numbers_when_a_github_host_may_serve_them():
    md = ("![a](https://raw.githubusercontent.com/o/r/main/a.png) ![b](docs/b.png \"T\") ![c](https://img.shields.io/badge/x-y-green) "
          "![d](https://raw.githubusercontent.com/o/r/main/d.svg) ![e](https://raw.githubusercontent.com/o/r/main/a.png) ![f](data:image/png;base64,AAAA) "
          '<img src="https://avatars.githubusercontent.com/u/1" alt="g">')
    out = r(md)
    imgs = of(md, "img")
    assert [i["a"].get("n") for i in imgs] == [0, 1, None, None, 0, None, 2]  # the same URL keeps its number; badges, SVG and data: are alt text
    assert [i["a"]["alt"] for i in imgs][:2] == ["a", "b"] and imgs[1]["a"]["title"] == "T"
    assert out.image_urls == ["https://raw.githubusercontent.com/o/r/main/a.png", "https://raw.githubusercontent.com/acme/widget/main/docs/b.png", "https://avatars.githubusercontent.com/u/1"]


def test_at_most_sixty_images_are_numbered():
    md = "\n\n".join(f"![i](https://raw.githubusercontent.com/o/r/main/{i}.png)" for i in range(MAX_IMAGES + 20))
    out = r(md)
    assert len(out.image_urls) == MAX_IMAGES
    assert [i["a"].get("n") for i in of(md, "img")][-1] is None


def test_caps_on_depth_nodes_and_text():
    assert depth(r("<div>" * 200 + "deep" + "</div>" * 200).blocks) <= 42
    big = r("<b>x</b> " * (MAX_NODES + 5000))
    assert big.truncated and sum(1 for _ in walk(big.blocks)) <= MAX_NODES
    huge = r("x" * 150_000)
    assert huge.truncated and len(text({"c": huge.blocks})) <= 100_000
    assert not r("small").truncated


def test_whitespace_between_table_parts_is_not_kept():
    t = of("<table>\n <tr>\n  <td>a</td>\n </tr>\n</table>", "table")[0]
    assert all(not isinstance(c, str) for c in t["c"] + t["c"][0]["c"])


HOSTILE = {  # named: a 200 KB string as a pytest id overflows Windows' 32,767-character environment variable
    "unclosed comments": "<!--" * 50_000, "open divs": "<div>" * 40_000, "unterminated tags": '<a href="' * 20_000, "ampersands": "&" * 200_000,
    "brackets": "[" * 100_000, "image openers": "![](" * 40_000, "deep list": "".join("  " * i + "- x\n" for i in range(300)), "blockquotes": ">" * 5_000 + " x",
    "script never closed": "<script>" + "x" * 150_000, "svg never closed": "<svg>\n\n" + "text\n\n" * 20_000, "huge table": "|a|b|\n|-|-|\n" + "|1|2|\n" * 20_000,
    "less-than signs": "<" * 200_000, "declarations": "<!" * 50_000, "cdata": "<![CDATA[" * 20_000,
}


@pytest.mark.parametrize("name", list(HOSTILE))
def test_a_hostile_readme_renders_in_bounded_time(name):
    md = HOSTILE[name]
    start = time.time()
    out = r(md)
    assert time.time() - start < 6, name
    json.dumps(out.blocks)  # the tree is plain data


def test_output_is_json_and_deterministic():
    md = "# T\n\n<p align=center><img src='a.png'></p>\n\n| a |\n|---|\n| 1 |\n\n[x](y.md)"
    assert json.dumps(r(md).blocks) == json.dumps(r(md).blocks)


def test_the_cache_keys_on_the_repository_and_the_readme_and_keeps_64():
    row = {"repo_id": 1, "readme_sha": "s1", "readme": "# One", "owner": "o", "name": "n", "default_branch": "main", "readme_path": "README.md"}
    first = render_cached(row)
    assert render_cached(dict(row)) is first
    assert render_cached({**row, "readme_sha": "s2", "readme": "# Two"}) is not first
    for i in range(100, 170):
        render_cached({**row, "repo_id": i})
    assert render_cached(row) is not first  # evicted: 64 entries only
