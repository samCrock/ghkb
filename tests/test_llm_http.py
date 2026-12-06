"""The OpenAI-compatible answer backend, and how server.py chooses between it and the claude CLI."""
import io
import json
import threading
import urllib.error

import pytest

import server
from ghkb.llm_http import LLMError, make_backend

OK = {"model": "llama3.2:3b", "choices": [{"message": {"content": "Paris [1]"}}]}


def opener(reply, seen=None):
    def open_(req, timeout):
        if seen is not None:
            seen.append((req, timeout))
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(json.dumps(reply).encode()) if not isinstance(reply, bytes) else io.BytesIO(reply)
    return open_


def test_it_posts_the_prompt_in_the_body_and_sends_no_tools():
    seen = []
    ask = make_backend("http://localhost:11434/v1/", ["llama3.2:3b"], key="k", opener=opener(OK, seen))
    assert ask("the secret question", "rules", "llama3.2:3b") == {"text": "Paris [1]", "model": "llama3.2:3b"}
    req, _ = seen[0]
    body = json.loads(req.data)
    assert req.full_url == "http://localhost:11434/v1/chat/completions" and req.get_header("Authorization") == "Bearer k"
    assert body["messages"] == [{"role": "system", "content": "rules"}, {"role": "user", "content": "the secret question"}]
    assert "tools" not in body and "tool_choice" not in body


def test_no_key_means_no_authorization_header():
    seen = []
    make_backend("http://x/v1", ["m"], opener=opener(OK, seen))("q", "s", "m")
    assert seen[0][0].get_header("Authorization") is None


@pytest.mark.parametrize("model", ["gpt-4", "", None, "m "])
def test_a_model_outside_the_allow_list_is_refused(model):
    with pytest.raises(ValueError):
        make_backend("http://x/v1", ["m"], opener=opener(OK))("q", "s", model)


@pytest.mark.parametrize("bad", ["file:///etc/passwd", "ftp://x", "localhost:11434"])
def test_only_http_urls_are_accepted(bad):
    with pytest.raises(ValueError):
        make_backend(bad, ["m"])


@pytest.mark.parametrize("reply", [
    urllib.error.HTTPError("http://x", 401, "no", {}, None), urllib.error.URLError("refused"), TimeoutError(), b"not json",
    {}, {"choices": []}, {"choices": [{"message": {"content": None}}]}, {"choices": [{"message": {"content": "  "}}]},
])
def test_every_failure_becomes_an_llm_error(reply):
    with pytest.raises(LLMError):
        make_backend("http://x/v1", ["m"], opener=opener(reply))("q", "s", "m")


def test_cancelling_stops_the_wait_at_once():
    gate, cancel = threading.Event(), threading.Event()

    def slow(req, timeout):
        gate.wait(5)
        return io.BytesIO(json.dumps(OK).encode())
    ask = make_backend("http://x/v1", ["m"], opener=slow)
    threading.Timer(0.2, cancel.set).start()
    with pytest.raises(LLMError, match="stopped"):
        ask("q", "s", "m", cancel=cancel)
    gate.set()


def test_with_a_cancel_event_the_answer_still_comes_back():
    assert make_backend("http://x/v1", ["m"], opener=opener(OK))("q", "s", "m", cancel=threading.Event())["text"] == "Paris [1]"


def test_without_a_url_server_uses_the_claude_cli():
    ask, isolation, _, models, provider = server.backend({})
    assert ask is server.ask_claude and models == ("haiku", "sonnet", "opus") and "claude CLI" in provider
    assert callable(isolation)


def test_with_a_url_server_uses_the_endpoint_and_its_models():
    ask, isolation, _, models, provider = server.backend({"GHKB_LLM_URL": "http://localhost:11434/v1", "GHKB_LLM_MODELS": "a, b"})
    assert models == ["a", "b"] and provider == "localhost:11434" and isolation() == [] and ask is not server.ask_claude


def test_a_url_without_models_stops_the_server_with_a_clear_message():
    with pytest.raises(SystemExit, match="GHKB_LLM_MODELS"):
        server.backend({"GHKB_LLM_URL": "http://localhost:11434/v1"})
