import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const html = readFileSync(new URL("./viewer.html", import.meta.url), "utf8");
const between = (a, b) => html.split(a)[1]?.split(b)[0];

// the pure helpers live in one marked block of the page; they are evaluated here without a DOM
const logic = between("/* kb-logic:start */", "/* kb-logic:end */");
assert.ok(logic, "the kb-logic block is missing from viewer.html");
const ctx = vm.createContext({ URLSearchParams });
vm.runInContext(logic, ctx);
const { parseHash, sourceHash, fmt, trendedText, repoText, ago, pillText, bannerFor, answerParts, sourceWhere, citeOk, pollDelay, turnOf, stepText, splitLines, norm, validDay, addDays, isoWeek, rangeFor, pageParams, gainText, topicHits, sequencer, slug, nodeText, headingIds, findHeadingId, lastHeading, sectionHeading, readmeText } = ctx;
const NOW = Date.parse("2026-10-13T14:00:00Z");
const plain = (x) => JSON.parse(JSON.stringify(x)); // objects made inside the vm context have another prototype
const ui = () => between("/* kb-ui:start */", "/* kb-ui:end */");

test("addresses: a repository, a README section, and nothing else", () => {
	assert.deepEqual(plain(parseHash("#acme/widget")), { name: "acme/widget", s: null });
	assert.deepEqual(plain(parseHash("acme/widget&s=3")), { name: "acme/widget", s: 3 });
	assert.deepEqual(plain(parseHash("#A-b.c/d_e.f")), { name: "A-b.c/d_e.f", s: null });
	for (const bad of ["", "#", "#abc", "#a/b/c", "#a/b&s=", "#a/b&s=-1", "#a/b&t=5", "#a/b&s=1&s=2", "#a b/c", "#a/<b>", "#../x", "#a/..", "#./b", null, undefined]) assert.equal(parseHash(bad), null, String(bad));
});

test("a number too big to be a number is not an address", () => {
	assert.equal(parseHash("#a/b&s=" + "9".repeat(400)), null); // Infinity
	assert.equal(parseHash("#a/b&s=" + "9".repeat(22)), null); // 1e+25 would make "#sec-1e+25" an invalid selector and throw
	assert.equal(parseHash("#a/b&s=9007199254740993"), null); // past Number.MAX_SAFE_INTEGER
	assert.deepEqual(plain(parseHash("#a/b&s=" + "9".repeat(15))), { name: "a/b", s: 999999999999999 });
});

test("a cited source opens at its README section, or at the repository", () => {
	assert.equal(sourceHash({ full_name: "acme/widget", part: 3 }), "#acme/widget&s=3");
	assert.equal(sourceHash({ full_name: "acme/widget", part: 0 }), "#acme/widget");
	assert.equal(sourceHash({ full_name: "acme/widget", part: null }), "#acme/widget");
	assert.equal(sourceHash({ full_name: "acme/widget" }), "#acme/widget");
	assert.deepEqual(plain(parseHash(sourceHash({ full_name: "a/b", part: 2 }))), { name: "a/b", s: 2 });
});

test("numbers are written with thousands separators and a dash when unknown", () => {
	assert.equal(fmt(27263), "27,263");
	assert.equal(fmt(0), "0");
	assert.equal(fmt(null), "–");
	assert.equal(fmt(undefined), "–");
});

test("how long a repository has been trending, in plain words", () => {
	assert.equal(trendedText({ weeks_trended: 1, days_trended: 1, recent: true, last_trended: "2026-W42" }), "New");
	assert.equal(trendedText({ weeks_trended: 1, days_trended: 1, recent: false, last_trended: "2026-W41" }), "Trended 1 week · last 2026-W41");
	assert.equal(trendedText({ weeks_trended: 3, days_trended: 3, recent: true, last_trended: "2026-W42" }), "Trended 3 weeks · last 2026-W42");
	assert.equal(trendedText({ weeks_trended: 5, days_trended: 12, recent: true, last_trended: "2026-W42" }), "Trended 5 weeks (12 days) · last 2026-W42");
	assert.equal(trendedText({ weeks_trended: 1, days_trended: 3, recent: true, last_trended: "2026-W42" }), "Trended 1 week (3 days) · last 2026-W42");
	assert.equal(trendedText({ weeks_trended: 1, recent: true, last_trended: "2026-W42" }), "New"); // an older card without day counts
	assert.equal(trendedText({ weeks_trended: 0, days_trended: 0, recent: false, last_trended: null }), "Not seen trending yet");
	assert.equal(trendedText({}), "Not seen trending yet");
});

