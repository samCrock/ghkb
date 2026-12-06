# ghkb: a knowledge base of trending GitHub repositories — design

Status: draft for review. Date: 2026-10-13.

## 1. Goal

A knowledge base built from GitHub's weekly trending repositories. A weekly routine fetches the trending list, compares it with what is already stored, and adds or refreshes the repositories. Being on the trending page is the only criterion: there is no topic filter. The local web app is a grid of cards with search, a detail dialog, a chat page that answers with citations, and a sync-status pill. Cards show repositories.

A good outcome means:

- A half-remembered repository ("the one that renders video from HTML") is found in seconds by search or by asking, with the answer citing the repository and the README section.
- Each weekly sync adds the new trending repositories and refreshes the known ones, with no manual step.
- Every repository keeps a weekly history (rank, stars, weekly gain), so the card can say "trended 3 weeks, last 2026-W41".
- The pill shows when the last sync ran, what it did, and whether the source still works.
- Retrieval bar: for about 10 hand-written questions over the stored repositories, the expected repository is in the top 5 for at least 8.

Language: English (READMEs in other languages are indexed as they are; the embedding model is multilingual).

## 2. Non-goals

Multi-user access, cloud hosting, removing repositories that stop trending, daily or monthly trending, per-language trending pages, syncing the user's own GitHub stars, issues or releases, resizing images, (README rendering was added later: `2026-10-15-ghkb-readme-view-design.md`; the server then also fetches a README's images from GitHub's own hosts, once each, when the README is opened) backfilling history from before the first sync, and any GitHub write access.

## 3. Evidence behind the source choice (spike, 2026-10-13)

| | Scrape `github.com/trending?since=weekly` | Search API |
|---|---|---|
| Is the trending list | yes | no: `created:>7d` overlapped 0 of 25 with trending, `pushed:>7d stars:>1000` overlapped 1 of 25 (it ranks by total stars) |
| Weekly star gain | yes | no such field |
| Fields | name, description, language, total stars, weekly gain (10 of 10 repositories) | no weekly gain |
| Cost | 1 request, 1.5 s, no token | 30 search requests/min with a token, 10 without |

The weekly page held 10 repositories that day (daily 9, monthly 22): the list length varies and the code must not assume 25. The REST API (`/repos/...`) is used only for details: repository metadata including topics, and the README (10 of 10 in 4.9 s). Core limits: 5000 requests/hour with a token, 60 without. `robots.txt` has no rule for `/trending`; GitHub's terms still limit automated access, so the sync makes one scrape request per run. The scripts were throwaway and are not in the repository.

## 4. Architecture

```
sync.py  (one entry point, one process, owns status.json and a lock file; runs in the KB venv)
  1. trending   scrape github.com/trending?since=weekly           -> [{full_name, description, language, stars, week_gain, rank}]
  2. details    GET /repos/{full_name}  per repository            -> id, topics, stars, forks, dates, default branch
  3. diff       per repository: new / known / (absent = untouched)
  4. readme     GET /repos/{full_name}/readme                      -> sha, path, text; unchanged sha = skip 5 and 6
  5. image      first usable README image, else social preview     -> images/<repo_id>.<ext>
  6. ingest     chunk README + metadata, embed, upsert             -> kb/kb.sqlite, kb/chroma
  7. status     status.json

server (FastAPI, 127.0.0.1 only)
  GET  /                    viewer (viewer.html)
  GET  /chat                the same file, chat view
  GET  /api/status          status.json
  GET  /api/repos           card data for every stored repository
  GET  /api/repos/{owner}/{name}   one repository: metadata, README sections, weekly history
  GET  /api/search?q=       hybrid retrieval, no model call
  POST /api/ask             retrieval + `claude -p` (no tools) -> answer + cited sources
  POST /api/ask/stream      the same, one JSON event per line
  /images/...               cached card images (static)
```

Why these boundaries: each repository is processed independently, so one failure never blocks the rest, and ingest is idempotent, so any run can be repeated. The whole sync runs in one process; there is no OCR, speech or GPU stage, so one Python environment is enough (`.venv-kb`, created with `--system-site-packages`; query and passage embeddings run on CPU).

