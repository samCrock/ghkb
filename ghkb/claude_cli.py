"""Run the claude CLI headless with every tool removed, and check that it really has none (spec section 8)."""
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from .config import ASK_MODELS, ASK_TIMEOUT

# `--tools ""` alone left 105 tools (mail, design and device-control MCP tools included); all of these together leave none.
# `--bare` would also remove them but breaks authentication.
ISOLATION = ["--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--disable-slash-commands", "--no-session-persistence", "--setting-sources", ""]


class ClaudeError(RuntimeError):
    """The CLI is missing, failed, timed out, or printed something unusable."""


def _exe() -> str:
    path = shutil.which("claude")
    if not path:
        raise ClaudeError("the claude CLI was not found on PATH")
    return path


def workdir() -> Path:
    """A folder of our own: the CLAUDE.md and .claude/ folder of this repo are never picked up from the working directory."""
    d = Path(tempfile.gettempdir()) / "ghkb-claude"
    d.mkdir(exist_ok=True)
    return d


def command(exe: str, model: str, system: str) -> list[str]:
    if model not in ASK_MODELS:  # the allow-list is enforced here, at the last step before the process starts
        raise ValueError(f"model must be one of {list(ASK_MODELS)}")
    return [exe, "-p", "--model", model, "--output-format", "json", "--system-prompt", system, *ISOLATION]


def run_cancellable(cmd, prompt, timeout, cancel, cwd):
    """subprocess.run that also stops when `cancel` (a threading.Event) is set: the process is killed, so it stops spending usage.
    The watcher thread ends when `cancel` is set; the caller sets it once the run is over."""
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", cwd=cwd)
    threading.Thread(target=lambda: (cancel.wait(), proc.kill()), daemon=True).start()
    try:
        out, _ = proc.communicate(prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise
    if cancel.is_set():
        raise ClaudeError("stopped")
    return SimpleNamespace(stdout=out, returncode=proc.returncode)


def ask_claude(prompt, system, model, timeout=ASK_TIMEOUT, run=subprocess.run, exe=None, cancel=None) -> dict:
    """The prompt (the user's question, earlier turns and other people's texts) goes through stdin, never into the arguments.
    `cancel`: an Event that, once set, kills the process (raises ClaudeError). `run` is for tests and is not used with `cancel`."""
    cmd = command(exe or _exe(), model, system)
    try:
        if cancel is None:
            p = run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=workdir())
        else:
            p = run_cancellable(cmd, prompt, timeout, cancel, workdir())
    except subprocess.TimeoutExpired as e:
        raise ClaudeError(f"claude did not answer within {timeout} s") from e
    except OSError as e:
        raise ClaudeError(f"could not start claude: {e}") from e
    try:
        data = json.loads(p.stdout)
    except (TypeError, ValueError) as e:
        raise ClaudeError(f"claude printed no JSON (exit {p.returncode})") from e
    if not isinstance(data, dict):
        raise ClaudeError(f"claude printed no JSON object (exit {p.returncode})")
    result = data.get("result")
    if p.returncode or data.get("is_error") or not isinstance(result, str) or not result.strip():
        raise ClaudeError(f"claude failed (exit {p.returncode}): {str(result or data.get('subtype') or '')[:200]}")
    used = list(data.get("modelUsage") or {})
    return {"text": result, "model": used[0] if used else model}


def isolation_problems(init: dict) -> list[str]:
    """What the init event reports that must be an empty list. A field that is missing or not a list counts as a problem: it cannot be trusted."""
    problems = []
    for k in ("tools", "mcp_servers", "slash_commands"):
        if k not in init:
            problems.append(f"{k}: missing")
        elif not isinstance(init[k], list):
            problems.append(f"{k}: not a list")
        elif init[k]:
            problems.append(f"{k}: {len(init[k])}")
    return problems


def verify_isolation(run=subprocess.run, exe=None, timeout=ASK_TIMEOUT) -> list[str]:
    """Start the CLI with the isolation flags and read its init event (what it would have available). Empty list = isolated."""
    cmd = [exe or _exe(), "-p", "--model", "haiku", "--output-format", "stream-json", "--verbose", "--system-prompt", "Answer with one word.", *ISOLATION]
    p = run(cmd, input="ok", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=workdir())
    for line in p.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "system" and event.get("subtype") == "init":
            return isolation_problems(event)
    return ["no init event"]


class Isolation:
    """Checks the CLI once, on first use. Success is kept; a failure is kept for `retry_after` seconds, then checked again."""

    def __init__(self, verify=verify_isolation, retry_after=60, clock=time.monotonic):
        self._verify, self._retry, self._clock = verify, retry_after, clock
        self._ok, self._problems, self._at = False, None, 0.0
        self._lock = threading.Lock()

    def __call__(self) -> list[str]:
        with self._lock:
            if self._ok:
                return []
            if self._problems and self._clock() - self._at < self._retry:
                return self._problems
            try:
                problems = self._verify()
            except Exception as e:  # noqa: BLE001 - a check that cannot run is a check that failed
                problems = [f"check failed: {e}"]
            self._at = self._clock()
            self._ok, self._problems = not problems, problems or None
            return problems
