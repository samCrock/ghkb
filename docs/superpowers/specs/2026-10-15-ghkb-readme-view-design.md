# ghkb: the README, rendered, on the left of the repository dialog — design

Status: draft for review. Date: 2026-10-15. Extends `2026-10-13-ghkb-design.md` (section 8, the detail dialog; section 2, non-goals) and `2026-10-14-ghkb-scale-backfill-design.md` (section 7, the viewer).

## 1. Goal

Opening a card shows the repository's README on the left of the dialog, rendered the way a reader expects (headings, lists, tables, code, links, collapsible sections, GitHub-hosted images), instead of the repository image. The right panel keeps Overview and History; the README tab goes, because the README is now the left pane.

A good outcome means:

- A README looks like a README: no raw `<p align="center">`, no `![badge](…)` text, no `|---|` table rows.
- Opening a repository makes the browser talk to this server only. Images come through the server, from GitHub's own hosts.
- Nothing in a README can run code, load a third-party resource, or change the page around it.
- A repository without a stored README (tier 0) still opens cleanly and says why.
- `#owner/name&s=3` (a cited README section) still lands the reader at that section.

## 2. Non-goals

Editing; syntax highlighting; maths and diagrams (`$…$`, mermaid); emoji shortcodes (`:smile:`), footnotes and task-list checkboxes; linking bare URLs that are not written as links (`linkify-it-py` is not installed); highlighting search words inside the rendered README (the old README tab did; the grid still highlights card text); fetching a README that is not stored; images from hosts other than GitHub's; SVG images; refreshing a README while the dialog is open.

## 3. Evidence (measured on the stored data, 2026-10-15)

| | Result |
|---|---|
| Stored READMEs | 1,421 tier-1 repositories, raw text, 29.3 MB, median 11,367 characters, 15 at the 200,000-character cap. Tier-0 repositories (879) have none. |
| Raw HTML in READMEs | 1,094 of 1,421 (77%) use tags such as `<p>`, `<div>`, `<img>`, `<a>`; 313 use `<details>`; about half have Markdown tables |
| Image references | 21,694: 55% on other hosts (mostly `shields.io` badges), 21% relative paths, 15% GitHub image hosts, 5% `github.com` attachment or raw links, 3% other `github.com` paths |
| What the proxy can serve | 9,053 references (42%) pass the host rules; 15% of those are SVG by extension and are refused, so about 36% of all references were expected to end up as pictures. Measured on the built renderer over all 2,300 READMEs: 24% (8,377 of 34,509; the gap to the estimate was not investigated) |
| Per README | servable images: median 2, 90th percentile 11, maximum 656; 20 READMEs have more than 60 |
| Reusable code | `ghkb/images.py` already has the host allowlist (`host_allowed`), relative-path resolution (`resolve`), a bounded image-reference regex (`IMG_REF`), per-hop redirect checks, a size cap and type sniffing (`fetch_image`) |

Two of its rules do not fit README images: `fetch_image` refuses files under 3,000 bytes (badges and avatars are smaller), and `ALLOWED_HOSTS` lacks `avatars.githubusercontent.com` (2,308 references). Section 6 gives the README variant.

## 4. Architecture

```
dialog opens -> GET /api/repos/{owner}/{name}/readme   -> {blocks: [node, ...]}      (sanitized tree, never HTML)
             -> <img src="/api/repos/{owner}/{name}/readme-image/{n}">              (only for images the tree numbered)
                    server: derive the nth allowed URL from the stored README -> fetch (GitHub hosts only) -> cache -> serve
```

The detail endpoint `GET /api/repos/{owner}/{name}` is unchanged (its `sections` still feed the copy button and the section links).

### 4.1 `GET /api/repos/{owner}/{name}/readme`

Returns `{"blocks": [...], "truncated": bool}` built from `repos.readme` (raw, stored, capped at 200 KB at sync time). A repository with no stored README (`readme` empty or null) returns `{"blocks": [], "reason": "not-indexed"}` for tier 0 and `"none"` for a tier-1 repository whose README is empty; an unknown repository is 404. The parsed tree is cached in memory by `(repo_id, readme_sha)` (a small LRU, 64 entries), so a second open costs nothing.

### 4.2 The node tree

A node is a string (text) or `{"t": tag, "a": {attributes}, "c": [children]}`. Tags: `p div span br hr h1 h2 h3 h4 h5 h6 a img ul ol li blockquote pre code table thead tbody tr th td details summary em strong del kbd sup sub`. Attributes are checked per tag: `a`: `href`; `img`: `alt`, `title`, `n` (the image number, below); `ol`: `start`; `th`/`td`: `colspan`, `rowspan`, `align`; `p`/`div`/`h1`…`h6`/`td`/`th`: `align` (`left`, `center`, `right`); `details`: `open`. Every other attribute is dropped (`style`, `class`, `id`, `on*`, `width`, `height`).

