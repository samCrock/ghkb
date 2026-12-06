"""Paths, versions and every tuning constant (sections 5 to 7 of the design spec)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# the store: derived from other people's repositories, gitignored
KB_DIR = ROOT / "kb"          # kb/kb.sqlite and kb/chroma
IMAGES_DIR = ROOT / "images"  # cached card images, one file per repository
EMBED_MODEL = "intfloat/multilingual-e5-small"  # chosen on 104 chunks (hit@5 10/10, same as -base); re-checked in Plan B on real data

# retrieval
CANDIDATES = 40       # ranked candidates taken from each of the dense and the keyword search before fusion
RRF_K = 60            # reciprocal rank fusion constant
TOP_K = 8             # chunks returned
PER_REPO = 3          # at most this many of them from one repository
FILTER_OVERFETCH = 25  # with a filter the dense search asks for this many times the candidates, then drops what the filter excludes

# README chunking (spec 6.4)
CHUNKER_VERSION = 1   # bump when cleaning, splitting or the meta chunk changes: it is part of every signature, so repositories re-embed
CHUNK_MIN = 200       # a section shorter than this joins the next one
CHUNK_MAX = 1500      # a chunk is split above this
MAX_README_CHUNKS = 40
README_STORE_MAX = 200_000  # characters of README kept in the database
EXCERPT_CHARS = 600         # README characters the grid search sees

# card images (spec 6.5)
IMAGE_CANDIDATES = 5
IMAGE_REDIRECTS = 3
IMAGE_MAX_BYTES = 5_000_000
IMAGE_MIN_BYTES = 3000  # smaller files are badges and icons

REPAIR_MAX = 25  # stored repositories without a README retried per run

# discovery: new repositories GitHub's trending page leaves out (found by search, admitted by their star history)
DISCOVER_DAYS = 14        # created this many days ago or later
DISCOVER_MIN_STARS = 200  # with at least this many stars
DISCOVER_MAX_PAGES = 3    # search pages of 100 read per run (each candidate then costs one star history call)
DISCOVER_DAY_GAIN = 150   # stars on the better of the last two days that admit a repository (the daily list ends near 80)
DISCOVER_WEEK_GAIN = 500  # or stars over the last seven days
DISCOVER_MIN_FORKS = 0.01  # forks per star below which a repository is taken for a star farm (farms seen: 0 forks, 1-2 KB, no history)
DISCOVER_MIN_SIZE = 10     # KB of repository below which it is taken for a star farm

# backfill (spec 2026-10-14)
BACKFILL_DAYS = 730   # how far back the default crawl goes
WAYBACK_DELAY = 1.5   # s between archived pages
BACKFILL_BATCH = 64   # repositories embedded per call when they have no README
TIER_MIN_DAYS = 1     # days trended that make a repository tier 1; 1 = every repository gets its README (a meta-only one cannot answer "what is it")
TIER_MAX_RANK = 5     # best rank that makes a repository tier 1 (moot while TIER_MIN_DAYS is 1)

# server
HOST = "127.0.0.1"    # the server never listens anywhere else (server.py has no --host option)
PORT = 8765
ASK_MODELS = ("haiku", "sonnet", "opus")  # claude CLI aliases /api/ask accepts by default (the first is the default); nothing else reaches `claude --model`
ASK_PROVIDER = "Anthropic, through the claude CLI"  # who receives a question, shown on the chat page
ASK_TIMEOUT = 60      # s: the answer model gets this long, then the plain search results are returned instead
HISTORY_TURNS = 3     # earlier question/answer pairs sent along with a question
MAX_QUESTION = 500    # chars
MAX_TURN = 1500       # chars of one earlier question or answer that go into the prompt
SOURCE_CHARS = 1500   # chars of one source's text that go into the prompt
SEARCH_MAX = 20       # most results /api/search returns
PAGE_DEFAULT = 60     # repositories one /api/repos page returns unless asked for more
PAGE_MAX = 200        # most repositories one /api/repos page returns
MCP_LIST_DEFAULT = 20  # repositories one kb_list_repos call returns unless asked for more (agents read every item)
TEXT_MATCHES = 200    # README chunks the grid search maps to repositories
HISTORY_SHOWN = 120   # snapshots the detail endpoint returns unless asked for all
