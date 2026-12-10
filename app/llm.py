"""One interface for every model. Agents call `llm.json(system, user)` and get a dict back.

Providers (LLM_PROVIDER):
- openai    : any OpenAI-compatible endpoint. Default is local Ollama (free, nothing leaves the machine);
              also OpenAI, vLLM, LM Studio, Together, etc. via LLM_BASE_URL / LLM_API_KEY / LLM_MODEL.
- anthropic : Claude via the Messages API (LLM_API_KEY, LLM_MODEL e.g. claude-sonnet-5-5).
- fake      : scripted answers, for tests.

Every call reports tokens and time so the run trace can show them.
"""
import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

import httpx

from . import config


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    data: dict
    tokens_in: int = 0
    tokens_out: int = 0
    ms: int = 0
    model: str = ""
    raw: str = ""


class LLM(Protocol):
    model: str

    def json(self, system: str, user: str) -> LLMResult: ...


def _parse_json(text: str) -> dict:
    """Models sometimes wrap JSON in prose or ``` fences. Take the outermost object; never guess fields."""
    text = text.strip()
    try:
        out = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise LLMError("model did not return JSON")
        try:
            out = json.loads(m.group(0))
        except json.JSONDecodeError as e:
            raise LLMError("model returned malformed JSON") from e
    if not isinstance(out, dict):
        raise LLMError("model returned JSON that is not an object")
    return out


class OpenAICompatible:
    def __init__(self, base_url=None, model=None, api_key=None, timeout=180):
        self.base_url = (base_url or config.LLM_BASE_URL).rstrip("/")
        self.model = model or config.LLM_MODEL
        self.api_key = api_key if api_key is not None else config.LLM_API_KEY
        self.timeout = timeout

    def json(self, system: str, user: str) -> LLMResult:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        body = {"model": self.model, "temperature": 0, "seed": 7, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        t = time.perf_counter()
        try:
            r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self.timeout)
            r.raise_for_status()
            payload = r.json()
            text = payload["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            raise LLMError(f"model call failed ({type(e).__name__}: {e})") from e
        usage = payload.get("usage") or {}
        return LLMResult(_parse_json(text), usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0),
                         int((time.perf_counter() - t) * 1000), self.model, text)


class Anthropic:
    """Claude through the Messages API. Same contract: JSON object in, dict out."""

    def __init__(self, model=None, api_key=None, timeout=120):
        self.model = model or config.LLM_MODEL
        self.api_key = api_key or config.LLM_API_KEY
        self.timeout = timeout

    def json(self, system: str, user: str) -> LLMResult:
        body = {"model": self.model, "max_tokens": 1500, "temperature": 0,
                "system": system + "\nReply with one JSON object and nothing else.",
                "messages": [{"role": "user", "content": user}]}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        t = time.perf_counter()
        try:
            r = httpx.post("https://api.anthropic.com/v1/messages", json=body, headers=headers, timeout=self.timeout)
            r.raise_for_status()
            payload = r.json()
            text = "".join(b.get("text", "") for b in payload["content"] if b.get("type") == "text")
        except (httpx.HTTPError, KeyError, ValueError) as e:
            raise LLMError(f"model call failed ({type(e).__name__}: {e})") from e
        usage = payload.get("usage") or {}
        return LLMResult(_parse_json(text), usage.get("input_tokens", 0), usage.get("output_tokens", 0),
                         int((time.perf_counter() - t) * 1000), self.model, text)


@dataclass
class FakeLLM:
    """For tests: `responder(system, user) -> dict`. Records every prompt it was given."""
    responder: Callable[[str, str], dict]
    model: str = "fake"
    calls: list = field(default_factory=list)

    def json(self, system: str, user: str) -> LLMResult:
        self.calls.append((system, user))
        return LLMResult(self.responder(system, user), 10, 5, 0, self.model)


def get_llm() -> LLM:
    provider = config.LLM_PROVIDER.lower()
    if provider == "anthropic":
        return Anthropic()
    if provider == "openai":
        return OpenAICompatible()
    raise ValueError(f"Unknown LLM_PROVIDER {provider!r} (use 'openai' or 'anthropic')")
