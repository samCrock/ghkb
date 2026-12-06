# ghkb scale-up, plan 2 of 2: the viewer pages through thousands of repositories

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task (inline; no subagents unless the user says otherwise). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `viewer.html` work with the paged, filtered API of plan 1: the grid loads 60 repositories at a time, filtering, sorting and search happen on the server, a date range and the new gain, rank and day fields are visible, and the sync pill shows backfill progress. Then remove the compatibility code plan 1 kept for the old viewer.

**Architecture:** The page keeps one list (`LIST`) of the pages loaded so far and asks `GET /api/repos?limit=60&offset=…&q&lang&since&until&sort` for the next one. Pure logic (date arithmetic, query building, texts) stays in the DOM-free `kb-logic` block that `viewer-logic.test.mjs` evaluates with `node --test`. DOM code is checked in a real browser against a synthetic demo store. The server loses its full-list branch, the `week`/`week_gain` history shim and the README excerpt once nothing reads them.

**Tech Stack:** one hand-written HTML file (vanilla JS, no build, no network fetches except the local API), `node --test` for the pure logic, FastAPI/pytest for the server cleanup, the Browser pane tools for visual checks.

**Spec:** `docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md` section 7 (viewer) and section 6 (API). Plan 1 is `docs/superpowers/plans/2026-10-14-ghkb-3-scale-backend.md`; this plan runs on its branch `scale-backfill` (or a branch from it) and assumes plan 1 is complete (421 Python tests, 22 JS tests).

## How to run things

- JS tests: `npm test` (runs `node --test viewer-logic.test.mjs`). Baseline: 22 passing.
- Python tests: `.venv-kb/Scripts/python -m pytest -q` (not the system Python: it silently skips the store, api and sync tests). Baseline: 421 passed, 3 skipped.
- Browser checks use a **demo store** (Task 2, step 1): `kb-demo/`, git-ignored, served on port 8777 through a temporary `kb-demo` entry in `.claude/launch.json`. The server that may still be running on port 8765 is the old code against the real v1 `kb/`: leave it alone and do not point the new viewer at it.
- Commits: conventional, one per task, no attribution lines.

## Decisions taken while writing this plan (the spec is silent or ambiguous on each)

1. **"Best match" sort goes.** The first spec offered it; the API of plan 1 has no relevance sort and ranking only the loaded page would be wrong. Meaning-based search stays on the Ask page and `/api/search`. The sort list is Latest gain, Most days trended, Best rank, Newest first seen, Most stars, Name A–Z.
2. **Quick date filters.** `This week` = the 7 days ending on the last snapshot day the database has; `Earlier` = snapshots before those 7 days (a repository that trended in both appears under both). `All` = no date filter. Two native date inputs (From, To) set a custom range and un-press the quick filters.
3. **Empty results offer "Clear search and filters" only.** The old per-word and lift-one-filter suggestions needed every repository on the client; they cannot exist with server-side search.
4. **Footer** shows the snapshot range ("Snapshots from … to …") instead of "Updated <time>", because the paged response carries no generation time.
5. **Gain wording** follows the snapshot list: weekly lists read "+N this week", daily ones "+N in a day".

## Global Constraints

- No `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval(` or `new Function` except the one constant icon template (an existing test enforces this): repository text is only ever set as text or built with `h()`.
- Nothing is fetched except the page's own server: no fonts, CDNs or third-party images.
- Page size `PAGE = 60`; a query is at most 500 characters (`MAX_QUESTION` on the server); typing waits 250 ms; the server's `limit` maximum is 200.
- The `kb-logic` block holds only pure functions (function declarations, no DOM, no `document`); the test evaluates it in a `vm` context that has only `URLSearchParams` besides the language built-ins.
- Touch targets stay 44 px (40 px with a fine pointer); every control has an accessible name; `aria-pressed` on the quick filters; the grid keeps its arrow-key navigation.
- The server answers on 127.0.0.1 only (unchanged); the viewer never sends repository text anywhere except the existing Ask flow.

## Review Focus

Failure modes the spec implies but a happy-path test would miss, most likely first. Each has a check in the task named in brackets.

1. **Out-of-order answers.** Typing fast, or changing a filter while a page is loading: only the newest request may change the list; an older, slower answer must not overwrite it or append to it. [Task 1 `sequencer` test, Task 2 browser check]
2. **An address for a repository that is not on a loaded page**, one that does not exist, and one opened while the list is still loading: it opens (fetched by name) or says it is not in the knowledge base and closes; the dialog never shows a half-built repository or a repository from a previous address. [Task 3 browser checks]
3. **A failed request** (server stopped, 422, a 500 on "Show more"): a readable message, no blank grid without explanation, and the button becomes "Try again" instead of vanishing or spinning forever. [Task 2 browser check]
4. **A repository with almost nothing**: tier 0 (no image, no README sections), one snapshot, `gain` null, no language, no description: no "undefined", "NaN" or empty panels anywhere on the card or in the dialog. [Task 1 text tests, Task 3 browser check]
5. **Hostile and odd text**: a description made of HTML, a very long history (hundreds of rows), an impossible or reversed date range, a query of 500+ characters: text stays text, the history is capped with a way to see all, invalid dates are not sent, reversed ranges give the empty state rather than an error. [Task 1 tests, Task 3 and 5 browser checks]

---

## File structure

| File | Change |
|---|---|
| `viewer.html` | pure helpers in `kb-logic`; paged list, controls and cards; dialog fields; pill progress; removal of dead client-side search code |
| `viewer-logic.test.mjs` | tests for the new helpers; obsolete tests (`fits`, `compareRepos`) removed; static checks updated |
| `ghkb/api.py` | default page of 60; full-list branch, history shim and excerpt removed |
| `ghkb/config.py` | `PAGE_DEFAULT = 60` |
| `tests/test_api.py` | tests moved from the legacy list and the `week` shim to the paged shape |
| `.gitignore` | `kb-demo/` |
| `docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md` | section 7 amended with decisions 1 to 5 |
| `.claude/launch.json` | temporary `kb-demo` entry, reverted in Task 5 |

Line numbers below refer to `viewer.html` at commit `c1c2c5b` (1157 lines). Re-read the lines before each edit: earlier steps of this plan shift them. Each region is identified by its first and last line of text, which is what to match.

---

### Task 1: Pure helpers for dates, queries and texts

**Files:**
- Modify: `viewer.html` (the `kb-logic` block, lines 838-950, and line 405 `const norm`)
- Modify: `viewer-logic.test.mjs`

**Interfaces:**
- Produces, all function declarations inside the `kb-logic` block (so the test can read them from the vm context):
  - `norm(s)`: lower-case, accent-free text (moved here from outside the block).
  - `validDay(s) -> boolean`: a real `YYYY-MM-DD` date.
  - `addDays(day, n) -> "YYYY-MM-DD" | null`.
  - `isoWeek(day) -> "2026-W42" | null` (the text the server stores in `last_trended`).
  - `rangeFor(type, lastDay) -> { since, until }` for `"all" | "week" | "earlier"`.
  - `pageParams(f, offset = 0) -> string`, with `f = { q, lang, since, until, sort }`.
  - `gainText(r)`, `readmeOnly(r, tokens)`, `sequencer() -> { next(), current(id) }`.
  - Changed: `trendedText(r)` (weeks and days) and `pillText(st, now)` (backfill progress).
