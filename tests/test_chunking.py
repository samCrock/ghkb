import time

import pytest
from helpers_kb import repo

from ghkb.chunking import build_chunks, clean_readme, excerpt, readme_chunks, sections
from ghkb.config import CHUNK_MAX, CHUNK_MIN

R = repo(7, "acme/widget")


def test_clean_removes_badges_images_comments_and_tags_but_keeps_link_text():
    md = '<!-- hidden -->\n[![Build](https://x/b.svg)](https://x/ci) ![logo](./logo.png)\n<p align="center"><img src="a.png"></p>\nSee the [docs](https://x/docs) for more.\n'
    assert clean_readme(md) == "See the docs for more."


def test_clean_keeps_code_blocks_as_they_are():
    md = 'Run:\n\n```html\n<div class="a">![x](y)</div>\n```\n'
    assert '<div class="a">![x](y)</div>' in clean_readme(md)


def test_clean_drops_reference_link_definitions():
    assert clean_readme("Text [a][1]\n\n[1]: https://x/y\n") == "Text [a][1]"


def test_sections_follow_the_heading_path():
    md = "Intro text\n\n# Title\nabout\n\n## Install\nrun it\n\n### Docker\nuse docker\n\n## Usage\nuse it\n"
    assert sections(md) == [("", "Intro text"), ("Title", "about"), ("Title > Install", "run it"),
                            ("Title > Install > Docker", "use docker"), ("Title > Usage", "use it")]


def test_a_hash_inside_a_code_fence_is_not_a_heading():
    md = "# Title\n```bash\n# install deps\nnpm i\n```\n"
    assert sections(md) == [("Title", "```bash\n# install deps\nnpm i\n```")]


def test_short_sections_join_the_next_one_and_cite_the_first():
    chunks = readme_chunks(R, "# A\nshort one\n\n# B\n" + "b" * 250)
    assert len(chunks) == 1 and chunks[0]["section"] == "A"
    assert "short one" in chunks[0]["text"] and "B\n" + "b" * 250 in chunks[0]["text"]


def test_a_last_short_section_stands_alone():
    chunks = readme_chunks(R, "# A\n" + "a" * 300 + "\n\n# B\nshort")
    assert [c["section"] for c in chunks] == ["A", "B"]


def test_a_long_section_is_split_at_paragraphs():
    paras = ["p%d " % i + "x" * 600 for i in range(5)]
    chunks = readme_chunks(R, "# Big\n" + "\n\n".join(paras))
    assert len(chunks) >= 3 and all(len(c["text"]) <= CHUNK_MAX for c in chunks) and all(c["section"] == "Big" for c in chunks)
    assert "".join(c["text"] for c in chunks).count("x") == 3000  # nothing lost, nothing repeated


def test_one_huge_paragraph_is_cut_at_a_space():
    chunks = readme_chunks(R, "# H\n" + "word " * 1000)
    assert len(chunks) >= 3 and all(len(c["text"]) <= CHUNK_MAX for c in chunks)


def test_chunks_are_numbered_from_one_and_capped_at_forty():
    md = "".join(f"# S{i}\n" + "t" * 300 + "\n\n" for i in range(60))
    chunks = readme_chunks(R, md)
    assert [c["n"] for c in chunks] == list(range(1, 41))
    assert chunks[0]["id"] == "7:readme:1" and chunks[39]["id"] == "7:readme:40"
    assert set(chunks[0]) == {"id", "repo_id", "kind", "n", "full_name", "url", "section", "key", "text"}
    assert chunks[0]["kind"] == "readme" and chunks[0]["repo_id"] == 7 and chunks[0]["key"] == []


def test_cjk_text_is_one_chunk_not_a_crash():
    chunks = readme_chunks(R, "# 概要\n" + "这是一个用于渲染视频的工具。" * 20)
    assert len(chunks) == 1 and chunks[0]["section"] == "概要"


def test_a_readme_that_cleans_to_nothing_has_only_the_meta_chunk():
    r = repo(3, "a/b", readme="[![ci](x.svg)](y)\n<!-- c -->\n")
    assert [c["kind"] for c in build_chunks(r)] == ["meta"]
    assert [c["kind"] for c in build_chunks(repo(4, "a/c", readme=None))] == ["meta"]
    assert [c["kind"] for c in build_chunks(repo(5, "a/d", readme=""))] == ["meta"]


def test_the_meta_chunk_names_the_repository_and_carries_exact_match_keys():
    r = repo(5, "neondatabase/neon", description="Serverless Postgres", language="Rust", topics=["postgres", "serverless"])
    m = build_chunks(r)[0]
    assert (m["id"], m["kind"], m["n"], m["section"]) == ("5:meta:0", "meta", 0, None)
    assert m["text"] == "neondatabase/neon — Serverless Postgres\nTopics: postgres, serverless\nLanguage: Rust"
    assert m["key"] == ["neondatabase/neon", "neon", "neondatabase", "postgres", "serverless", "Rust"]


def test_the_meta_chunk_without_description_topics_or_language():
    m = build_chunks(repo(5, "a/b"))[0]
    assert m["text"] == "a/b" and m["key"] == ["a/b", "b", "a"]


def test_meta_and_readme_chunks_come_in_that_order():
    r = repo(5, "a/b", readme="# T\n" + "z" * 300)
    assert [c["id"] for c in build_chunks(r)] == ["5:meta:0", "5:readme:1"]


def test_the_excerpt_is_cleaned_and_cut():
    assert excerpt("![x](y)\nhello") == "hello"
    assert len(excerpt("a" * 1000, 600)) == 600
    assert excerpt("") == ""


def test_a_heading_longer_than_a_chunk_does_not_hang_the_chunker():
    chunks = readme_chunks(R, "# " + "a" * 1600 + "\n\nbody text " + "word " * 60)
    assert chunks and all(len(c["text"]) <= CHUNK_MAX + CHUNK_MIN for c in chunks)
    assert all(len(c["section"] or "") <= 200 for c in chunks)


@pytest.mark.parametrize("hostile", ["[" * 40000, "![" * 20000, "<!--" * 15000], ids=["brackets", "image-openers", "comment-openers"])
def test_hostile_readmes_are_cleaned_in_linear_time(hostile):
    started = time.monotonic()
    clean_readme(hostile)
    assert time.monotonic() - started < 1
