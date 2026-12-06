"""The local HTTP API of the knowledge base: status, repositories, search, ask, and the viewer with its images.

Binds to 127.0.0.1 only (server.py) and refuses requests whose Host or Origin is not this machine: binding alone does not stop
a web page from reaching the server through a DNS-rebinding name, and the server can read other people's data and spend the
user's Claude usage. Only viewer.html and images/ are served; there are no auto-generated docs.
"""
import asyncio
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
from contextlib import aclosing, asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .answer import SYSTEM_PROMPT, build_prompt, clean_citations, retrieval_query
from .claude_cli import ClaudeError
from .config import ASK_MODELS, ASK_PROVIDER, HISTORY_TURNS, MAX_QUESTION, PAGE_DEFAULT, PAGE_MAX, SEARCH_MAX, TOP_K
from .github import web_client
from .llm_http import LLMError
from .mcp_tools import build_mcp
from .readme_images import MEDIA, ReadmeImages
from .readme_render import MAX_IMAGES, render_cached
from .service import KB

mimetypes.add_type("image/webp", ".webp")  # the system table may not know it (Windows)


class Turn(BaseModel):
    q: str = Field(max_length=MAX_QUESTION)
    a: str = Field(max_length=20000)


class AskBody(BaseModel):
    question: str = Field(max_length=MAX_QUESTION)
    model: str | None = Field(default=None, max_length=100)  # None: the backend's first model; the allow-list is checked in create_app
    history: list[Turn] = Field(default_factory=list, max_length=20)
    since: date | None = None
    until: date | None = None
    lang: str | None = Field(default=None, max_length=40)

    @field_validator("question")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("the question is empty")
        return v


def start_sync(root) -> None:
    """Run sync.py from `root` as a child of its own: no arguments, no shell, no console window, output discarded (sync.py writes
    sync.log and status.json itself). Detached, so it keeps running when this server restarts or the browser reloads."""
    kw = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen([sys.executable, str(Path(root) / "sync.py")], cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, **kw)


def _sync_busy(root) -> bool:
    from sync import Busy, locked  # sync.py sits next to server.py; imported here because it pulls in the whole sync pipeline

    try:
        with locked(Path(root) / "sync.lock"):  # the lock sync.py and backfill.py share: taken for a moment, then given back
            return False
    except Busy:
        return True


def _fallback(sources, note):
    return {"answer": None, "model": None, "sources": sources, "cited": [], "note": note}


def _card_ids(sources, cited):
    """The repositories to preview beside an answer: those it cites, in citation order; with no citation, every matching one."""
    repo_of = {s["n"]: s["repo_id"] for s in sources}
    picked = [repo_of[n] for n in cited if n in repo_of] or [s["repo_id"] for s in sources]
    return list(dict.fromkeys(picked))