test("the text copied from a repository", () => {
	const r = { full_name: "acme/widget", url: "https://github.com/acme/widget", description: "A widget", topics: ["cli", "rust"], language: "Rust" };
	assert.equal(repoText(r, null), "acme/widget https://github.com/acme/widget\n\nA widget\n\nTopics: cli, rust\n\nLanguage: Rust");
	assert.equal(repoText({ ...r, description: null, topics: [], language: null }, null), "acme/widget https://github.com/acme/widget");
	assert.match(repoText(r, { sections: [{ text: "Install\nrun it" }, { text: "Usage\nuse it" }] }), /README:\nInstall\nrun it\n\nUsage\nuse it$/);
});

test("how long ago, in plain words", () => {
	assert.equal(ago("2026-10-13T13:59:30Z", NOW), "just now");
	assert.equal(ago("2026-10-13T14:30:00Z", NOW), "just now"); // a clock slightly ahead is not "-30 min ago"
	assert.equal(ago("2026-10-13T13:15:00Z", NOW), "45 min ago");
	assert.equal(ago("2026-10-13T12:00:00Z", NOW), "2 h ago");
	assert.equal(ago("2026-10-10T14:00:00Z", NOW), "3 d ago");
	assert.equal(ago("garbage", NOW), "never");
});

test("the header pill says what the sync is doing", () => {
	assert.equal(pillText({ state: "idle", last_ok: "2026-10-13T12:00:00Z", repos_total: 61 }, NOW), "Synced 2 h ago · 61 repositories");
	assert.equal(pillText({ state: "idle", last_ok: "2026-10-13T12:00:00Z" }, NOW), "Synced 2 h ago · ? repositories");
	assert.equal(pillText({ state: "idle", last_ok: null }, NOW), "No sync yet");
	assert.equal(pillText({ state: "running", stage: "repositories" }, NOW), "Syncing (repositories)…");
	assert.equal(pillText({ state: "running", stage: null }, NOW), "Syncing…");
	assert.equal(pillText({ state: "running", stage: "enrich", done: 120, total: 4000 }, NOW), "Syncing (enrich 120/4000)…");
	assert.equal(pillText({ state: "running", stage: "crawl", done: 0, total: 0 }, NOW), "Syncing (crawl)…");
	assert.equal(pillText({ state: "source_broken" }, NOW), "Trending page unreadable");
	assert.equal(pillText({ state: "rate_limited" }, NOW), "GitHub limit reached");
	assert.equal(pillText({ state: "failed", last_ok: "2026-10-13T12:00:00Z" }, NOW), "Last sync failed · last OK 2 h ago");
	assert.equal(pillText({ state: "failed", last_ok: null }, NOW), "Last sync failed");
	assert.equal(pillText({ state: "never" }, NOW), "No sync yet");
	assert.equal(pillText({}, NOW), "No sync yet");
});

test("only a broken page or an exhausted limit gets a banner, and each says what to do", () => {
	for (const st of ["idle", "running", "failed", "never", undefined]) assert.equal(bannerFor({ state: st }), null, String(st));
	const broken = plain(bannerFor({ state: "source_broken" }));
	assert.match(broken.title, /trending page/i);
	assert.match(broken.text, /untouched/);
	assert.match(broken.text, /trending\.py/);
	const limit = plain(bannerFor({ state: "rate_limited" }));
	assert.match(limit.title, /limit/i);
	assert.match(limit.text, /GITHUB_TOKEN/);
	assert.match(limit.text, /python sync\.py/);
});

