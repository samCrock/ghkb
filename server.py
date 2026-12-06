"""Local knowledge-base server: the viewer, sync status, search and ask, and the MCP at /mcp, on http://127.0.0.1:8765 (this machine only).

usage: .venv-kb/Scripts/python server.py [--port 8765] [--model intfloat/multilingual-e5-small] [--dir kb]
Needs the KB venv (requirements-kb.txt). /api/ask needs an answer model: the `claude` CLI, or any OpenAI-compatible endpoint
(set GHKB_LLM_URL and GHKB_LLM_MODELS, optionally GHKB_LLM_KEY); without one the chat returns the matching repositories. The host is not an option: the server never
listens beyond this machine.
"""
import argparse
import os
import sys
from urllib.parse import urlparse

from ghkb.api import create_app
from ghkb.claude_cli import Isolation, ask_claude
from ghkb.config import ASK_MODELS, ASK_PROVIDER, EMBED_MODEL, HOST, KB_DIR, PORT, ROOT
from ghkb.embed import Embedder
from ghkb.llm_http import make_backend
from ghkb.store import Store


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--model", default=EMBED_MODEL)
    ap.add_argument("--dir", default=str(KB_DIR))
    return ap


def backend(env):
    """The answer model, as create_app's (ask, isolation, web, models, provider) arguments. GHKB_LLM_URL selects any OpenAI-compatible
    endpoint; without it the claude CLI is used."""
    url = env.get("GHKB_LLM_URL")
    if not url:
        return ask_claude, Isolation(), None, ASK_MODELS, ASK_PROVIDER
    models = [m.strip() for m in env.get("GHKB_LLM_MODELS", env.get("GHKB_LLM_MODEL", "")).split(",") if m.strip()]
    if not models:
        raise SystemExit("GHKB_LLM_URL is set but GHKB_LLM_MODELS (comma-separated model names) is not")
    return make_backend(url, models, env.get("GHKB_LLM_KEY")), (lambda: []), None, models, urlparse(url).netloc


def build(argv=None):
    args = parser().parse_args(argv)
    embedder = Embedder(args.model)
    store = Store(args.dir, embedder.model_name, shared=True)  # one connection for the worker threads; the app serialises access
    return create_app(ROOT, store, embedder, *backend(os.environ)), args.port, embedder


def main(argv=None):
    import asyncio
    import uvicorn  # imported late: only the server needs it

    app, port, embedder = build(argv)
    embedder.embed_query("warm up")  # load the model now, not on the first question
    print(f"knowledge base on http://{HOST}:{port}", flush=True)
    # Windows' default proactor loop closes the listening socket for good when one AcceptEx fails (WinError 64: a client
    # dropped mid-connect), leaving a live process nobody can reach. The selector loop does not do that.
    srv = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="warning"))
    asyncio.run(srv.serve(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
