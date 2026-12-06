# ghkb: scale to thousands of repositories with a two-year trending backfill — design

Status: draft for review. Date: 2026-10-14. Extends `2026-10-13-ghkb-design.md` (sections 5, 6, 7, 8 and 6.7 of that spec are amended where stated below).

## 1. Goal

Grow the knowledge base from about 10 repositories to the repositories that appeared on GitHub's trending page over the last two years (September 2024 to now), and keep every capability of the viewer, search and chat working at that size.

"Hundreds of thousands of records" is read as chunks, not repositories. Trending alone cannot give that many repositories (section 2). The target is about 4,000 to 7,000 repositories and about 20,000 to 70,000 chunks.

A good outcome means:

- One resumable command (`backfill.py`) reads the archived daily trending pages, stores each repository with its daily rank and gain history, and indexes it.
- Repositories that trended more than a little are indexed in full (README, image, chunks); the rest are found by name, description, topics and language only (tiered depth).
- The viewer stays fast: it pages, and filtering, sorting and search happen on the server.
- Search and ask can be limited to a date range or language, and answers can say when a repository trended.
- Retrieval bar: about 30 hand-written questions (including repositories of the lighter tier and time-scoped questions), at least 80% with the expected repository in the top 5.

## 2. Evidence (spike, 2026-10-14)

| Source | Result |
|---|---|
| `github.com/trending` | shows the current list only; there is no date parameter |
| Wayback Machine CDX, 2024-09-01 to 2026-10-14, status 200, one per day | bare `/trending`: 757 days of about 774; `?since=weekly`: 242 days; `?since=daily`: 180 days |
| Archived page, 2024-10, 2025-04, 2025-09 (raw `id_` form) | same `<article class="Box-row">` markup as today (16, 11, 17 rows), parseable with the current selectors |
| Gain text on the bare page | `stars today`, not `stars this week`; the current `WEEK` regex rejects it |
| List length | 11 to 17 repositories on the sampled days, not 25 |

Arithmetic (estimates, not measured): about 15 repositories a day over about 750 days is about 11,000 appearances; repeats are common, so about 4,000 to 7,000 unique repositories and, at about 10 chunks for a fully indexed one, about 20,000 to 70,000 chunks. The embedding speed in the first spec (about 250 chunks a minute on CPU) puts full depth for everything at about 4 to 5 hours of embedding and 8,000 to 14,000 API calls; the tiering below targets about a third of that. The share of repositories that reach the full tier is a guess until the crawl has run.

## 3. Non-goals

Per-language trending pages, GraphQL batching of the details call, daily live capture after the backfill, replacing Chroma (for example with `sqlite-vec`), history before 2024-09, and any change to what the weekly sync does today. Each can be a later change if the numbers call for it.

## 4. Data model (schema v2)

`Store` refuses a database of another version today. v2 adds a migration for v1 only; any other version still fails with the existing message.

### snapshots

`(repo_id, day, period, rank, stars, gain, captured)`, primary key `(repo_id, day, period)`; index `snapshots(repo_id)`.

- `day`: ISO date of the capture. `period`: `d` for a daily list, `w` for a weekly list.
- `gain`: stars today for `d`, stars this week for `w` (replaces `week_gain`).
- "Trended N weeks" is derived from the distinct ISO weeks of the days. `last_trended` stays the ISO week of the latest snapshot; `first_seen` becomes the earliest snapshot day, not the run date.
- The live weekly sync writes `period = 'w'`, `day` = the run date. A second run on the same day replaces that row.

### repos

New column `tier`: `0` = details plus the `meta` chunk only (no README fetch, no image, no README chunks); `1` = the full pipeline of the first spec.

A repository is tier 1 if any of these holds:

- it appears on a weekly list (every repository the live sync touches, as today);
- it trended on at least `TIER_MIN_DAYS` (default 1) distinct days;
- its best rank is at most `TIER_MAX_RANK` (default 5).

With `TIER_MIN_DAYS = 1` every repository is tier 1, which is the shipped default: a tier-0 repository only had its tagline, language and trend dates, so the chat could not say what it is ("what is gumroad" answered only with the tagline). The thresholds stay as a lever for a store that grows too large to embed in full. Measured on a 30-day backfill (179 repositories): 2 days or rank 10 made 77% of them tier 1, 3 days or rank 5 made 39%. A daily page lists only 11 to 17 repositories, so a rank limit of 10 covers most of them. The full backfill (2,304 repositories, all tier 1) produced 36,891 chunks.