- Consumes: nothing from earlier tasks. `fits` and `compareRepos` stay until Task 2 removes them (the page still uses them).

- [ ] **Step 1: Write the failing tests** (`viewer-logic.test.mjs`)

Change line 12 to give the context the one global the helpers need, and line 14 to read the new names:

```js
const ctx = vm.createContext({ URLSearchParams });
```

```js
const { parseHash, sourceHash, fmt, trendedText, fits, compareRepos, repoText, ago, pillText, bannerFor, answerParts, sourceWhere, citeOk, pollDelay, turnOf, stepText, splitLines, norm, validDay, addDays, isoWeek, rangeFor, pageParams, gainText, readmeOnly, sequencer } = ctx;
```

Replace the test `how long a repository has been trending, in plain words` (lines 48-54) with:

```js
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
```

Add to the `pillText` test (after the `running` lines):

```js
	assert.equal(pillText({ state: "running", stage: "enrich", done: 120, total: 4000 }, NOW), "Syncing (enrich 120/4000)…");
	assert.equal(pillText({ state: "running", stage: "crawl", done: 0, total: 0 }, NOW), "Syncing (crawl)…");
```

Append these tests at the end of the file:

```js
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

test("a search hit that none of the card's own text explains was in the README", () => {
	const r = { full_name: "acme/widget", description: "Renders video", topics: ["cli"], language: "Rust" };
	assert.equal(readmeOnly(r, []), false);
	assert.equal(readmeOnly(r, ["video"]), false);
	assert.equal(readmeOnly(r, ["rust"]), false);
	assert.equal(readmeOnly(r, ["docker"]), true);
	assert.equal(readmeOnly(r, ["docker", "video"]), false); // any word the card shows explains the hit
	assert.equal(readmeOnly({ ...r, description: null, topics: undefined, language: null }, ["wid"]), false); // the name counts, missing fields do not break it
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `npm test`
Expected: FAIL (the new names are `undefined` in the context: `norm is not a function` and similar; the `trendedText` and `pillText` cases fail on text).

- [ ] **Step 3: Implement in `viewer.html`**

Delete line 405, `const norm = (s) => s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();` (a second declaration of `norm` would be a syntax error once the function exists in the block).

Inside the `kb-logic` block, right after `fmt` (line 853), add:

```js
// lower case and without accents: how searches and filters compare text
function norm(s) {
	return s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}
// "YYYY-MM-DD" naming a day that exists (2026-02-31 does not)
function validDay(s) {
	const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s ?? "");
	if (!m) return false;
	const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
	return d.getUTCFullYear() === +m[1] && d.getUTCMonth() === +m[2] - 1 && d.getUTCDate() === +m[3];
}
function addDays(day, n) {
	if (!validDay(day)) return null;
	const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
	return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3] + n)).toISOString().slice(0, 10);
}
// "2026-10-13" -> "2026-W42": the ISO week text the server keeps in last_trended
function isoWeek(day) {
	if (!validDay(day)) return null;
	const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
	const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
	d.setUTCDate(d.getUTCDate() + 4 - (d.getUTCDay() || 7)); // the Thursday of this week decides the year
	const year = d.getUTCFullYear();
	const week = Math.ceil(((d - Date.UTC(year, 0, 1)) / 86400000 + 1) / 7);
	return `${year}-W${String(week).padStart(2, "0")}`;
}
// the date range a quick filter stands for, counted back from the last day the database has a snapshot for
function rangeFor(type, lastDay) {
	if (!validDay(lastDay)) return { since: "", until: "" };
	if (type === "week") return { since: addDays(lastDay, -6), until: "" };
	if (type === "earlier") return { since: "", until: addDays(lastDay, -7) };
	return { since: "", until: "" };
}
// the query string of one page of the list: only what is set, so the server's defaults apply and nothing invalid is sent
function pageParams(f, offset = 0) {
	const p = new URLSearchParams({ limit: "60", offset: String(offset), sort: f.sort || "gain" });
	const q = (f.q ?? "").trim().slice(0, 500);
	if (q) p.set("q", q);
	if (f.lang) p.set("lang", f.lang);
	if (validDay(f.since)) p.set("since", f.since);
	if (validDay(f.until)) p.set("until", f.until);
	return p.toString();
}
// the gain of a repository's latest snapshot: over a week for a weekly list, over a day for a daily one
function gainText(r) {
	if (r.gain == null) return "";
	return `+${fmt(r.gain)} ${r.gain_period === "w" ? "this week" : "in a day"}`;
}
// true when a search matched none of the text a card shows: the hit was in the README, which the card does not carry
function readmeOnly(r, t) {
	if (!t.length) return false;
	const shown = norm(`${r.full_name} ${r.description ?? ""} ${(r.topics ?? []).join(" ")} ${r.language ?? ""}`);
	return !t.some((w) => shown.includes(w));
}
// answers arrive in any order: a request may change the list only while it is still the newest
function sequencer() {
	let n = 0;
	return { next: () => ++n, current: (id) => id === n };
}
```

Replace `trendedText` (lines 854-860, from the comment `// "New" in the week a repository first trended…` to its closing `}`):

```js
// "New" in the week a repository first trended, then how long it has been around (days only when a daily list saw it more often than weekly)
function trendedText(r) {
	const weeks = r.weeks_trended ?? 0, days = r.days_trended ?? 0;
	if (!weeks) return "Not seen trending yet";
	if (weeks === 1 && days <= 1 && r.recent) return "New";
	return `Trended ${weeks} ${weeks === 1 ? "week" : "weeks"}${days > weeks ? ` (${days} days)` : ""} · last ${r.last_trended}`;
}
```

In `pillText` replace the `running` case (line 894) with:

```js
		case "running": {
			const progress = st.total ? ` ${st.done ?? 0}/${st.total}` : ""; // the backfill reports how far its current stage is
			return `Syncing${st.stage ? ` (${st.stage}${progress})` : ""}…`;
		}
```

- [ ] **Step 4: Run to verify they pass**

Run: `npm test`
Expected: PASS (22 old tests, with `trendedText` and `pillText` changed, plus 8 new: 30 in total).

- [ ] **Step 5: Check the page still loads**

Run: `node -e "const h=require('fs').readFileSync('viewer.html','utf8'); const s=h.split('<script>')[1].split('</script>')[0]; new Function(s); console.log('script parses')"`
Expected: `script parses` (a duplicate `norm` or a typo would throw here).

- [ ] **Step 6: Commit**

```bash
git add viewer.html viewer-logic.test.mjs
git commit -m "feat: viewer helpers for dates, page queries, gain text and backfill progress"
```