def create_app(root, store, embedder, ask, isolation=lambda: [], web=None, models=ASK_MODELS, provider=ASK_PROVIDER) -> FastAPI:
    """ask(prompt, system, model) -> {"text", "model"}; isolation() -> problems (empty = the answer model has no tools); web: the client
    README images are fetched with; models: the allow-list (the first is the default); provider: who receives the question, shown to the user."""
    root = Path(root)
    models = list(models)
    kb = KB(root, store, embedder)
    images_lock, images_made = threading.Lock(), []  # the image cache is built on the first image request: an https client is not free, and most apps never need one

    def readme_images() -> ReadmeImages:
        with images_lock:
            if not images_made:
                images_made.append(ReadmeImages(web or web_client(), root / "images" / "readme"))
            return images_made[0]
    mcp = build_mcp(kb)  # one per app: a session manager can run once, and every test builds its own app

    @asynccontextmanager
    async def lifespan(_app):  # a mounted sub-app's own lifespan never runs
        async with mcp.session_manager.run():
            yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    ask_lock = threading.Lock()  # spec: asks are handled one at a time

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        path = request.scope["path"]
        if "\\" in path or ":" in path or "\x00" in path:  # %5C%5Chost%5Cshare would make StaticFiles open a UNC path (NTLM leak); %00 makes the OS call raise
            resp = JSONResponse({"detail": "Not Found"}, status_code=404)
        else:
            origin = request.headers.get("origin")
            if request.method not in ("GET", "HEAD") and origin and urlparse(origin).netloc != request.headers.get("host", ""):
                resp = JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
            else:
                resp = await call_next(request)
        resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"  # another site cannot load cached images as <img> to probe what is stored
        return resp

    @app.get("/api/status")
    def status():
        return kb.status()

    @app.get("/api/chat")
    def api_chat():
        """What the chat page needs to know about the answer backend: the models it offers and who receives the questions."""
        return {"models": models, "default": models[0], "provider": provider}

    def pick_model(body: AskBody) -> str:
        if body.model is not None and body.model not in models:
            raise HTTPException(422, f"model must be one of {models}")
        return body.model or models[0]

    @app.get("/api/repos")
    def api_repos(
        limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = PAGE_DEFAULT, offset: Annotated[int, Query(ge=0)] = 0,
        q: Annotated[str | None, Query(max_length=MAX_QUESTION)] = None, lang: Annotated[str | None, Query(max_length=40)] = None,
        tier: Annotated[int | None, Query(ge=0, le=1)] = None, since: date | None = None, until: date | None = None,
        sort: Literal["gain", "days", "rank", "new", "stars", "name"] = "gain",
    ):
        return kb.repos(limit, offset, q, lang, tier, since, until, sort)

    sync_guard, launched = threading.Lock(), [0.0]

    @app.post("/api/sync")
    def api_sync():
        """Start a sync unless one (or a backfill) holds the lock: 202, or 409 with the current status. Takes no input."""
        with sync_guard:
            if time.monotonic() - launched[0] < 15 or _sync_busy(root):  # 15 s: a child that has started but not yet taken the lock
                return JSONResponse({"state": "running", "status": kb.status()}, status_code=409)
            try:
                start_sync(root)
            except OSError:
                raise HTTPException(500, "the sync could not be started") from None
            launched[0] = time.monotonic()
        return JSONResponse({"state": "started"}, status_code=202, headers={"Cache-Control": "no-store"})

    @app.get("/api/facets")
    def api_facets():
        return kb.facets()

    @app.get("/api/map")
    def api_map():
        """Every repository as a point placed by meaning, with its clusters. 202 while it is being computed: ask again."""
        found = kb.semantic_map()  # starts the computation in a thread and returns at once, so no worker waits for it
        return JSONResponse(found, status_code=200 if found["state"] == "ready" else 202, headers={"Cache-Control": "no-store"})

    @app.get("/api/repos/{owner}/{name}")
    def api_repo(owner: str, name: str, history: Literal["all"] | None = None):
        found = kb.repo(f"{owner}/{name}", history == "all")
        if found is None:
            raise HTTPException(404, "no such repository")
        return found

    @app.get("/api/repos/{owner}/{name}/readme")
    def api_readme(owner: str, name: str):
        row = kb.repo_row(f"{owner}/{name}")
        if row is None:
            raise HTTPException(404, "no such repository")
        if not row["readme"]:
            return {"blocks": [], "truncated": False, "reason": "not-indexed" if row["tier"] == 0 else "none"}
        done = render_cached(row)  # parsing needs no lock on the store
        return {"blocks": done.blocks, "truncated": done.truncated}

    @app.get("/api/repos/{owner}/{name}/readme-image/{n}")
    def api_readme_image(owner: str, name: str, n: Annotated[int, PathParam(ge=0, lt=MAX_IMAGES)]):
        row = kb.repo_row(f"{owner}/{name}")
        if row is None or not row["readme"]:
            raise HTTPException(404, "no such image")
        urls = render_cached(row).image_urls  # the server names the URL, from the README: the client only sends a number
        if n >= len(urls):
            raise HTTPException(404, "no such image")
        path = readme_images().file_for(row["repo_id"], urls[n])  # a network fetch, with no lock on the store held
        if path is None:
            raise HTTPException(404, "the image could not be fetched")
        return FileResponse(path, media_type=MEDIA[path.suffix[1:]], headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "max-age=86400"})

    @app.get("/api/search")
    def api_search(
        q: Annotated[str, Query(min_length=1, max_length=MAX_QUESTION)], k: Annotated[int, Query(ge=1, le=SEARCH_MAX)] = TOP_K,
        since: date | None = None, until: date | None = None, lang: Annotated[str | None, Query(max_length=40)] = None,
    ):
        return {"results": kb.search(q, top=k, since=since, until=until, lang=lang)}

    async def run_ask(body: AskBody, cancel: threading.Event):
        """One question as events: {"step": ...} as each stage starts, then {"result": ...}. Cancelling it (or closing the
        stream) sets `cancel`, which stops the model call; the ask lock is released either way."""
        model = pick_model(body)
        history = [t.model_dump() for t in body.history][-HISTORY_TURNS:]
        if not ask_lock.acquire(blocking=False):
            yield {"step": "waiting"}
            while not ask_lock.acquire(blocking=False):
                await asyncio.sleep(0.05)
        try:
            yield {"step": "searching"}

            sources = await asyncio.to_thread(
                kb.search, retrieval_query(body.question, history), since=body.since, until=body.until, lang=body.lang)
            if not sources:
                yield {"result": _fallback([], "No saved repository matches that question.")}
                return
            yield {"step": "checking"}  # the first question with the claude CLI also starts it once to prove it has no tools
            problems = await asyncio.to_thread(isolation)
            if problems:  # never run a model that might have tools next to other people's text
                yield {"result": _fallback(sources, f"Answering is switched off: the answer model is not isolated ({'; '.join(problems)}). Here are the matching repositories.")}
                return
            yield {"step": "asking", "model": model, "count": len(sources)}
            try:
                reply = await asyncio.to_thread(ask, build_prompt(body.question, history, sources), SYSTEM_PROMPT, model, cancel=cancel)
            except (ClaudeError, LLMError) as e:
                yield {"result": _fallback(sources, f"Could not get an answer ({e}); here are the matching repositories.")}
                return
            except Exception:  # noqa: BLE001 - whatever went wrong, the user still gets the sources
                yield {"result": _fallback(sources, "Could not get an answer (unexpected error); here are the matching repositories.")}
                return
            text, cited = clean_citations(reply["text"], len(sources))
            yield {"result": {"answer": text, "model": reply["model"], "sources": sources, "cited": cited, "note": None}}
        finally:
            cancel.set()
            ask_lock.release()

    async def ask_events(body: AskBody):
        """run_ask, with a preview card for each repository the result is about added to its final event."""
        async with aclosing(run_ask(body, threading.Event())) as stream:  # closing this closes run_ask too, so its lock is released
            async for ev in stream:
                if "result" in ev:
                    res = ev["result"]
                    ev = {"result": {**res, "repos": await asyncio.to_thread(kb.cards, _card_ids(res["sources"], res["cited"]))}}
                yield ev

    @app.post("/api/ask")
    async def api_ask(body: AskBody):
        pick_model(body)
        result = None
        async for ev in ask_events(body):  # drained to the end, so the lock is released before the reply
            result = ev.get("result", result)
        return result

    @app.post("/api/ask/stream")
    async def api_ask_stream(body: AskBody):
        pick_model(body)  # a bad model is a 422 before the stream starts

        async def lines():
            async for ev in ask_events(body):
                yield json.dumps(ev) + chr(10)

        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})

    @app.get("/")
    @app.get("/repos")
    @app.get("/map")  # the repositories and the map have their own addresses: same file, the viewer picks the view from it
    def viewer():
        page = root / "viewer.html"
        if not page.is_file():
            raise HTTPException(404, "viewer.html not found")
        return FileResponse(page, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})

    images = root / "images"
    images.mkdir(exist_ok=True)  # created now so a sync that runs later fills a folder that is already mounted
    app.mount("/images", StaticFiles(directory=images), name="images")  # the mount is last so it never shadows an API route
    app.router.routes.extend(mcp.streamable_http_app().routes)  # just the /mcp route, not a Mount("/"): everything else keeps FastAPI's own 404, 405 and slash redirect
    return app