Both thresholds are constants in `config.py`. Changing them re-runs the promotion stage (SQL only); it never re-crawls. A repository is never demoted by a later run. A tier-0 repository stays searchable through its `meta` chunk (`full_name — description`, topics, language).

### trend_raw and backfill_days (staging)

- `trend_raw(day, rank, full_name, gain, stars, description, language)`: parsed rows before a numeric `repo_id` is known (the page carries only the name).
- `backfill_days(day, status, n_items, error)`: `status` is `ok` or `bad`; a day with a status is not fetched again. A page that could not be fetched is not recorded, so the next run retries it.

### Migration v1 to v2

Runs once in `Store.__init__`, inside a transaction: copy `kb/` to `kb.v1.bak` first; rebuild `snapshots` with the new key (old `week` rows become `period = 'w'`, `day` from `captured`); set `tier = 1` on every existing repository; create the new tables and indexes; set `user_version = 2`.

## 5. Backfill pipeline

`backfill.py` is a separate, resumable entry point. It shares `sync.lock` with `sync.py` so the two never write Chroma together. It refuses to start without a GitHub token (60 calls an hour cannot finish). Exit codes follow `sync.py`.

| Stage | Does | Resume state |
|---|---|---|
| 1 crawl | Wayback CDX lists one snapshot a day for `/trending` (status 200, collapsed by day). Each raw page (`web.archive.org/web/<ts>id_/https://github.com/trending`) is fetched, parsed with `period = "daily"`, and stored in `trend_raw`. A page that does not parse is `bad` and skipped. | `backfill_days` |
| 2 resolve | Each unique `full_name` goes through the existing `get_repo`, producing a tier-0 `repos` row; staged rows become `snapshots` through the new `repo_id`. `RepoGone` (404, 451) marks the name gone and drops its rows. | names without a `repo_id` |
| 3 promote | Applies the tier rules (section 4) over `snapshots`. | pure SQL |
| 4 enrich | Tier 1 only: README, image, chunks and embeddings through the existing `process` and `_index` path. | `readme_sha` null or stale `sig` |
| 5 index | Every repository still without chunks (tier 0: its single `meta` chunk), embedded in batches of 64 repositories (not one call per repository). | `sig` null |

Rules:

- **Lenient and strict stay apart.** `parse_trending` takes a `period`; the gain regex accepts `stars today`, `this week` and `this month`. The backfill logs a bad archived page and continues (history is best effort). The live sync keeps its strict mode and still stops on any surprise.
- **Politeness.** Wayback requests run at about one per one to two seconds, with backoff on 429 and 503 (about 25 minutes for 750 pages). A new `ghkb/wayback.py` holds the client; it uses `httpx` with gzip decoding.
- **Rate limit.** A GitHub 403 or 429 with `x-ratelimit-remaining: 0` ends the run with the existing `rate_limited` state and the reset time; the next run resumes.
- **Idempotent.** Every stage is driven by database state, so a rerun does only what is missing. `python backfill.py --dry-run` prints the CDX day count and what each stage would do, and writes nothing. `--limit N` processes N days (for a first small run).
- **Status.** `status.json` gains the stage names above and `done` and `total` for the current stage; the pill shows them.

Known limits: about 17 days have no snapshot; some pages are partial; the daily gain depends on when the page was captured; nothing before 2024-09 is tried. After the backfill the live sync still writes one weekly snapshot per run, so daily history ends where the backfill ended.

## 6. API and retrieval

### API