---

### Task 2: A paged, server-filtered list

**Files:**
- Modify: `viewer.html` (markup, CSS, the list/controls/init code)
- Modify: `viewer-logic.test.mjs` (remove `fits`/`compareRepos` tests, update the static checks)
- Modify: `.gitignore` (`kb-demo/`), `.claude/launch.json` (temporary)

**Interfaces:**
- Consumes (Task 1): `norm`, `validDay`, `isoWeek`, `rangeFor`, `pageParams`, `gainText`, `trendedText`, `readmeOnly`, `sequencer`. From the server (plan 1): `GET /api/repos` (`{total, items}`; item fields `id, full_name, owner, name, url, description, language, topics, stars, forks, week_gain, rank, weeks_trended, first_seen, last_trended, tier, days_trended, best_rank, gain, gain_period, image`) and `GET /api/facets` (`{languages: [{name, count}], first_day, last_day}`).
- Produces: `LIST` (`items`, `total`, `loading`, `error`, `seq`, `ctl`, `lastDay`, `latest`), `load(reset)`, `visible()` (= the loaded items), `openLinked(l)` (async; fetches a repository that is not on a loaded page). `fits` and `compareRepos` are deleted.

- [ ] **Step 1: Build the demo store and its server entry (tooling, not committed except `.gitignore`)**

Add `kb-demo/` to `.gitignore` (under `kb.v1.bak/`). Then seed a synthetic store (random vectors: the grid, filters, dialog and history are what it exercises, not semantic search):

```bash
.venv-kb/Scripts/python - <<'EOF'
import random, sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, ".")
from ghkb.chunking import build_chunks
from ghkb.config import EMBED_MODEL
from ghkb.ingest import signature
from ghkb.store import Store, iso_week

random.seed(3)
WORDS = "video render database agent browser compiler terminal editor testing memory vector graph audio mobile security docker rust python".split()
LANGS = ["Python", "Rust", "Go", "TypeScript", "C++", "Shell", None]
store = Store(Path("kb-demo"), EMBED_MODEL)
for i in range(1, 401):
    tier = 1 if (i % 3 == 0 or i == 1) else 0
    w = random.sample(WORDS, 3)
    readme = (f"# Repo {i}\n\nIntro about {w[0]}.\n\n## Install\n\n" + "Run the installer. " * 12 + f"\n\n## Usage\n\nUse it for {w[1]} and {w[2]}.\n") if tier else ""
    name = f"{w[0]}-{i}"
    desc = f"A {w[0]} tool for {w[1]} and {w[2]}" if i % 7 else None
    if i == 2:
        desc = "<img src=x onerror=alert(1)> & <b>bold</b> description"
    store.upsert_repo({
        "repo_id": i, "full_name": f"demo{i % 40}/{name}", "owner": f"demo{i % 40}", "name": name, "url": f"https://github.com/demo{i % 40}/{name}",
        "description": desc, "language": random.choice(LANGS), "topics": random.sample(WORDS, 2), "stars": random.randint(10, 90000),
        "forks": random.randint(0, 900), "pushed_at": "2026-10-10T00:00:00Z", "default_branch": "main", "readme": readme,
        "readme_sha": f"sha{i}" if tier else None, "readme_path": "README.md" if tier else None, "first_seen": "2026-08-01", "tier": tier,
    })
    days = sorted({f"2026-{m:02d}-{d:02d}" for m in (8, 9, 10) for d in random.sample(range(1, 14), random.randint(1, 3))})
    for day in days:
        store.put_snapshot(i, day, "d", random.randint(1, 25), 100, random.randint(5, 900), day)
    if i == 1:  # a long history: 300 days of 2025 as well
        for n in range(300):
            day = (date(2025, 1, 1) + timedelta(n)).isoformat()
            store.put_snapshot(1, day, "d", random.randint(1, 25), 100, random.randint(5, 900), day)
    store.upsert_repo({"repo_id": i, "last_trended": iso_week(date.fromisoformat(days[-1])), "first_seen": days[0] if i != 1 else "2025-01-01"})
    chunks = build_chunks(store.get_repo(i))
    store.replace_repo_chunks(i, chunks, [[random.random() for _ in range(384)] for _ in chunks], signature(chunks, EMBED_MODEL))
print("repos", store.repo_count(), "chunks", store.count(), "facets", store.facets()["first_day"], store.facets()["last_day"])
store.close()
EOF
```
Expected: `repos 400 chunks … facets 2025-01-01 2026-10-13` (the last day may be 2026-10-12 or -13: a random choice).

Add a temporary entry to `.claude/launch.json` `configurations` (reverted in Task 5):

```json
		{
			"name": "kb-demo",
			"runtimeExecutable": ".venv-kb/Scripts/python.exe",
			"runtimeArgs": ["server.py", "--port", "8777", "--dir", "kb-demo"],
			"port": 8777,
			"url": "http://127.0.0.1:8777"
		}
```

Start it with `preview_start` `{name: "kb-demo"}`. The server loads the embedding model first and can refuse connections for about 30 seconds: wait for `curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8777/api/facets` to print `200` before opening the page.

- [ ] **Step 2: Write the failing static tests** (`viewer-logic.test.mjs`)

Delete the two tests that cover the client-side filter and sort (`the status and language filters` and `sorting: this week's repositories lead…`, lines 56-77) and the names `fits, compareRepos` from the destructuring on line 14. Replace the test `the page asks the server for its data and carries none of its own` (lines 163-167) with:

```js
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
```

- [ ] **Step 3: Run to verify they fail**

Run: `npm test`
Expected: FAIL (the new static tests: the page still calls `api("/api/repos")`, has `fits(`, `scorer(` and so on).

- [ ] **Step 4: Edit the markup** (`viewer.html`)

1. Search input (line 271): add `maxlength="500"` to `<input id="q" …>`.
2. Quick filters (lines 285-289): remove the three `<span class="n"></span>` counts, so each button is `<button type="button" data-t="week" aria-pressed="false">This week</button>` and so on, and add a tooltip on `Earlier`: `title="Before the last 7 days"`.
3. After the closing `</div>` of `.types`, before the `Language` label, insert the date range:

```html
	<label class="rng"><span>From</span><input id="since" type="date"></label>
	<label class="rng"><span>To</span><input id="until" type="date"></label>
```
4. The sort options (lines 293-299) become:

```html
	<select id="sort">
		<option value="gain">Latest gain</option>
		<option value="days">Most days trended</option>
		<option value="rank">Best rank</option>
		<option value="new">Newest first seen</option>
		<option value="stars">Most stars</option>
		<option value="name">Name A–Z</option>
	</select>
```
5. In `<main>` (lines 301-310): put the "show more" button after the grid, and delete the suggestions container (`<div id="empty-sug" class="sug"></div>`):

```html
		<ul id="grid" class="grid"></ul>
		<button class="btn more" id="more" type="button" hidden></button>
```