test("an answer splits into text and citation numbers, never into markup", () => {
	assert.deepEqual(plain(answerParts("Free [1, 2]. Also [3].")), [{ text: "Free " }, { n: 1 }, { n: 2 }, { text: ". Also " }, { n: 3 }, { text: "." }]);
	assert.deepEqual(plain(answerParts("none")), [{ text: "none" }]);
	assert.deepEqual(plain(answerParts("")), []);
	const parts = plain(answerParts("<img src=x onerror=alert(1)> [1] </script>"));
	assert.equal(parts.filter((p) => p.text != null).map((p) => p.text).join(""), "<img src=x onerror=alert(1)>  </script>"); // text stays text
	assert.deepEqual(parts.filter((p) => p.n != null), [{ n: 1 }]);
});

test("where a source is, for people", () => {
	assert.equal(sourceWhere({ kind: "readme", section: "Install > Docker" }), "Install > Docker");
	assert.equal(sourceWhere({ kind: "meta", section: null }), "overview");
	assert.equal(sourceWhere({ kind: "readme", section: null }), "README");
});

test("a citation number must point at a real source: an integer from 1 to the number of sources", () => {
	assert.equal(citeOk(1, 3), true);
	assert.equal(citeOk(3, 3), true);
	for (const bad of [0, 4, -1, 1.5, NaN, Infinity, "2", null, undefined]) assert.equal(citeOk(bad, 3), false, String(bad));
	assert.equal(citeOk(1, 0), false);
});