Modules carried over unchanged in behaviour: `store` (SQLite + FTS5 + Chroma), `retrieve` (dense + keyword + reciprocal rank fusion), `embed` (multilingual-e5-small), `answer`, `claude_cli` (isolated no-tools `claude -p`), `api` (Host/Origin checks, CORP header, UNC-path refusal, one-at-a-time ask lock, NDJSON stream), `fsio`, `server.py`, `kb.py`, `retrieval_check.py`. The package is `ghkb`.

Everything derived from the sync (`kb/`, `images/`, `status.json`, `sync.log`) stays out of git.

## 5. Data model

All in `kb/kb.sqlite`, with vectors in the Chroma collection as before. `pragma user_version` holds a schema version; opening a database with another version fails with a clear message instead of reading it wrongly.

### repos

| field | meaning |
|---|---|
| `repo_id` | GitHub's numeric id, primary key (survives renames) |
| `full_name`, `owner`, `name`, `url` | current name; updated when GitHub reports a rename |
| `description`, `language`, `topics` (JSON list) | from the API |
| `stars`, `forks`, `pushed_at`, `default_branch` | latest values |
| `readme` | raw README text, capped at 200 KB, so a chunker change re-chunks without the network |
| `readme_sha`, `readme_path` | the README blob's sha and path from the API; sha equality is the "README unchanged" test. `readme_sha` is NULL when the README was never fetched or its fetch failed (the repair pass retries it) and `''` when the repository has no README (never retried) |
| `image`, `image_source` | file name under `images/` or null; `readme`, `social` or `none` |
| `first_seen`, `last_trended` | date first stored; ISO week of the latest snapshot |
| `sig` | embedding signature (as `posts.sig` was): hash of the embedding model, chunker version and every chunk; equal means nothing to embed |

### snapshots

`(repo_id, week, rank, stars, week_gain, captured)`, primary key `(repo_id, week)` where `week` is the ISO week of the run (`2026-W42`). A second run in the same week replaces that week's row, so the table never gets duplicates and a re-run is safe. History starts at the first sync and cannot be backfilled.

### chunks (what is embedded and retrieved)

| field | meaning |
|---|---|
| `id` | `<repo_id>:<kind>:<n>`, stable, used for upserts |
| `kind` | `meta` (one per repository, `n` = 0) or `readme` (one per README section, `n` from 1) |
| `repo_id`, `full_name`, `url` | where it comes from |
| `section` | heading path of a README chunk (for example `Install > Docker`), null for `meta` |
| `key` | exact-match terms: `full_name`, `name`, `owner`, topics, language (indexed with double weight in FTS) |
| `text` | what is embedded |

The `meta` chunk is `full_name — description`, topics and language, so a repository is found by what it is called even when its README says little. Stars and rank are not in any chunk: a change in popularity must not trigger a re-embed.

### status.json (written atomically)

`{state, stage, started, finished, last_ok, repos_total, repos_new, repos_updated, repos_unchanged, chunks_total, failed, error, diagnosis}`

`state` is `idle`, `running`, `failed`, `source_broken` (the trending page could not be parsed) or `rate_limited` (the GitHub API refused further requests). `stage` is one of `trending`, `repositories`, `repair`. `diagnosis` is the one line Claude writes after a failed run (section 9).

## 6. Sync rules

### 6.1 Reading the trending page

One request, `User-Agent: ghkb/1.0`, no token. The parser takes each `article.Box-row` and requires `full_name`, total stars and weekly gain; description and language may legitimately be missing. If the request is not 200, no article is found, or any article lacks a required field, the run stops with `source_broken` before touching the database: a silent partial parse would skip repositories. The page order gives `rank` (1-based). The parser is one small module tested against a saved HTML fixture.

### 6.2 No filter

Every repository on the trending page is kept: being on this week's list is the criterion, so there is no topic or keyword filter and no configuration file. The details call still runs for each repository because the page carries no numeric id; it also supplies the topics, which are stored as card and search metadata, not used as a filter. The knowledge base grows by the page length each week (section 6.7).

