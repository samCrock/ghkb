from ghkb.retrieve import fts_query, rrf


def test_fts_query_quotes_every_word_and_neutralises_operators():
    assert fts_query('what is "AND" NOT * deploy?') == '"what" OR "is" OR "AND" OR "NOT" OR "deploy"'
    assert fts_query("C++ vs C#") == '"C++" OR "vs" OR "C#"'
    assert fts_query("what's new") == '"what\'s" OR "new"'


def test_fts_query_keeps_links_and_handles_whole():
    assert fts_query("pages.cloudflare.com @steve_sys") == '"pages.cloudflare.com" OR "@steve_sys"'


def test_fts_query_of_nothing_searchable_is_empty():
    assert fts_query("") == fts_query("   ") == fts_query("?? -- **") == ""


def test_fts_query_drops_nul_characters_that_would_end_the_sql_string():
    assert fts_query("a\x00b") == '"ab"'
    assert fts_query("\x00") == fts_query("\x00 \x00") == ""


def test_fts_query_doubles_embedded_quotes():
    assert fts_query('a"b c') == '"a""b" OR "c"'


def test_rrf_rewards_agreement_and_breaks_ties_by_first_appearance():
    assert [i for i, _ in rrf([["a", "b", "c"], ["b", "a", "d"]])] == ["a", "b", "c", "d"]
    assert rrf([["x"]]) == [("x", 1 / 61)]
    assert rrf([]) == [] and rrf([[], []]) == []


def test_an_id_found_by_both_lists_beats_ids_found_by_one():
    fused = [i for i, _ in rrf([["a", "b"], ["c", "a"]])]
    assert fused[0] == "a"