- `GET /api/repos?limit=60&offset=0&q=&lang=&tier=&since=&until=&sort=` returns `{total, items}`. `limit` is capped at 200; until the viewer pages (plan 2), a request without `limit` still returns the whole list in the old shape. Sorts: daily or weekly gain, days trended, best rank, newest first seen, most stars, name. An unknown sort, a bad date or a non-numeric `limit` or `offset` is refused (HTTP 422, FastAPI's validation answer).
- `since` and `until` filter on snapshot days, so "what trended in March 2025" is a SQL query, not a vector search.
- `q` matches `full_name`, description and topics with `LIKE`, plus README text through the existing FTS path (`fts_query`, `search_fts`, top 200 chunks mapped to repository ids).
- `GET /api/facets` returns languages with counts and the first and last snapshot day. It replaces the language list the page used to build from the full list.
- The list card drops `readme_head`. The detail endpoint still returns README sections. The History table is capped at the latest 120 rows with a way to show all.
- `GET /api/search` and `POST /api/ask` (and its stream) take optional `since`, `until` and `lang`.

### Retrieval

- A filter resolves the allowed repository ids in SQL. Dense search asks Chroma for 25 times the candidates, drops other repositories (a `where ... $in` over thousands of ids is not safe), and widens the fetch fourfold while too few chunks survive (measured: a filter keeping 1% of 5,000 chunks returned 8 of 40 before this, 40 of 40 after); FTS restricts `chunks` through `json_each`. With no filter the behaviour is unchanged.
- Source lines in the prompt and the citation chip add "first trended <day>" and the number of days trended.
- `eval/questions.json` grows from 10 to about 30 questions, including tier-0 repositories and time-scoped questions. The bar is at least 80% hit@5, run after the backfill and used to tune the tier thresholds.
- `PER_REPO`, `TOP_K`, `CANDIDATES` and the hybrid fusion are unchanged unless the retrieval check shows a need.

## 7. Viewer

- The grid loads 60 at a time ("Load more"); filters, sort and search call the API, debounced.
- The type buttons become `All | This week | Earlier` as before; sorts and the new date-range filter use the API values from section 6.
- A tier-0 card shows the letter avatar and "no README indexed". The pill shows backfill stage and `done/total`.
- The dialog's tabs are Overview and History (keys 1 and 2); the README is the left pane (see `2026-10-15-ghkb-readme-view-design.md`).
- The unit-tested pure helpers in the `kb-logic` block stay; the data and search half of the page is rewritten. No `innerHTML` for repository text, as before.
- **As built.** The grid is a list of the pages loaded so far (`LIST`), `PAGE = 60`, with a "Show more" button that becomes "Try again" after a failed request; a newer request always wins over an older one, and typing waits 250 ms. "Best match" is not a sort (the API has no relevance order; meaning-based search is the Ask page). The quick filters count back from the last snapshot day in `/api/facets`: `This week` is the 7 days up to it, `Earlier` is everything before those 7 days (a repository that trended in both is under both), and the From and To boxes set a custom range. A search hit that the card's name and description do not show appears on the card as the matching topics, or as "README: matches your search". An empty result offers only "Clear search and filters". The footer shows the snapshot range. A card shows `+N this week` for a weekly list and `+N in a day` for a daily one, and "no README indexed" for tier 0. The dialog's History tab shows the latest 120 snapshots with "Show all N". `/api/repos` always pages (default 60) and cards carry no README excerpt.

## 8. Testing

All without network; the 80% coverage rule holds.

- Parser: daily markup (`stars today`), lenient and strict modes, a saved archived page from 2024-10 as a fixture.
- Wayback client: CDX parsing and 429/503 backoff with `httpx.MockTransport`.
- Backfill: each stage resumes after a failure at any point; gone names are dropped; a second run changes nothing; token required.
- Tier promotion: every threshold edge; no demotion.
- Migration: v1 to v2 keeps repositories, chunks and snapshots; the `.bak` copy exists; a failed migration leaves v1 intact.
- API: paging, each filter and sort, `facets`, invalid parameters refused.
- Retrieval: a filtered search equals filtering the unfiltered result by hand.
- Viewer logic: paging and debounce helpers in the `node --test` file.
- Integration: a small fake-Wayback backfill into a temporary directory with the hash embedder, then `/api/repos` and `/api/search`.

## 9. Rollout

1. Migration, schema v2 and API paging first. They are useful on today's 10 repositories and are checked in the live viewer. A short spike answers the Chroma question below.
2. Parser changes and the Wayback client; run the backfill with `--limit 30`.
3. The full backfill once, overnight; then the retrieval check and tier tuning.
4. `python retrieval_check.py --live` measures the stored index without re-embedding it (the normal mode re-embeds everything).

## 10. Open questions and risks

1. **Chroma across processes (verified 2026-10-14).** A running server does not see vectors another process wrote: with the server's `Store` open, a second process added a repository and its chunk; the server's dense search still returned only the old vector while its keyword search (SQLite) already found the new chunk. So the server must be restarted after a backfill (and after a weekly sync), and should be stopped while a backfill runs so a question never gets dense and keyword results that disagree. A reload endpoint is a later option.
2. The share of repositories that reach tier 1 is an estimate; the thresholds are tuned after the crawl.
3. Archived pages from other months may differ from the three sampled; the lenient parser skips what it cannot read, and the `bad` count in `backfill_days` shows how much was lost.
4. Wayback's request limits are not documented; the delay and backoff are starting values.
5. Amends the first spec: its non-goal "backfilling history from before the first sync" no longer holds, and its section 6.7 capacity numbers are superseded by section 2 above.