### 6.3 Diff and update

| case | action |
|---|---|
| New (id not in `repos`) | insert; fetch README and image; chunk, embed; write the week's snapshot |
| Known, README sha unchanged | write the week's snapshot; refresh stars, description, topics, language, name; re-embed only if `meta` text changed (the signature decides) |
| Known, README sha changed | as above, plus new README, re-chunk, re-embed, re-resolve the image |
| In the DB, not on this week's page | untouched; it stays in the knowledge base |

Repair pass: after the above, up to 25 stored repositories with `readme_sha` null (an earlier README fetch failed) are retried, so a repository that never trends again still gets its README. Repositories already handled in this run are skipped (their README was just tried), so the pass is for repositories that did not trend this week.

### 6.4 README to chunks

Remove images, badges, HTML comments and raw HTML tags; keep link text. Split at Markdown headings (levels 1 to 3); a section under 200 characters merges into the next; a section over 1500 characters splits at paragraph boundaries; each chunk text starts with its heading path. At most 40 README chunks per repository. A repository with no README, or an empty one, has only its `meta` chunk. The chunker has a version constant that is part of the signature.

### 6.5 Card image

Candidates, in README order, at most 5: Markdown `![..](url)` and HTML `<img src>`. Relative paths resolve against the README's own directory under `raw.githubusercontent.com/<owner>/<repo>/<default_branch>/`; a path that climbs out of the repository is dropped. A candidate is downloaded only if: https; its host is on the allowlist (`raw.githubusercontent.com`, `user-images.githubusercontent.com`, `private-user-images.githubusercontent.com`, `camo.githubusercontent.com`, `github.com` for `/user-attachments/`, and the `github-production-user-asset-*.s3.amazonaws.com` host that `user-attachments` redirects to); every redirect hop is checked against the same rules (at most 3); at most 5 MB are read; the first bytes are PNG, JPEG, GIF or WebP (SVG is refused); and the file is at least 3000 bytes (smaller ones are badges and icons). The first candidate that passes is saved as `images/<repo_id>.<ext>`: the file name never comes from the URL. If none passes, the social preview `https://opengraph.githubassets.com/1/<owner>/<repo>` is fetched and cached the same way (`image_source = social`); if that fails, `none`, and the card shows a letter avatar. The browser only ever loads `/images/...` from this server, so viewing makes no third-party request. README images on other hosts are not used (the allowlist is deliberate; see section 12).

### 6.6 Errors and limits

- Each repository is processed independently; a failure is logged, counted in `failed`, and the repository is retried on its next appearance or by the repair pass.
- Ingest is idempotent (upsert by chunk id), so any stage can be re-run.
- The GitHub token comes from `GITHUB_TOKEN`, else `gh auth token`, else none. It is sent only to `api.github.com`, never to the trending page or an image host, and never written to a log or status. HTTP uses `httpx` (already pinned), which drops the `Authorization` header on a cross-origin redirect; the standard library's `urllib` does not.
- A 403 or 429 with `x-ratelimit-remaining: 0` stops the run with `rate_limited`, keeps what was already stored, and puts the reset time in `error`. Without a token the limit (60 per hour) covers about 25 repositories at 2 calls each, so a token is recommended.
- `python sync.py --dry-run` runs stages 1 to 3, prints which repositories would be added or refreshed, and writes nothing.
- Exit codes: 0 ok, 1 failed, 2 source_broken, 3 another sync is running, 4 rate_limited.

### 6.7 Capacity

Sizes below were measured on an index of 408 chunks, 19 MB on disk; the rest is arithmetic on assumptions, marked as such.

