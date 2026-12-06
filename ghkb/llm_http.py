"""Answer backend for any OpenAI-compatible chat endpoint (Ollama, LM Studio, llama.cpp, OpenAI, OpenRouter, ...). Stdlib only.

No tools are ever sent, so the model has none: nothing to isolate. The prompt (the user's question and other people's texts) goes in the body.
Set GHKB_LLM_URL (the base URL, e.g. http://localhost:11434/v1), GHKB_LLM_MODELS (comma-separated, first is the default) and,
if the endpoint needs one, GHKB_LLM_KEY.
"""
import json
import threading
import urllib.error
import urllib.request
from urllib.parse import urlparse

from .config import ASK_TIMEOUT


class LLMError(RuntimeError):
    """The endpoint is unreachable, failed, timed out, or answered with something unusable."""


def make_backend(url: str, models: list[str], key: str | None = None, timeout=ASK_TIMEOUT, opener=urllib.request.urlopen):
    """-> ask(prompt, system, model, cancel=None) -> {"text", "model"}. `models` is the allow-list; `opener` is for tests."""
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("GHKB_LLM_URL must start with http:// or https://")
    endpoint = url.rstrip("/") + "/chat/completions"

    def call(prompt, system, model):
        body = json.dumps({"model": model, "stream": False, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
        req = urllib.request.Request(endpoint, body.encode(), {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
        try:
            with opener(req, timeout=timeout) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise LLMError(f"the model endpoint answered {e.code}") from e
        except (OSError, ValueError) as e:  # URLError, timeouts and bad JSON
            raise LLMError(f"the model endpoint failed: {e}") from e
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError("the model endpoint sent no answer") from e
        if not isinstance(text, str) or not text.strip():
            raise LLMError("the model endpoint sent an empty answer")
        return {"text": text, "model": data.get("model") or model}

    def ask(prompt, system, model, cancel=None):
        if model not in models:  # the allow-list is enforced at the last step, as in claude_cli
            raise ValueError(f"model must be one of {models}")
        if cancel is None:
            return call(prompt, system, model)
        box, done = {}, threading.Event()

        def work():
            try:
                box["r"] = call(prompt, system, model)
            except Exception as e:  # noqa: BLE001 - handed to the waiting caller
                box["e"] = e
            done.set()

        threading.Thread(target=work, daemon=True).start()
        while not done.wait(0.1):
            if cancel.is_set():  # ponytail: the request is abandoned, not aborted; it ends at its own timeout
                raise LLMError("stopped")
        if "e" in box:
            raise box["e"]
        return box["r"]

    return ask