### 4.3 How a README becomes a tree

One stack machine builds the tree from two sources, so Markdown and HTML can nest in each other:

1. `markdown-it-py` (CommonMark, `html` enabled, plus tables and strikethrough) turns the Markdown into tokens.
2. A `html.parser.HTMLParser` subclass turns the text of `html_block` and `html_inline` tokens into start-tag, end-tag and text events.
3. Both feed the same stack. A start tag of an allowed container pushes; an end tag pops back to the nearest matching open tag (a stray end tag is ignored); tags still open at the end are closed. This matters because CommonMark ends an HTML block at a blank line, so `<details>` and its `</details>` usually arrive in different tokens with Markdown between them.

Rules that keep it safe and bounded:

- Disallowed tags are dropped but their text children are kept, except `script`, `style`, `svg`, `math`, `iframe`, `object`, `embed`, `form`, `textarea`, `template`, `noscript`, `title`, `head`, whose whole content is dropped. Comments, doctype, CDATA and processing instructions are ignored.
- Links: `href` is kept only for `http`, `https`, `mailto` and `#fragment` (after trimming whitespace and control characters and decoding entities, so `jav&#x0A;ascript:` cannot pass). A relative link resolves to `https://github.com/<owner>/<repo>/blob/<branch>/<path relative to the README directory>`, and a path that climbs out of the repository is dropped (the link becomes plain text).
- Depth is capped at 40 (deeper nodes are hoisted), the tree at 20,000 nodes and the text of one node at 100,000 characters; past a cap the rest is dropped and `truncated` is true.
- Parsing must be linear in the input: no unbounded regexes over README text (a hostile 200 KB README is a test case).

### 4.4 Images

While building the tree, each `img` (Markdown `![]()` and `<img>`) is resolved with `images.resolve`. If the result passes the README host rules (section 6), is not SVG, and fewer than 60 images have been numbered, the node gets `n` = its position among numbered images (0, 1, 2, … in document order). Otherwise it has no `n`, and the page shows its `alt` text (or a small placeholder when `alt` is empty). The page never receives an image URL.

## 5. The image endpoint

`GET /api/repos/{owner}/{name}/readme-image/{n}` takes only a number. The server re-derives the nth numbered URL by running the same tree builder on the stored README (cached), so a client cannot name what gets fetched. Then:

1. If `images/readme/<repo_id>-<sha1(url)[:12]>.<ext>` exists, serve it.
2. Otherwise fetch it with the checks below, write it atomically (temp file and rename; the name comes from the hash, never from the URL), and serve it. A fetch that fails is remembered in memory for the life of the process (so a broken image is not retried on every scroll) and answers 404.
3. The response carries `Content-Type` from the sniffed type, `X-Content-Type-Options: nosniff` and `Cache-Control: max-age=86400`; the global `Cross-Origin-Resource-Policy: same-origin` still applies.

## 6. README host rules

Based on `images.host_allowed` and `images.fetch_image`, with these changes for README images only (the card-image rules do not change):

- Hosts: `raw.githubusercontent.com`, `user-images.githubusercontent.com`, `private-user-images.githubusercontent.com`, `camo.githubusercontent.com`, `avatars.githubusercontent.com`, the `github-production-user-asset-*.s3.amazonaws.com` host, and `github.com` for `/user-attachments/` and for `/<owner>/<repo>/raw/…` and `/<owner>/<repo>/blob/…?raw=true` first hops (they redirect to `raw.githubusercontent.com`; every hop is checked again).
- https only, no credentials, default port, at most 3 redirects, at most 5 MB, the first bytes must be PNG, JPEG, GIF or WebP.
- Minimum size 100 bytes (not 3,000): badges, icons and avatars are small.
- SVG is refused. A served SVG could run script if opened directly from this origin; 15% of servable references are SVG, so they show their alt text.
- At most 4 fetches in flight at once, and no lock on the store while fetching.

## 7. The viewer