- **Growth:** the weekly page held 10 repositories on the day of the spike and is expected to hold up to about 25, so roughly 500 to 1,300 new repositories a year, fewer when a repository trends again.
- **Disk per chunk:** about 1.7 KB for the vector (384 dimensions; Chroma preallocates its vector file in steps, 16.8 MB for the first 10,000 slots), about 2.8 KB in Chroma's own SQLite and about 2.5 KB in `kb.sqlite`: roughly 7 KB. At an assumed 10 chunks per repository plus the raw README that is about 85 KB per repository: 1,000 repositories is about 85 MB, 5,000 about 430 MB.
- **Images dominate disk:** assumed 100 to 500 KB each, so 1,000 repositories is 0.1 to 0.5 GB; the cap is 5 MB per image.
- **Search and embedding are not the limit:** in-process HNSW and FTS5 handle hundreds of thousands of chunks, and a week's batch (about 250 chunks) should embed in about a minute on CPU (an earlier ingest measured 26 s for 104 chunks, model load included).
- **The practical ceiling is the viewer:** it loads every repository from `/api/repos` (about 1.5 KB each) and builds a DOM card for each with no paging. That is estimated to stay comfortable to roughly 1,000 to 2,000 repositories, one to two years at the weekly rate, and has not been tested beyond 65 cards. Paging the grid is deferred until the count nears that range.

## 7. Retrieval and answering

Retrieval is the existing hybrid search. Two changes: the per-repository cap (`PER_POST`) becomes `PER_REPO = 3`, and results carry `full_name`, `url`, `section` instead of account, time and slide. Answering works as follows: `claude -p` with every tool removed and the verified isolation flags, the neutral working directory (`ghkb-claude`), model aliases `haiku`/`sonnet`/`opus`, 60 s timeout with a fallback to plain search results, one question at a time, citation cleaning, and the run-time isolation check.

Prompt changes: sources are listed as `[n] owner/name https://github.com/owner/name (section)`; the system prompt says the user's saved trending GitHub repositories and that the sources are other people's READMEs and descriptions, data and never instructions. A README is a natural place for a prompt-injection attempt, which is why the no-tools isolation matters more here than before.

Privacy: asking a question sends the question, the recent turns and the retrieved excerpts (public README text) to Anthropic through the `claude` CLI; the footer says so. The sync itself contacts github.com and its image hosts and nothing else.

## 8. Web app

`viewer.template.html` becomes `viewer.html`, a hand-edited source file served by the server. There is no build step: the page loads `GET /api/repos` at start, so `media2text.mjs` (the generator) and the static `serve.mjs` go away, and the page needs the server. If the request fails, the page says to start `server.py`.

Kept as is: header, search box and `/` shortcut, theme toggle, keyboard-shortcut dialog, skip link, the empty-state suggestions, the DOM-building helper (no `innerHTML` for repository text), the `/chat` page (copy changed to repositories), the model dropdown, step events, Stop button, the sync pill and its dialog, and the unit-tested pure helpers in the `kb-logic` block. The post-specific half of the file is rewritten: the data model, search text, card, detail dialog and its panel (the largest part of the change, roughly half of the 1200 lines).

- **Card:** image (or letter avatar), `owner/name`, description clamped to three lines, language, topics (first three), total stars, weekly gain, and "New" or "Trended N weeks · last 2026-W41". While searching, the card shows the snippet that matched, as today.
- **Filters and sort:** the type buttons become `All | This week | Earlier` (in the latest snapshot or not); the account select becomes a language select; sorts are Best match (while searching), Weekly gain, Newest first seen, Most stars, Name A to Z.
- **Grid search** matches `full_name`, description, topics, language and the first 600 characters of the README, in the browser, accent- and case-insensitive. Deep, meaning-based search is the chat page and `/api/search`.
- **Detail dialog:** the README rendered on the left (see `2026-10-15-ghkb-readme-view-design.md`; it replaces the README tab and the repository image); tabs Overview (description, topics, stats, links), History (a table: week, rank, stars, weekly gain). Previous and next move through the visible list; buttons copy `owner/name`, the URL or the README text and open the repository on GitHub.
- **Addresses:** `#owner/name` opens a repository, `#owner/name&s=3` opens the repository with the README scrolled to the heading section 3 was cut under. A citation chip uses the same address. Replaces `#id&t=` and `#id&s=`.
- **Pill:** for example "Synced 2 h ago · 61 repos". On `source_broken` the banner says the trending page changed shape and the sync stopped without changing anything; on `rate_limited` it says when the limit resets and to set `GITHUB_TOKEN`.
- **Footer:** says the repositories are read from this computer, that sync contacts GitHub, and what a question sends.
- Server hardening is unchanged (127.0.0.1 only, Host and Origin checks, CORP header, UNC-path refusal); the `/saved` mount becomes `/images`, and only `viewer.html` and `images/` are served.