test("the chat renders answers through answerParts and checks every citation number", () => {
	assert.match(ui(), /answerParts\(String\(/);
	assert.match(ui(), /citeOk\(x\.n, r\.sources\.length\)/);
});

test("the status poll runs only while a sync is running, and a failed request does not end it", () => {
	assert.equal(pollDelay("running"), 10000);
	for (const st of ["idle", "failed", "source_broken", "rate_limited", "never", undefined]) assert.equal(pollDelay(st), null, String(st));
	assert.match(ui(), /catch \{ schedulePoll\(\); \}/); // a failed poll arms the next one from the last known state
	assert.match(ui(), /clearTimeout\(KB\.poll\)/);
	const start = ui().split("async function startStatus()")[1];
	assert.doesNotMatch(start.split("paintStatus(")[0], /schedulePoll|poll\(/); // the first fetch failing starts nothing
});

test("repository text never becomes markup: the only innerHTML is the constant icon template", () => {
	const uses = html.match(/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function/g) ?? [];
	assert.deepEqual(uses, ["innerHTML"]);
	assert.match(html, /t\.innerHTML = `<svg viewBox="0 0 24 24" width="\$\{size\}"[^`]*\$\{ICONS\[name\]\}<\/svg>`;/);
});

test("the page asks the server for one page at a time and carries no data of its own", () => {
	assert.doesNotMatch(html, /__DATA__|id="data"/);
	assert.doesNotMatch(html, /api\("\/api\/repos"\)/); // the whole list in one request is gone
	assert.match(html, /api\(`\/api\/repos\?\$\{pageParams\(state, from\)\}`, undefined, ctl\.signal\)/);
	assert.match(html, /api\("\/api\/facets"\)/);
	assert.match(html, /api\(`\/api\/repos\/\$\{encodeURIComponent\(r\.owner\)\}\/\$\{encodeURIComponent\(r\.name\)\}`\)/);
});

test("the list ignores answers that are not for the newest request, and typing waits for a pause", () => {
	assert.match(html, /LIST\.seq\.current\(id\)/);
	assert.match(html, /LIST\.ctl\?\.abort\(\)/);
	assert.match(html, /setTimeout\(\(\) => load\(true\), 250\)/);
});

test("the grid has no client-side filtering left", () => {
	for (const gone of [/\bfits\(/, /\bcompareRepos\(/, /\bscorer\(/, /\bsyncSort\(/, /\bdiagnose\(/, /\brepos\.filter\(/, /\brepos = /]) assert.doesNotMatch(html, gone, String(gone));
});

test("the address handling uses the parser, not a bare comparison", () => {
	assert.match(html, /openLinked\(parseHash\(location\.hash\)\)/);
	assert.doesNotMatch(html, /location\.hash\.slice\(1\)/);
});

test("an earlier answer is clipped to what the server takes before it goes into the history", () => {
	assert.equal(turnOf("q", "short").a, "short");
	assert.equal(turnOf("q", "x".repeat(5000)).a.length, 1500); // 1500 = MAX_TURN, well under the 20000 the server accepts
	assert.equal(turnOf("q", "x".repeat(1500)).a.length, 1500);
	assert.doesNotMatch(turnOf("q", "x".repeat(1499) + "\u{1F600}").a, /[\ud800-\udbff]$/); // no lone half of an emoji
	assert.equal(turnOf("why?", 42).a, "42"); // coerced like before
	assert.equal(turnOf("why?", "a").q, "why?");
	assert.match(ui(), /KB\.turns\.push\(turnOf\(q, r\.answer\)\)/);
});

test("each step of an answer is named, with the model and the number of sources when known", () => {
	assert.equal(stepText({ step: "waiting" }), "Waiting for the previous question to finish");
	assert.equal(stepText({ step: "searching" }), "Searching your saved repositories");
	assert.equal(stepText({ step: "checking" }), "Checking that the model has no tools");
	assert.equal(stepText({ step: "asking", model: "haiku", count: 8 }), "Asking Haiku about the 8 best matches");
	assert.equal(stepText({ step: "asking", model: "opus", count: 1 }), "Asking Opus about the 1 best match");
	assert.equal(stepText({ step: "asking" }), "Asking the model");
	assert.equal(stepText({ step: "something new" }), "Working");
});

test("a stream is cut into whole lines; the unfinished end waits for more", () => {
	const NL = String.fromCharCode(10);
	assert.deepEqual(plain(splitLines(`{"a":1}${NL}{"b"`)), { lines: ['{"a":1}'], rest: '{"b"' });
	assert.deepEqual(plain(splitLines(`{"a":1}${NL}${NL}{"b":2}${NL}`)), { lines: ['{"a":1}', '{"b":2}'], rest: "" });
	assert.deepEqual(plain(splitLines("")), { lines: [], rest: "" });
});

test("text is compared without case or accents", () => {
	assert.equal(norm("Crème Brûlée"), "creme brulee");
	assert.equal(norm("ÀÉÎ"), "aei");
});

test("days are real dates or nothing", () => {
	assert.equal(validDay("2026-02-28"), true);
	assert.equal(validDay("2024-02-29"), true);
	for (const bad of ["2026-02-29", "2026-02-31", "2026-00-10", "2026-13-01", "0099-01-01", "2026-1-1", "", null, undefined, 20261013]) assert.equal(validDay(bad), false, String(bad));
	assert.equal(addDays("2026-10-13", -6), "2026-10-07");
	assert.equal(addDays("2026-03-01", -1), "2026-02-28");
	assert.equal(addDays("2026-12-31", 1), "2027-01-01");
	assert.equal(addDays("nope", 1), null);
});

test("the ISO week of a day, written as the server writes it", () => {
	assert.equal(isoWeek("2026-10-13"), "2026-W42");
	assert.equal(isoWeek("2026-10-12"), "2026-W42"); // Monday
	assert.equal(isoWeek("2026-10-11"), "2026-W41"); // Sunday
	assert.equal(isoWeek("2027-01-01"), "2026-W53");
	assert.equal(isoWeek("2024-12-30"), "2025-W01");
	for (const bad of ["", "2026-02-31", "2026-13-01", "26-10-13", "2026-10-13T00:00", null, undefined]) assert.equal(isoWeek(bad), null, String(bad));
});

test("the quick date filters count back from the last day the database has", () => {
	assert.deepEqual(plain(rangeFor("week", "2026-10-13")), { since: "2026-10-07", until: "" });
	assert.deepEqual(plain(rangeFor("earlier", "2026-10-13")), { since: "", until: "2026-10-06" });
	assert.deepEqual(plain(rangeFor("all", "2026-10-13")), { since: "", until: "" });
	assert.deepEqual(plain(rangeFor("week", null)), { since: "", until: "" }); // nothing to count back from
	assert.deepEqual(plain(rangeFor("custom", "2026-10-13")), { since: "", until: "" });
});

test("one page of the list asks only for what is set", () => {
	assert.equal(pageParams({ sort: "gain" }, 0), "limit=60&offset=0&sort=gain");
	const p = new URLSearchParams(pageParams({ q: "  video from HTML ", lang: "C++", since: "2026-10-07", until: "", sort: "stars" }, 120));
	assert.deepEqual(Object.fromEntries(p), { limit: "60", offset: "120", sort: "stars", q: "video from HTML", lang: "C++", since: "2026-10-07" });
	assert.equal(new URLSearchParams(pageParams({ q: "x".repeat(900), sort: "gain" })).get("q").length, 500); // the server refuses more
	assert.equal(new URLSearchParams(pageParams({ since: "2026-02-31", until: "junk", sort: "gain" })).has("since"), false); // not a date: not sent
	assert.equal(new URLSearchParams(pageParams({}, 0)).get("sort"), "gain");
});

test("the gain of the latest snapshot says which list it came from", () => {
	assert.equal(gainText({ gain: 27263, gain_period: "w" }), "+27,263 this week");
	assert.equal(gainText({ gain: 25, gain_period: "d" }), "+25 in a day");
	assert.equal(gainText({ gain: 0, gain_period: "d" }), "+0 in a day");
	assert.equal(gainText({ gain: null, gain_period: null }), "");
	assert.equal(gainText({}), "");
});

test("only the newest request may change the list", () => {
	const s = sequencer();
	const a = s.next(), b = s.next();
	assert.equal(s.current(a), false); // a slower answer to the first request arrives after the second started
	assert.equal(s.current(b), true);
	const c = s.next();
	assert.equal(s.current(b), false);
	assert.equal(s.current(c), true);
});

test("a card whose name and description do not show a hit can still show the topics that matched", () => {
	const r = { topics: ["Video", "cli", "video-tools"] };
	assert.deepEqual(plain(topicHits(r, ["video"])), ["Video", "video-tools"]);
	assert.deepEqual(plain(topicHits(r, ["cli", "zzz"])), ["cli"]);
	assert.deepEqual(plain(topicHits(r, [])), []);
	assert.deepEqual(plain(topicHits({}, ["video"])), []); // no topics field
});

test("the dialog reads the day and gain of a snapshot, not the old week fields", () => {
	assert.doesNotMatch(html, /x\.week\b|week_gain/);
	assert.match(html, /x\.day/);
	assert.match(html, /\?history=all/);
	assert.match(html, /d\.history_total/);
});

test("a repository without a README says why, and the repository arrows need a repository in the list", () => {
	assert.match(html, /not indexed/);
	assert.match(html, /at >= 0 && list\.length > 1/);
});

test("the sync dialog shows how far a backfill stage has got", () => {
	assert.match(ui(), /row\("Progress"/);
});

test("a repository is one object for as long as the page lives, so a cached card and the repository arrows agree on it", () => {
	assert.match(html, /const KNOWN = new Map\(\)/);
	assert.match(html, /KNOWN\.get\(r\.id\)/);
});

test("a heading's id follows GitHub's rule: lower case, punctuation dropped, spaces to hyphens", () => {
	assert.equal(slug("Getting Started"), "getting-started");
	assert.equal(slug("What's new? (v2.0)"), "whats-new-v20");
	assert.equal(slug("Crème brûlée"), "creme-brulee");
	assert.equal(slug("日本語 の 見出し"), "日本語-の-見出し");
	assert.equal(slug("  --  "), "--");
	assert.equal(slug(""), "");
	assert.equal(slug(null), "");
});

test("the text of a tree node, children included", () => {
	assert.equal(nodeText({ t: "h2", c: ["Install ", { t: "code", c: ["npm"] }, { t: "img", a: { alt: "x" } }] }), "Install npm");
	assert.equal(nodeText("plain"), "plain");
	assert.equal(nodeText({ t: "br" }), "");
});

test("headings get ids in document order, and a repeated heading gets a number", () => {
	const h = (t, text) => ({ t, c: [text] });
	const blocks = [h("h1", "Title"), { t: "p", c: ["x"] }, h("h2", "Install"), { t: "details", c: [h("h2", "Install"), h("h3", "Install")] }, h("h2", "!!!"), h("h2", "")];
	const ids = headingIds(blocks);
	assert.deepEqual([...ids.values()], ["title", "install", "install-1", "install-2", "section", "section-1"]);
	assert.equal(ids.get(blocks[2]), "install");
	assert.equal(ids.size, 6);
	assert.equal(headingIds([]).size, 0);
});

test("a heading is found by its text, ignoring case and punctuation, first one first", () => {
	const h = (text) => ({ t: "h2", c: [text] });
	const blocks = [h("Intro"), h("Install"), h("Install")];
	const ids = headingIds(blocks);
	assert.equal(findHeadingId(blocks, ids, "install"), "install");
	assert.equal(findHeadingId(blocks, ids, "Install!"), "install");
	assert.equal(findHeadingId(blocks, ids, "Nothing like it"), null);
	assert.equal(findHeadingId(blocks, ids, ""), null);
	assert.equal(findHeadingId(blocks, ids, null), null);
});

test("a cited chunk number names the heading it was cut under", () => {
	const sections = [{ n: 1, section: "Widget" }, { n: 2, section: "Install > Docker" }, { n: 3, section: null }];
	assert.equal(lastHeading("Install > Docker"), "Docker");
	assert.equal(lastHeading("Docker"), "Docker");
	assert.equal(lastHeading(null), "");
	assert.equal(sectionHeading(sections, 2), "Docker");
	assert.equal(sectionHeading(sections, 1), "Widget");
	for (const bad of [3, 9, 0, null, undefined]) assert.equal(sectionHeading(sections, bad), null, String(bad));
	assert.equal(sectionHeading(undefined, 1), null);
});

test("the plain text of a README keeps its paragraphs, list items and line breaks", () => {
	const blocks = [{ t: "h1", c: ["T"] }, { t: "p", c: ["a", { t: "br" }, "b ", { t: "strong", c: ["c"] }] }, { t: "ul", c: [{ t: "li", c: ["one"] }, { t: "li", c: ["two"] }] }, { t: "pre", c: [{ t: "code", c: ["x = 1\n"] }] }];
	assert.equal(readmeText(blocks), "T\n\na\nb c\n\n- one\n- two\n\nx = 1");
	assert.equal(readmeText([]), "");
});

test("the README is the left pane: the tree is built into elements from a fixed list, and the page never parses HTML", () => {
	assert.match(html, /api\(`\/api\/repos\/\$\{encodeURIComponent\(r\.owner\)\}\/\$\{encodeURIComponent\(r\.name\)\}\/readme`\)/);
	assert.match(html, /\/readme-image\/\$\{a\.n\}/);
	assert.doesNotMatch(html, /readmeView|id: `sec-|\.sec\b|readmeOnly/); // the old README tab, its sections and the search-hit tab switch are gone
	assert.doesNotMatch(html, /DOMParser|createContextualFragment/);
});

test("the page's element list is the server's tag list", () => {
	const py = readFileSync(new URL("./ghkb/readme_render.py", import.meta.url), "utf8");
	const serverTags = [...py.split("TAGS = {")[1].split("}")[0].matchAll(/"([a-z0-9]+)"/g)].map((m) => m[1]).sort();
	const pageTags = [...html.split("const README_ELEMENTS = new Set([")[1].split("])")[0].matchAll(/"([a-z0-9]+)"/g)].map((m) => m[1]).sort();
	assert.ok(serverTags.length > 20);
	assert.deepEqual(pageTags, serverTags);
});

test("links in a README are checked again in the page, open in a new tab and never change the address", () => {
	assert.match(html, /\^\(https\?:\|mailto:\|#\)/);
	assert.match(html, /rel: "noopener noreferrer"/);
	assert.match(html, /e\.preventDefault\(\);\s*scrollToHeading/);
});

test("the dialog has two tabs, and the keys 1 and 2 switch them", () => {
	assert.match(html, /const TABS = \[\["overview", "Overview"\], \["history", "History"\]\]/);
	assert.match(html, /\/\^\[12\]\$\/\.test\(e\.key\)/);
	assert.doesNotMatch(html, /\[1-3\]/);
});

test("a late README never paints into another repository's dialog", () => {
	assert.match(html, /state\.repo === r && dlg\.open\) \{ paintReadme\(\)/);
});