- [ ] **Step 5: Edit the CSS** (`viewer.html`)

Delete the `.n` rule (line 62) and the `.sug` rule (line 109). Add after the `select` rule (line 82):

```css
input[type="date"] { min-height: 44px; padding: 0 10px; font-size: var(--t-sm); background: var(--surface); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); cursor: pointer; }
.rng { display: inline-flex; align-items: center; gap: 6px; font-size: var(--t-sm); color: var(--muted); }
.more { display: block; margin: 24px auto 8px; }
```
In the `@media (max-width: 860px)` block change `select { flex: 1 1 0; min-width: 0; }` to `select, .rng { flex: 1 1 0; min-width: 0; } .rng input { flex: 1; min-width: 0; }`. In `@media (pointer: fine)` change `.btn, select { min-height: 40px; }` to `.btn, select, input[type="date"] { min-height: 40px; }`. Add `input[type="date"]:hover { background: var(--surface-2); }` inside the `@media (hover: hover)` block.

- [ ] **Step 6: Replace the state and data code** (`viewer.html` script)

1. Lines 359-363, from `/* ==== state and small helpers` through the `PENDING` line, become:

```js
/* ==== state and small helpers =================================================================== */
const state = { q: "", lang: "", type: "all", since: "", until: "", sort: "gain", repo: null, tab: null, jump: null };
const LIST = { items: [], total: 0, loading: false, error: null, seq: sequencer(), ctl: null, lastDay: null, latest: null }; // the pages loaded so far, in the server's order
const DETAILS = new Map(); // lower-case full name -> { sections, history, history_total, readme_path } from /api/repos/<owner>/<name>, or { error }
const PENDING = new Set();
```
(keep the `const $ =` and `const $$ =` lines that follow).

2. Lines 407-425, from `/* ==== repository text (search) ===` through the end of `prepare()`, become:

```js
/* ==== repository text (search) ================================================================== */
// cards from the server as the page uses them: `recent` = last trended in the week of the newest snapshot the database has
const prepare = (list) => list.map((r) => ({ ...r, recent: r.last_trended != null && r.last_trended === LIST.latest }));
```

3. Lines 427-450 (`/* ==== search and filter` through the end of `syncSort()`): keep `tokens` and `esc` (lines 428-429) and replace everything from `// relevance: a name or topic hit beats…` to the end of `syncSort()` with:

```js
const visible = () => LIST.items; // what the grid and the repository arrows walk: the pages loaded so far
```

4. Lines 485-496 (`// the first place a query matches` through the end of `snippet()`) become:

```js
// the card's text: the description with the search words marked; a hit the card cannot show was in the README
function snippet(r, t) {
	if (readmeOnly(r, t)) return h("span", {}, h("b", {}, "README: "), "matches your search");
	const text = r.description || "No description";
	return h("span", {}, t.length ? hl(text, t) : text);
}
```

5. In `card()` (lines 504-522) change the badge and meta lines:

```js
			const badge = r.recent && r.gain != null ? h("span", { class: "pill", "aria-hidden": "true" }, gainText(r)) : null;
```
```js
				h("span", { class: "meta" }, trendedText(r) + (r.tier === 0 ? " · no README indexed" : ""))));
```

6. Lines 524-581 (from `// the count is announced once typing settles` through the end of `render()`): keep `announce` (524-528), `land` (537) and `repoCount` (538) and replace `diagnose`, `paintEmpty`, `paintNothing` and `render` (lines 529-536 and 539-581) with the code below. Put it where those functions were; `announce`, `land` and `repoCount` stay in place around it.

```js
const filtered = () => !!(state.q.trim() || state.lang || state.since || state.until);
// a page with nothing to list says why instead of showing an empty grid
function paintNothing(heading, text, clearable = false) {
	$("#count").textContent = "";
	$("#grid").replaceChildren();
	$("#empty-h").textContent = heading;
	$("#empty-p").textContent = text;
	$("#clear").hidden = !clearable;
	$("#more").hidden = true;
	$("#empty").hidden = false;
}
// the button under the grid: more pages, the page loading, or a failed request to try again
function paintMore() {
	const more = $("#more"), left = LIST.total - LIST.items.length;
	more.disabled = LIST.loading;
	more.textContent = LIST.loading ? "Loading…" : LIST.error ? `Could not load more (${LIST.error}). Try again` : `Show more (${fmt(left)} left)`;
	more.hidden = !LIST.items.length || (!LIST.loading && !LIST.error && left <= 0);
}
function render() {
	paintMore();
	if (LIST.error && !LIST.items.length) return paintNothing("Cannot reach the server", `${LIST.error}. Start it with: .venv-kb/Scripts/python server.py`);
	if (LIST.loading && !LIST.items.length) return; // the first page of a new search is on its way
	if (!LIST.total) {
		return filtered()
			? paintNothing(`No repositories match${state.q.trim() ? ` “${cut(state.q.trim(), 60)}”` : ""}`, "A name, description, topic or README word counts, with case and accents ignored. Try fewer words, or loosen a filter.", true)
			: paintNothing("No repositories yet", "Run python sync.py (this week's trending) or python backfill.py (the last two years) to fill the knowledge base.");
	}
	const count = repoCount(LIST.total);
	$("#count").textContent = count;
	announce(count);
	const t = tokens(), grid = $("#grid");
	const items = LIST.items.map((r) => card(r, t));
	if (items.length !== grid.children.length || items.some((li, k) => li !== grid.children[k])) grid.replaceChildren(...items); // untouched when nothing changed
	$("#empty").hidden = true;
}
// one page of the list. reset = a new search or filter: start over, abort the request in flight, and ignore any answer that is not for the newest request
async function load(reset) {
	if (reset) { LIST.ctl?.abort(); LIST.items = []; LIST.total = 0; LIST.error = null; }
	else if (LIST.loading) return;
	const id = LIST.seq.next(), ctl = new AbortController();
	const from = LIST.items.length, refocus = !reset && document.activeElement === $("#more");
	LIST.ctl = ctl;
	LIST.loading = true;
	paintMore();
	try {
		const d = await api(`/api/repos?${pageParams(state, from)}`, undefined, ctl.signal);
		if (!LIST.seq.current(id)) return; // a newer request has started: this answer is stale
		LIST.total = d.total;
		LIST.items.push(...prepare(d.items));
		LIST.error = null;
	} catch (err) {
		if (!LIST.seq.current(id) || err.name === "AbortError") return;
		LIST.error = err.message;
	}
	LIST.loading = false;
	render();
	if (refocus) $$("#grid .card")[from]?.focus(); // "Show more" had the focus: it moves to the first new card
}
```

- [ ] **Step 7: Replace the controls** (`viewer.html` script, lines 739-778)

Replace the `lang`, `sort` and `input` handlers (739-741), the `q` keydown handler (743-751), `setType` with its handlers (765-770) and the `clear` handler (771-778) with the code below, keeping the grid arrow-key handler (753-764) and the two icon lines (779-780) as they are:

```js
$("#lang").addEventListener("change", (e) => { state.lang = e.target.value; load(true); });
$("#sort").addEventListener("change", (e) => { state.sort = e.target.value; load(true); });
let typed = 0; // typing waits for a pause: one request per burst, not one per key
$("#q").addEventListener("input", (e) => { state.q = e.target.value; clearTimeout(typed); typed = setTimeout(() => load(true), 250); });
// search box: Enter opens the top result, Down moves into the cards, Esc clears (then leaves)
$("#q").addEventListener("keydown", async (e) => {
	if (e.isComposing) return;
	if (e.key === "Enter") {
		e.preventDefault();
		clearTimeout(typed);
		await load(true); // the top result of what was just typed, not of the last page that arrived
		$("#grid .card")?.click();
	} else if (e.key === "ArrowDown") { e.preventDefault(); $("#grid .card")?.focus(); }
	else if (e.key === "Escape") {
		e.preventDefault();
		if (e.target.value) { e.target.value = ""; e.target.dispatchEvent(new Event("input")); } else e.target.blur();
	}
});
```
```js
const paintTypes = () => document.querySelectorAll(".types button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.t === state.type)));
function setType(ty) { // a quick date filter: the range it stands for is shown in the date boxes
	Object.assign(state, { type: ty }, rangeFor(ty, LIST.lastDay));
	$("#since").value = state.since;
	$("#until").value = state.until;
	paintTypes();
	load(true);
}
function setRange() { // the date boxes: an incomplete or impossible date counts as empty, and a range of its own un-presses the quick filters
	const since = $("#since").value, until = $("#until").value;
	Object.assign(state, { since: validDay(since) ? since : "", until: validDay(until) ? until : "" });
	state.type = state.since || state.until ? "custom" : "all";
	paintTypes();
	load(true);
}
document.querySelectorAll(".types button").forEach((b) => b.addEventListener("click", () => setType(b.dataset.t)));
$("#since").addEventListener("change", setRange);
$("#until").addEventListener("change", setRange);
$("#more").addEventListener("click", () => load(false));
$("#clear").addEventListener("click", () => {
	Object.assign(state, { q: "", lang: "", sort: "gain" }); // back to the defaults, sort included
	$("#q").value = "";
	$("#lang").value = "";
	$("#sort").value = "gain";
	setType("all");
	land();
});
```

- [ ] **Step 8: `api()`, `openRepo`, `openLinked`, `init`** (`viewer.html` script)

1. `api()` (lines 968-972) takes an abort signal:

```js
async function api(path, body, signal) {
	const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal } : { signal });
	if (!r.ok) throw await failure(r);
	return r.json();
}
```
2. `openRepo` (lines 630-634): `state.tab = readmeOnly(r, tokens()) ? "readme" : "overview";` replaces the two lines that computed `at` from `firstHit`.
3. `openLinked` (lines 952-959) becomes async and fetches a repository that is not on a loaded page:

```js
// open a repository from an address: "#owner/name", or "#owner/name&s=3" at README section 3. One that is not on a loaded page is fetched by name.
async function openLinked(l) {
	if (!l) { if (dlg.open) dlg.close(); return; }
	const want = l.name.toLowerCase();
	let r = LIST.items.find((x) => x.full_name.toLowerCase() === want);
	if (!r) {
		const [owner, name] = l.name.split("/");
		let d;
		try { d = await api(`/api/repos/${encodeURIComponent(owner)}/${encodeURIComponent(name)}`); }
		catch { d = null; }
		if (parseHash(location.hash)?.name.toLowerCase() !== want) return; // the address changed while this was on its way
		if (!d) { if (dlg.open) dlg.close(); toast(`${l.name} is not in the knowledge base`); return; }
		r = prepare([d])[0];
		DETAILS.set(d.full_name.toLowerCase(), d);
	}
	if (l.s == null) { if (r !== state.repo || !dlg.open) openRepo(r); return; }
	state.tab = "readme";
	show(r, l.s);
}
```
4. `init()` (lines 1129-1149) becomes:

```js
async function init() {
	$("#sort").value = state.sort; // a form value the browser restored on reload must not disagree with the state
	state.q = $("#q").value;
	let facets;
	try {
		facets = await api("/api/facets");
	} catch (err) {
		paintNothing("Cannot reach the server", `${err.message}. Start it with: .venv-kb/Scripts/python server.py`);
		return;
	}
	LIST.lastDay = facets.last_day;
	LIST.latest = isoWeek(facets.last_day);
	$("#foot").textContent = `${facets.first_day ? `Snapshots from ${facets.first_day} to ${facets.last_day}. ` : ""}The repositories are read from this computer's database; a sync contacts github.com. Asking a question sends the question, the last few turns and the matching excerpts (public README text) to Anthropic through the claude CLI.`;
	$("#lang").replaceChildren(h("option", { value: "" }, "All languages"), ...facets.languages.map((l) => h("option", { value: l.name }, `${l.name} (${fmt(l.count)})`)));
	$$(".types button").forEach((b) => { b.hidden = !facets.last_day && b.dataset.t !== "all"; }); // no snapshot days yet: no date shortcuts
	for (const id of ["#since", "#until"]) { $(id).min = facets.first_day ?? ""; $(id).max = facets.last_day ?? ""; $(id).value = ""; }
	await load(true);
	openLinked(parseHash(location.hash));
}
```
(the `hashchange` listener at the end of the script already calls `openLinked(parseHash(location.hash))`).

- [ ] **Step 9: Remove the logic nothing uses any more** (`viewer.html`, `kb-logic` block)

Delete `fits` and `compareRepos` with their comments (the functions at lines 861-876 of the original file). Then check what is left over:

Run: `grep -nE "WEIGHT|segments\(|firstHit|diagnose|syncSort|picked|\bfits\b|compareRepos|paintEmpty|repos\b" viewer.html`
Expected: no output except words inside comments or strings (`repos` in "Trending repos", "repositories"). Anything else is a reference the rewrite missed: fix it.

- [ ] **Step 10: Run the tests**

Run: `npm test`
Expected: PASS (28 tests: 30 from Task 1 minus the two removed plus the three new static tests, less the old API test replaced by the new one: the exact count is whatever the file now holds, with no failures).

Run the parse check from Task 1, step 5. Expected: `script parses`.

- [ ] **Step 11: Check it in the browser against the demo store**

Open `http://127.0.0.1:8777/` in the Browser pane (tab from `preview_start`). Verify, reading the page with `read_page` or `get_page_text` and checking `read_console_messages` and `read_network_requests`:

1. 60 cards are shown, the count reads `400 repositories`, the button reads `Show more (340 left)`, the console has no errors, and exactly one `/api/repos?limit=60&offset=0&sort=gain` request (plus `/api/facets` and `/api/status`) was made.
2. Click `Show more`: 120 cards, `Show more (280 left)`; the focus moves to card 61.
3. Type `video` quickly: one request after the pause (`q=video`), not one per letter; the count falls; cards show the description with `video` marked; a card whose hit is not in its own text reads `README: matches your search`.
4. Pick language, then each sort in turn: a request each, the order changes (`Name A–Z` is alphabetical, `Most stars` descending).
5. `This week` sets the From/To boxes (From = the last day minus 6) and the button is pressed; editing From by hand un-presses all three buttons; `Earlier` gives a different list; typing an impossible date in a box (clear it) sends no `since`.
6. A query with no match (`zzzzqq`): the empty state `No repositories match “zzzzqq”` with `Clear search and filters`; that button restores everything and focuses the search box.
7. A reversed range (From after To): the empty state, no error.
8. Stop the demo server (`preview_stop`), click `Show more` or change a filter: a readable message (`Cannot reach the server…` or `Could not load more (…). Try again`), then restart it and use `Try again`: it recovers.
9. Resize to `mobile` (375 px): the filter row wraps, the date boxes shrink, nothing scrolls sideways; reset with `desktop`.

Fix anything that fails before committing.

- [ ] **Step 12: Commit**

```bash
git add viewer.html viewer-logic.test.mjs .gitignore
git commit -m "feat: the viewer loads the repository list a page at a time with server-side filters and a date range"
```
(`.claude/launch.json` keeps its temporary demo entry and is not added.)

---

### Task 3: The dialog and the pill show the new data

**Files:**
- Modify: `viewer.html`
- Modify: `viewer-logic.test.mjs`

**Interfaces:**
- Consumes (Tasks 1 and 2): `gainText`, `trendedText`, `LIST`, `DETAILS`, `PENDING`, `openLinked`, `loadDetail`, `refresh`, `toast`, `plural`, `fmt`. From the server: `history` rows `{day, period, rank, stars, gain, captured}` (plus `week` and `week_gain` until Task 4), `history_total`, `GET /api/repos/{owner}/{name}?history=all`.
- Produces: `loadHistory(r)`; `readmeView(r, d, t)` and `historyView(r, d)` take the repository.

- [ ] **Step 1: Write the failing static tests** (`viewer-logic.test.mjs`)

Append:

```js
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `npm test`
Expected: FAIL (the old week fields are still in `historyView` and `panel`).

- [ ] **Step 3: Edit the dialog code** (`viewer.html`)

1. `overviewView` (lines 642-651): replace the `stats` rows array with:

```js
		h("dl", { class: "stats" }, ...[
			["Stars", fmt(r.stars)], ["Forks", fmt(r.forks)], ["Language", r.language ?? "–"],
			["Latest gain", r.gain != null ? `${gainText(r)} (${r.last_trended ?? "–"})` : "–"], ["Best rank", r.best_rank ?? "–"],
			["Trending", trendedText(r)], ["First seen", r.first_seen ?? "–"],
			["README", r.tier === 0 ? "not indexed (it only trended briefly)" : "indexed"],
		].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
```
2. `readmeView` (lines 652-658) takes `r` and explains an absent README:

```js
function readmeView(r, d, t) {
	if (!d.sections.length) return h("p", { class: "none" }, r.tier === 0 ? "The README is not indexed: this repository only trended briefly. Open it on GitHub to read it." : "There is no README text for this repository.");
	return h("div", { class: "readme" }, ...d.sections.map((s) => {
		const body = s.section && s.text.startsWith(s.section + "\n") ? s.text.slice(s.section.length + 1) : s.text; // the heading path is the chunk's first line; it is shown as the title
		return h("section", { class: "sec", id: `sec-${s.n}` }, s.section ? h("h3", {}, hl(s.section, t)) : null, h("div", { class: "prose" }, hl(body, t)));
	}));
}
```
3. `historyView` (lines 659-665) becomes:

```js
function historyView(r, d) {
	if (!d.history.length) return h("p", { class: "none" }, "This repository has not been seen trending yet.");
	const more = d.history_total > d.history.length;
	return h("div", {},
		h("table", { class: "hist" },
			h("caption", {}, `${more ? `The latest ${fmt(d.history.length)} of ${fmt(d.history_total)} snapshots` : plural(d.history.length, "snapshot")}, newest first`),
			h("thead", {}, h("tr", {}, ...["Day", "List", "Rank", "Stars", "Gain"].map((x) => h("th", { scope: "col" }, x)))),
			h("tbody", {}, ...d.history.map((x) => h("tr", {}, h("th", { scope: "row" }, x.day), h("td", {}, x.period === "w" ? "weekly" : "daily"), h("td", {}, String(x.rank ?? "–")), h("td", {}, fmt(x.stars)), h("td", {}, `+${fmt(x.gain)}`))))),
		more ? h("button", { class: "btn more", type: "button", onclick: () => loadHistory(r) }, `Show all ${fmt(d.history_total)}`) : null);
}
// the dialog shows the latest 120 snapshots; this fetches them all and redraws
async function loadHistory(r) {
	const k = r.full_name.toLowerCase(), old = DETAILS.get(k), key = k + "#all";
	if (!old || old.error || PENDING.has(key)) return;
	PENDING.add(key);
	try {
		const d = await api(`/api/repos/${encodeURIComponent(r.owner)}/${encodeURIComponent(r.name)}?history=all`);
		DETAILS.set(k, { ...old, history: d.history, history_total: d.history_total });
	} catch (err) { toast(`Could not load the full history: ${err.message}`); }
	PENDING.delete(key);
	if (state.repo === r && dlg.open) refresh();
}
```
4. `panel` (lines 667-694): the body call and the copied text:

```js
		else body = k === "readme" ? readmeView(r, d, t) : historyView(r, d);
```
```js
	const text = k === "overview" ? repoText(r, null) : !d || d.error ? "" : k === "readme" ? d.sections.map((s) => s.text).join("\n\n") : d.history.map((x) => `${x.day}  ${x.period === "w" ? "weekly" : "daily"}  rank ${x.rank ?? "-"}  ${x.stars} stars  +${x.gain}`).join("\n");
```
5. `draw()` (lines 696-709): the repository arrows need the repository to be in the loaded list (an address can open one that is not):

```js
		const bar = at >= 0 && list.length > 1 && h("div", { class: "bar" }, h("div", { class: "posts", role: "group", "aria-label": "Repositories" },
```
(leave the rest of that statement as it is.)
6. `openSync` (line 1022 onwards): add a progress row after the `Repositories` row:

```js
		...row("Progress", st.total ? `${st.stage ?? "working"} ${st.done ?? 0}/${st.total}` : null),
```

- [ ] **Step 4: Run to verify they pass**

Run: `npm test`
Expected: PASS. Run the parse check from Task 1, step 5: `script parses`.

- [ ] **Step 5: Check it in the browser against the demo store**

Reload `http://127.0.0.1:8777/`. Verify:

1. Open a tier-1 repository: the Overview rows read `Latest gain  +N in a day (2026-W…)`, `Best rank`, `Trending  Trended N weeks (M days) · last …`, `README  indexed`. The README tab shows sections. The History tab lists `Day / List / Rank / Stars / Gain` rows and the caption.
2. Open a tier-0 repository (one whose card says `· no README indexed`): README tab reads `The README is not indexed: this repository only trended briefly…`; Overview `README  not indexed…`; History has one to three rows; no `undefined`, `NaN` or `null` text anywhere in the dialog (check with `get_page_text`).
3. Search `demo` then open a card: the repository arrows `[` `]` move through the loaded list.
4. Repository `demo1/…` (the one with 300 extra days; find it by sorting `Newest first seen` ascending is not offered, so search `video-1`? use `#` address instead): open it; History caption reads `The latest 120 of N snapshots, newest first`; click `Show all N`: the table grows to N rows, the focus stays in the dialog, and a second click is impossible (the button is gone).
5. The repository whose description is `<img src=x onerror=alert(1)> & <b>bold</b> description` (repo 2, search `onerror`): the card and the dialog show that text literally; no alert, no bold.
6. Deep links: copy a repository from the last page (click `Show more` until the end, open the last card, copy its `#owner/name` from the address bar), reload on that address: it opens without the list having it on the first page. `#nobody/none`: a toast `nobody/none is not in the knowledge base`, no dialog. Edit the address between two repositories quickly: the dialog ends on the last one.
7. Write a running status (the pill checks need a status file the server reads from the project root, `status.json`): back it up, then

```bash
cp status.json status.json.bak 2>/dev/null; echo '{"state":"running","stage":"enrich","done":120,"total":4000,"repos_total":400,"chunks_total":1200,"failed":0}' > status.json
```
Reload: the pill reads `Syncing (enrich 120/4000)…`; click it: the dialog has `Progress  enrich 120/4000`. Restore the real file: `mv status.json.bak status.json` (or delete `status.json` if there was none to back up), and confirm with `git status --short` that nothing tracked changed.

- [ ] **Step 6: Commit**

```bash
git add viewer.html viewer-logic.test.mjs
git commit -m "feat: the viewer dialog shows gain, rank, days, a capped history and backfill progress"
```

---

### Task 4: The server sheds what only the old viewer needed

**Files:**
- Modify: `ghkb/api.py`, `ghkb/config.py`
- Modify: `tests/test_api.py`

**Interfaces:**
- Produces: `GET /api/repos` always answers `{total, items}` (default `limit` 60, `PAGE_DEFAULT`); cards carry no `excerpt`; history rows are `{day, period, rank, stars, gain, captured}` only (no `week`, `week_gain`).
- Consumes: nothing from Tasks 1-3 except that the viewer no longer reads the removed fields (Task 3 removed the last `x.week`).

- [ ] **Step 1: Move the tests to the paged shape (they fail until Step 3)** (`tests/test_api.py`)

Replace `test_repos_lists_a_card_per_repository` (lines 311-319) and the two tests after it that read the legacy list:

```python
def test_repos_lists_a_page_of_cards_by_default(env):
    r = env.client.get("/api/repos")
    body = r.json()
    assert r.status_code == 200 and body["total"] == 3 and [c["full_name"] for c in body["items"]] == ["neondatabase/neon", "clerk/javascript", "acme/empty"]
    neon = body["items"][0]
    assert (neon["id"], neon["week_gain"], neon["rank"], neon["weeks_trended"], neon["topics"]) == (1, 500, 2, 2, ["postgres", "serverless"])
    assert neon["image"] is None and neon["last_trended"] == "2026-W42"
    assert "readme" not in neon and "readme_head" not in neon and "excerpt" not in neon and "sig" not in neon
    assert body["items"][2]["week_gain"] is None and body["items"][2]["weeks_trended"] == 0


def test_the_default_page_is_sixty_repositories(env):
    for i in range(10, 80):
        env.store.upsert_repo({"repo_id": i, "full_name": f"bulk/r{i}", "owner": "bulk", "name": f"r{i}", "url": f"https://github.com/bulk/r{i}", "first_seen": "2026-10-13"})
    body = env.client.get("/api/repos").json()
    assert body["total"] == 73 and len(body["items"]) == 60
    assert len(env.client.get("/api/repos", params={"limit": 200}).json()["items"]) == 73


def test_a_card_image_points_at_the_images_mount(env):
    env.store.upsert_repo({"repo_id": 1, "image": "1.png"})
    assert env.client.get("/api/repos").json()["items"][0]["image"] == "/images/1.png"
    assert env.client.get("/images/1.png").status_code == 200
```
(remove the old `test_a_card_image_points_at_the_images_mount` that read `["repos"]`.)

In `test_one_repository_comes_with_its_readme_sections_and_history` replace the `week` line:

```python
    assert [h["day"] for h in d["history"]] == ["2026-10-13", "2026-10-06"] and "week" not in d["history"][0] and "week_gain" not in d["history"][0]
    assert d["history"][0]["gain"] == 500 and d["history"][0]["period"] == "w" and "excerpt" not in d
```
In `test_a_server_started_before_the_first_sync_has_nothing_to_show_and_does_not_fail` replace `client.get("/api/repos").json()["repos"] == []` with `client.get("/api/repos").json() == {"total": 0, "items": []}`.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv-kb/Scripts/python -m pytest tests/test_api.py -q`
Expected: FAIL (the default is still the full list under `repos`; history still has `week`).

- [ ] **Step 3: Implement**

`ghkb/config.py`: next to `PAGE_MAX` add `PAGE_DEFAULT = 60        # repositories one /api/repos page returns unless asked for more`.

`ghkb/api.py`:
- Imports: remove `from .chunking import excerpt`, `from .store import iso_week`, and `datetime, timezone` from the `datetime` import if nothing else uses them (keep `date`); add `PAGE_DEFAULT` to the `.config` import. Find leftovers with `grep -nE "excerpt|iso_week|datetime|timezone" ghkb/api.py`.
- `_card(row)` loses its flag and the excerpt:

```python
def _card(row: dict) -> dict:
    """A store card row as the page sees it: the image is a URL path."""
    return {
        "id": row["repo_id"], "full_name": row["full_name"], "owner": row["owner"], "name": row["name"], "url": row["url"],
        "description": row["description"], "language": row["language"], "topics": row["topics"], "stars": row["stars"],
        "forks": row["forks"], "week_gain": row["week_gain"], "rank": row["rank"], "weeks_trended": row["weeks_trended"],
        "first_seen": row["first_seen"], "last_trended": row["last_trended"],
        "tier": row["tier"], "days_trended": row["days_trended"], "best_rank": row["best_rank"],
        "gain": row["gain"], "gain_period": row["gain_period"],
        "image": f"/images/{row['image']}" if row["image"] else None,
    }
```
- Delete `_history_row`.
- `api_repos`: `limit` becomes `Annotated[int, Query(ge=1, le=PAGE_MAX)] = PAGE_DEFAULT`, the `if limit is None:` full-list branch is deleted, and the return is `[_card(r) for r in rows]`:

```python
        with store_lock:
            text_ids = store.repo_ids_for_chunks(store.search_fts(fts_query(q), TEXT_MATCHES)) if q else None
            total, rows = store.list_page(limit, offset, q, text_ids, lang, tier, since and since.isoformat(), until and until.isoformat(), sort)
        return {"total": total, "items": [_card(r) for r in rows]}
```
- `api_repo`: `"history": shown,` (no `_history_row`).

- [ ] **Step 4: Run to verify they pass, then the whole suite**

Run: `.venv-kb/Scripts/python -m pytest -q` and `npm test`
Expected: all Python tests pass (about 423) and all JS tests pass. If a test in `test_server.py` or elsewhere read the removed fields, fix it the same way (the earlier grep found none).

- [ ] **Step 5: Confirm the viewer still works against the trimmed API**

Restart the demo server (`preview_stop`, then `preview_start` `{name: "kb-demo"}`, wait for `/api/facets` to answer 200), reload `http://127.0.0.1:8777/`: 60 cards, a repository opens with its History tab, `get_page_text` shows no `undefined`. Expected: identical behaviour to Task 3 (the viewer never read the removed fields).

- [ ] **Step 6: Commit**

```bash
git add ghkb/api.py ghkb/config.py tests/test_api.py
git commit -m "refactor: /api/repos always pages; drop the full list, the history shim and the README excerpt"
```

---

### Task 5: Final checks, spec amendments, clean-up

**Files:**
- Modify: `docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md`
- Revert: `.claude/launch.json`
- Remove (untracked): `kb-demo/`

**Interfaces:** none produced; consumes everything above.

- [ ] **Step 1: Responsive and keyboard pass in the browser (demo server)**

On `http://127.0.0.1:8777/`:
1. Keyboard only: `/` focuses search; type, `Enter` opens the top result; `Esc` closes the dialog; `Tab` reaches the quick filters, the date boxes, the selects and `Show more`; arrow keys move across cards after a second page was loaded; `[` `]` change repository inside the dialog; `?` opens the shortcut sheet.
2. `resize_window` to `mobile` (375 px): the header, filter row, date boxes and the dialog fit without sideways scrolling; `Show more` is reachable; the dialog's panels stack. Then `tablet`, then `desktop`.
3. Dark and light themes (toggle): the new date boxes and `Show more` follow the colours.
4. `read_console_messages` with `onlyErrors`: none during all of the above.
5. 400 repositories, ten pages loaded (`Show more` six or seven times to the end): scrolling stays smooth, no layout jumps (the cards use `content-visibility`).

Fix anything that fails and re-run the suites before continuing.

- [ ] **Step 2: Amend the spec section 7** (`docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md`)

Read the section first (`grep -n "^## 7" docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md`), then add, after its last bullet:

```markdown
- **As built.** The grid is a list of the pages loaded so far (`LIST`), `PAGE = 60`, with a "Show more" button that becomes "Try again" after a failed request; a newer request always wins over an older one. "Best match" is not a sort (the API has no relevance order; meaning-based search is the Ask page). The quick filters count back from the last snapshot day in `/api/facets`: `This week` is the 7 days up to it, `Earlier` is everything before those 7 days (a repository that trended in both is under both), and the From and To boxes set a custom range. An empty result offers only "Clear search and filters". The footer shows the snapshot range. A card shows `+N this week` for a weekly list and `+N in a day` for a daily one, and "no README indexed" for tier 0. The dialog's History tab shows the latest 120 snapshots with "Show all N".
```

- [ ] **Step 3: Remove the temporary tooling**

Stop the demo server (`preview_stop`), restore `.claude/launch.json`:

```bash
git checkout -- .claude/launch.json
```
and delete the demo store (untracked, git-ignored, made by this plan; it holds only synthetic rows). Look at it first, then remove it:

```bash
ls kb-demo && rm -rf kb-demo
```
Confirm `git status --short` lists only the spec file.

- [ ] **Step 4: Full verification**

Run: `.venv-kb/Scripts/python -m pytest -q` and `npm test`
Expected: Python all pass (about 423, 3 skipped), JS all pass. Both counts go in the final message.

- [ ] **Step 5: Commit**

```bash
git add docs/superpowers/specs/2026-10-14-ghkb-scale-backfill-design.md
git commit -m "docs: record how the viewer was built for paging"
```

---

## Not in this plan (deliberate)

- **Cleanup of code only the old list used:** `Store.list_cards()` without an id, the README head in `CARD`, `chunking.excerpt` and `EXCERPT_CHARS` (still covered by `test_chunking.py`). They are harmless; remove them in a separate change if the unused-code check flags them.
- **A reload endpoint** for the server to see vectors written by a sync or backfill (spec section 10): restarting the server remains the answer.
- **Growing `eval/questions.json`** and the real backfill run: they need the user's go-ahead and are listed at the end of plan 1. Remember `test_the_committed_questions_are_well_formed` asserts exactly 10 questions and must change with them.

---

## Self-review (against the spec and plan 1)

- **Spec coverage (section 7):** paging with "Load more" and debounced server-side search, sort, language, date range: Task 2. Quick filters `All | This week | Earlier`: Task 2 (decision 2). Tier-0 card text: Task 2. Pill with stage and `done/total`: Task 1 (`pillText`) and Task 3 (`openSync`). History tab with `day`/`gain` and "show all": Task 3. Pure helpers keep their `node --test` form: Task 1. No `innerHTML` for repository text: a Global Constraint, enforced by the existing test. Plan 1's promises to remove the full-list branch, the `week`/`week_gain` shim and unused card fields: Task 4. Decisions where the spec disagrees with the API (no "Best match", `Earlier` meaning, no suggestions, footer): listed at the top and written back to the spec in Task 5.
- **Placeholders:** none. The one place that says "leave the rest as it is" (Task 3 step 3.5, Task 2 step 7) names exactly which statement to keep.
- **Type consistency:** `pageParams(state, from)` matches its static test regex and its use in `load`; `rangeFor(type, lastDay)` returns `{since, until}` which `setType` spreads into `state`; `readmeView(r, d, t)` and `historyView(r, d)` are called with those arguments in `panel`; `sequencer().next/current` used as `LIST.seq.next()` and `LIST.seq.current(id)`; item fields read by the page (`gain`, `gain_period`, `best_rank`, `days_trended`, `weeks_trended`, `tier`, `last_trended`) are the ones `_card` emits in plan 1 and keeps in Task 4.
- **Review Focus:** 1 (stale answers): `sequencer` test and the static check, plus browser steps 2.3 and 2.8; 2 (addresses): Task 3 step 5.6; 3 (failed request): Task 2 step 11.8; 4 (tier-0 repository): Task 1 text tests, Task 3 step 5.2; 5 (hostile text, long history, odd dates, long query): `pageParams` tests, Task 3 steps 5.4 and 5.5, Task 2 steps 11.5 and 11.7.