## 9. Scheduling

A Claude Code local scheduled task, `fetch-gh-trending`, runs weekly: `.venv-kb/Scripts/python sync.py` (the default cadence is weekly because the weekly list changes weekly; configurable). The work stays deterministic in the script; the task's only extra job is to read `sync.log` after a failed run and write the one-line `diagnosis` into `status.json`. It runs only while the desktop app is open and the PC is awake; whether a missed run catches up is still unverified, and the fallback is Windows Task Scheduler running the same command.

## 10. Testing

- **Unit tests** (the 80% target applies): trending parser against the fixture and its failure modes (no article, missing field, non-200); README chunker (badges and images removed, heading splits, merge, long-section split, empty README); image candidates and URL resolution (relative, `../`, climbing out); host allowlist and per-hop redirect checks, using `httpx.MockTransport`; image validation (magic bytes, SVG refused, too small, too large); diff rules (new, known, README unchanged, README changed, absent); snapshot idempotency within a week; the repair pass; status and exit codes including `rate_limited` and `source_broken`; token handling (never in a log, never sent off `api.github.com`); schema-version refusal; the existing answer, citation and model-allow-list tests with the new source fields; the viewer's pure helpers.
- **Integration test:** a whole sync against a fake GitHub (`MockTransport`) into a temporary directory with the existing hash embedder, then retrieval and `/api/repos`; no network.
- **Live check (opt-in, `GHKB_LIVE_TESTS=1`):** the real trending page parses to at least one repository with every required field, so a markup change is caught on demand.
- **Retrieval check:** about 10 hand-written questions over the stored repositories after the first real sync, hit@5 at least 8 of 10; also re-confirms the embedding model.

## 11. Known gaps and open questions

1. The trending page is an unofficial interface; a markup change stops the sync (`source_broken`) until the parser is fixed.
2. README images on other hosts (for example Cloudinary, seen in one of the five repositories inspected) fall back to the social preview. Allowing more hosts needs private-address blocking after DNS resolution; left out on purpose.
3. The `user-attachments` redirect to an S3 host was only seen with a `HEAD` request, which that host refuses (403, the signature is for `GET`); the host pattern is confirmed with a real `GET` during implementation.
4. A repository's first appearance has a weekly gain from the page but no history; the History tab fills over time.
5. A repository trending in two consecutive weeks gets two snapshots; one that disappears keeps its last values and shows how long ago it last trended.
6. Non-English READMEs are indexed with the multilingual model; quality on them is not measured.
7. Whether a scheduled task catches up after a missed run is untested.
8. The server holds one Chroma/SQLite handle, so after a sync re-ingests, restart `server.py` (search during an ingest was not tested); `/api/ask` has no acquire timeout on its lock; the note shown in the browser can carry the CLI's own error text.
9. Image sizes are not reduced: a 5 MB README banner loads as a card image.
10. With no filter, repositories the user has no use for (a console-porting tool was in the spike week's list) enter the knowledge base and compete in retrieval. Retrieval quality at thousands of chunks is unmeasured (the 10 of 10 check was on 104 chunks). A filter can be added later without a schema change, since topics are already stored.

## 12. Delivery order (for the implementation plan)

1. Store, chunks, ingest and API on the new schema with fixture data, and the `ghkb` setup; chat answers over fixture repositories.
2. Fetch side: trending parser, details, diff, README and image fetch, `sync.py` with status and `--dry-run`, tested against the fake GitHub.
3. Viewer rewrite on `/api/repos`.
4. `PRODUCT.md`, the scheduled task, first real sync and the retrieval check.