- The dialog's left stage becomes the README page: a scrollable column (`max-width: 68ch`, like the existing prose) built from the tree with `h()`. Each tag maps to one fixed element name through a table in the page; unknown tags cannot occur, and no HTML string is ever parsed in the browser. The only `innerHTML` stays the icon template.
- Links open in a new tab with `rel="noopener noreferrer"`. Images are `<img loading="lazy" decoding="async">` with `src` set to the image endpoint and `alt` kept; a failed image falls back to its alt text. Tables and code blocks scroll sideways inside the page; `details` is styled like the rest.
- Headings get ids from a slug of their text. `#owner/name&s=3` looks up chunk 3's heading in the detail endpoint's `sections`, finds the heading with the same text in the tree and scrolls to it; if it cannot match, the README opens at the top.
- Right panel: Overview and History. The keys `1` and `2` switch tabs, `t` moves focus into the README, `c` copies the README text, and the copy button moves to the README's header.
- States: "Loading…", an error line with a retry, and for a tier-0 repository the old image or letter placeholder with "The README is not indexed: this repository only trended briefly."
- Narrow screens (up to 860 px): the dialog stacks, the README takes the upper half and the panel the lower half.
- Footer text: viewing a README fetches its GitHub-hosted images through this computer's server.

## 8. Testing

- **Renderer (pytest, no network):** CommonMark basics; tables; strikethrough; each allowed tag; `<details>` with Markdown inside it and the tags in different tokens; unbalanced and stray tags; the depth, node and text caps and `truncated`; `javascript:`, `data:`, `vbscript:`, entity and control-character tricks in `href`; `script`, `style`, `svg`, `iframe` content dropped; `on*` and `style` attributes dropped; relative link and image resolution including `..` escapes; image numbering, the cap of 60, SVG and off-allowlist hosts without `n`; a hostile 200 KB README parses within a time bound; the output is deterministic.
- **Endpoints (pytest, `httpx.MockTransport`):** 404, tier-0 and empty-README answers; the tree cache; the nth image comes from the README and a client-supplied URL is impossible; allowlist and redirect hops; size, type and minimum-size checks; atomic cache write and reuse; a failed fetch answers 404 and is not retried; concurrent requests for one image fetch it once.
- **Viewer (node):** static checks (no new `innerHTML`, the tag-to-element table has only the allowed tags), and the pure helpers for slugs and section lookup.
- **Real-data sweep (one-off, not in the suite):** render all stored READMEs: no exception, a time total, the count of truncated ones, and the share of images numbered. Measured on the built renderer, 2026-10-15: 2,300 READMEs in 22 s, 0 failures, worst 0.17 s, 0 truncated, 0 tags, attributes or links outside the allowlists; 8,377 of 34,509 image references (24%) numbered; tree JSON median 14 KB, p90 60 KB, max 811 KB.
- **Browser (the real store):** four READMEs that stress different things (an HTML-heavy centred header with badges, a long table, nested `<details>`, a very long one), the section link from a citation, a tier-0 repository, dark and light themes, a 375 px viewport.

## 9. Order of work

1. The renderer module and its tests.
2. The two endpoints, the README host rules and their tests.
3. The viewer: left pane, right panel tabs, shortcuts, styles, states.
4. The real-data sweep, the browser pass, and the spec amendments in section 11.

As built: `drawPanel` redraws the right panel alone, so the README keeps its scroll position when a tab changes or the history grows; README heading ids carry an `rd-` prefix so they cannot collide with the page's own ids; the image cache (`ReadmeImages`) is built on the first image request, not when the app is created.

## 10. Risks and open questions

1. **Fidelity.** Without emoji, task lists, footnotes and linkified bare URLs, some READMEs will differ slightly from GitHub's page. Acceptable for a reading view; each is a later addition.
2. **SVG and badge hosts.** About 76% of image references end up as alt text (measured: 24% are numbered) (badges on other hosts, SVG, over the cap). If that looks wrong in practice, SVG could be served with a `Content-Security-Policy: sandbox` header, and a badge host could be added to the list (with private-address blocking, the known gap in the first spec).
3. **New dependency.** `markdown-it-py==3.0.0` and `mdurl==0.1.2` are pinned in `requirements-kb.txt`.
4. **New outbound traffic at view time.** Until now only sync contacted GitHub. Opening a README now makes the server fetch its images, once each, from GitHub's hosts.
5. **Disk.** `images/readme/` grows with use (lazy, one file per image). It is a cache and can be deleted at any time.
6. **Section links** depend on matching heading text; READMEs with duplicate or HTML-built headings may land at the top.

## 11. Amendments to earlier specs

- First spec, section 2 (non-goals): "rendering README Markdown or HTML" no longer holds.
- First spec, section 8 (viewer): the detail dialog's README tab is gone; the README is the left pane. "viewing makes no third-party request" becomes: the browser contacts only this server, and the server contacts GitHub's own image hosts, once per image, when a README is opened.
- Scale spec, section 7: the dialog keeps tabs Overview and History, with keys 1 and 2.
