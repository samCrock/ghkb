<h1 align="center"><img src="assets/social-preview.png" alt="ghkb: a local library of GitHub's trending repositories" width="100%"></h1>

**ghkb (GitHub knowledge base) is a searchable record of the repositories that trend on GitHub.** It keeps every one it sees, with its description, README, card image and rank history, and indexes them by meaning, so you can find a repository by describing what it does, without knowing its name.

- **Tracks** GitHub's trending page, plus fast-rising new repositories the page leaves out. It only grows when a sync runs, so schedule one (see [Keep it current](#keep-it-current)).
- **Searches** by meaning and by keyword, across languages (the embedding model is multilingual).
- **Answers** questions in a chat, citing the repository and README section each claim comes from, with a preview card per repository.
- **Plugs into agents** through an MCP server and a ready-made skill, so Claude Code and others can search the same data.

Everything runs on your machine: the server listens on `127.0.0.1` only, embeddings run on the CPU, and the only outside requests are the ones that read GitHub and the Wayback Machine.

## Quick start

You need Python 3.12+, about 465 MB of disk for the embedding model (downloaded on first use), and, only for the chat, a language model to write the answers, local or hosted (see [Choosing the answer model](#choosing-the-answer-model)). Search, the map and the agent tools need none. A GitHub token is strongly recommended (see [Rate limits](#rate-limits)).

```powershell
python -m venv .venv-kb
.venv-kb\Scripts\python -m pip install -r requirements-kb.txt
.venv-kb\Scripts\python sync.py      # first fill of the knowledge base
.venv-kb\Scripts\python server.py    # then open http://127.0.0.1:8765
```

On Linux or macOS the interpreter is `.venv-kb/bin/python`. The project was developed on Windows; the two helper scripts in `scripts/` are PowerShell. The token is read from `GITHUB_TOKEN`, else from `gh auth token`, else the sync runs anonymously.

### Keep it current

ghkb does not schedule itself: the knowledge base only grows when `sync.py` runs, and the history of what trended when is only as complete as the syncs and backfills that ran. Run it on a schedule. `scripts/daily-sync.ps1` does `sync.py` and then `backfill.py` (newly archived daily pages) and is meant for a daily Windows scheduled task; on Linux or macOS, run the same two commands from cron. You can also press **Sync now** in the viewer.

### Choosing the answer model

Only the **Ask** chat writes text; it needs a model. Without one, a question still returns the matching repositories. Pick a backend when you start the server:

- **Any OpenAI-compatible endpoint**: Ollama, LM Studio, llama.cpp, OpenAI, OpenRouter and so on. Set `GHKB_LLM_URL`.
- **The `claude` CLI**: used when `GHKB_LLM_URL` is not set and the CLI is on your `PATH`. Models: Haiku, Sonnet, Opus.

```powershell
$env:GHKB_LLM_URL = "http://localhost:11434/v1"   # base URL; /chat/completions is added
$env:GHKB_LLM_MODELS = "llama3.2,qwen3"           # comma-separated; the first is the default
$env:GHKB_LLM_KEY = "..."                         # only if the endpoint needs one
.venv-kb\Scripts\python server.py
```

The chat page lists those models and says who receives your questions (the endpoint's host, or Anthropic through the CLI). With a local endpoint nothing leaves your machine.

## Using it

**The viewer** at `http://127.0.0.1:8765` has three pages, all in the navbar:

- **Ask**: a chat over your saved repositories. Answers cite their sources and show a preview card for each repository they mention.
- **Repositories**: a searchable grid of cards; open one for its README and rank history.
- **Map**: every repository as a dot, placed so similar ones sit close together, coloured by language and sized by recent star gain.

The sync pill in the navbar shows how fresh the data is, and **Sync now** runs a sync without a terminal.

**The command line**, run with the venv's Python:

| Command | What it does |
| --- | --- |
| `python sync.py [--dry-run]` | Reads the weekly trending page and adds or refreshes each repository. `--dry-run` writes nothing. |
| `python backfill.py [--since YYYY-MM-DD] [--limit N]` | Fills in history from archived trending pages (Wayback Machine). Needs a token. Stop the server while it runs. |
| `python server.py [--port 8765]` | Starts the viewer, the JSON API and the MCP server. |
| `python kb.py search "<question>" [-k 8]` | Prints the ranked passages for a question. |
| `python kb.py ingest [--force]` | Re-embeds repositories whose chunks changed (after a model or chunker change). |

`sync.py` and `backfill.py` share a lock, write `status.json` and append to `sync.log`. Exit codes: `0` ok, `1` failed, `2` trending page unreadable, `3` another run is active, `4` GitHub rate limit.

**Agents.** The server mounts four read-only tools at `http://127.0.0.1:8765/mcp` (streamable HTTP), which any MCP client can use. For example, in Claude Code:

```powershell
claude mcp add --transport http ghkb http://127.0.0.1:8765/mcp
```

| Tool | Use |
| --- | --- |
| `kb_search` | Search by meaning plus keyword, with optional `since`, `until` and `lang` filters. |
| `kb_get_repo` | One repository in full: README by section and trend history. |
| `kb_list_repos` | A page of repositories, sorted by `gain`, `days`, `rank`, `new`, `stars` or `name`. |
| `kb_status` | How fresh the data is. |

`skills/ghkb/` is a skill that teaches an agent to use these tools well (routing, freshness note, no guessing). It installs into Claude Code, Codex, Cursor and Gemini CLI; see [INSTALL.md](INSTALL.md). In Claude Code:

```
/plugin marketplace add samCrock/ghkb
/plugin install ghkb@ghkb
```

## How it works

1. `sync.py` reads GitHub's weekly trending page and calls the GitHub API for details and READMEs. It also searches for repositories created in the last 14 days with a large star gain (150 in a day or 500 in a week) that the page misses, after dropping likely star farms. The thresholds are in `ghkb/config.py`.
2. READMEs are split at headings into chunks of at most 1500 characters and embedded with `intfloat/multilingual-e5-small` through its ONNX export (no torch).
3. Vectors go in Chroma and text in SQLite with a keyword index, under `kb/` (git-ignored). Search runs both and fuses the results.
4. Card images are fetched only from GitHub's own hosts, checked by type and size, and saved under `images/` (git-ignored).
5. The map comes from `GET /api/map`: each repository's vector is reduced and laid out in 2D, then clustered. It is computed on first request and cached until the data changes.

## Good to know

- **Unofficial scrape.** GitHub has no API for the trending page, so `ghkb/trending.py` parses its HTML. If the markup changes, the sync stops with exit code `2` and writes nothing until the parser is updated. `backfill.py` fetches one archived page every 1.5 seconds. Use both politely and check GitHub's and the Internet Archive's terms before running them at scale.
### Rate limits

Anonymous GitHub API access allows 60 requests an hour, which a sync exceeds. Use a token (`GITHUB_TOKEN` or `gh auth token`); public data needs no special scopes. Each discovery candidate costs one extra star-history request. On a rate limit the run stops cleanly with exit code `4`, and the next run picks up what is missing.

### Security

- The server binds to `127.0.0.1`, checks `Host` and `Origin`, and refuses UNC paths.
- README and description text is other people's content: tool results are marked as data, README HTML is rendered through a sanitizing tree builder, and `/api/ask` gives the answer model no tools: the `claude` CLI runs with every tool removed and that isolation is checked at run time, and an HTTP endpoint is only ever sent text.

## Development

```powershell
.venv-kb\Scripts\python -m pip install pytest ruff==0.15.21
.venv-kb\Scripts\python -m pytest
.venv-kb\Scripts\python -m ruff check .
npm test
```

`npm test` needs Node and covers the viewer's logic. Two live tests are skipped unless `GHKB_LIVE_TESTS=1`: one downloads the model, the other parses the real trending page. Contributor notes: [CONTRIBUTING.md](CONTRIBUTING.md), [AGENTS.md](AGENTS.md).
