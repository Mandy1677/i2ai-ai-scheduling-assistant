"""Model clients. The agent talks to any object with a complete(messages, tools) method.

- OpenRouterModel calls a real model through OpenRouter's OpenAI-compatible
  chat completions API with tool calling. Standard library only, no SDK.
- ScriptedModel replays fixed tool calls. Tests use it, and the demos can use it
  to show the guardrails blocking a bad action deterministically.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Callable, Protocol

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = os.environ.get("OPENROUTER_MODEL", "openai/gpt-4o-mini")
# Replies are a tool call or one sentence. Without a cap, OpenRouter budgets for the
# model's full maximum output (65k tokens on some models) and a low-limit key gets a 402.
MAX_TOKENS = int(os.environ.get("OPENROUTER_MAX_TOKENS", "1024"))
# Free models allow 20 requests per minute, so free models are spaced 3.5 s apart by default.
FREE_MODEL_INTERVAL = 3.5


def is_free(model: str) -> bool:
    return model.endswith(":free") or model == "openrouter/free"


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


class Model(Protocol):
    name: str

    def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        """Return one assistant message: {"role": "assistant", "content": ..., "tool_calls": [...]}"""


class ModelError(RuntimeError):
    pass


class OpenRouterModel:
    def __init__(self, model: str = DEFAULT_MODEL, api_key: str | None = None, *,
                 min_interval: float | None = None, deny_data_collection: bool | None = None,
                 max_tokens: int = MAX_TOKENS, timeout: float = 90):
        self.name = model
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not self.api_key:
            raise ModelError("Set OPENROUTER_API_KEY to use a live model.")
        if min_interval is None:
            env = os.environ.get("OPENROUTER_MIN_INTERVAL")
            min_interval = float(env) if env else (FREE_MODEL_INTERVAL if is_free(model) else 0.0)
        if deny_data_collection is None:
            # Off only by explicit opt-in, and only meant for synthetic demo data.
            deny_data_collection = not _env_flag("OPENROUTER_ALLOW_DATA_COLLECTION")
        self.min_interval = min_interval
        self.deny_data_collection = deny_data_collection
        self.max_tokens = max_tokens
        self.timeout = timeout
        self._last_call = 0.0

    def _explain(self, code: int, detail: str) -> str:
        hint = ""
        if code == 402:
            hint = " Lower OPENROUTER_MAX_TOKENS, raise the key's credit limit, or use a :free model."
        elif code == 404 and self.deny_data_collection:
            hint = (" No provider for this model promises not to store prompts. Pick another model, or, for synthetic"
                    " demo data only, set OPENROUTER_ALLOW_DATA_COLLECTION=1.")
        elif code == 429 and is_free(self.name):
            hint = (" Free models allow 20 requests/minute and 50/day (1000/day after buying $10 of credits)."
                    " Wait, or use a paid model.")
        return f"OpenRouter returned {code}: {detail}{hint}"

    def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        body = {"model": self.name, "messages": messages, "tools": tools, "tool_choice": "auto", "temperature": 0,
                "max_tokens": self.max_tokens}
        if self.deny_data_collection:
            # Same setting as the desktop app: only route to providers that do not store prompts.
            body["provider"] = {"data_collection": "deny"}
        data = json.dumps(body).encode()
        for attempt in range(4):
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            request = urllib.request.Request(OPENROUTER_URL, data=data, method="POST", headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "X-Title": "AI Scheduling Assistant demo",
            })
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    payload = json.load(response)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")[:300]
                if exc.code in (429, 502, 503) and attempt < 3:
                    time.sleep(2 ** attempt * 2)
                    continue
                raise ModelError(self._explain(exc.code, detail)) from exc
            except urllib.error.URLError as exc:
                raise ModelError(f"Could not reach OpenRouter: {exc.reason}") from exc
            if "error" in payload:
                raise ModelError(f"OpenRouter error: {payload['error']}")
            if not payload.get("choices"):
                raise ModelError(f"OpenRouter returned no choices: {str(payload)[:300]}")
            message = payload["choices"][0]["message"]
            return {"role": "assistant", "content": message.get("content"), "tool_calls": message.get("tool_calls") or []}
        raise ModelError(self._explain(429, "still rate-limited after retries."))


def free_tool_models(timeout: float = 30) -> list[dict]:
    """Free OpenRouter models that accept tool definitions, from the public model list (no key needed)."""
    with urllib.request.urlopen("https://openrouter.ai/api/v1/models", timeout=timeout) as response:
        models = json.load(response)["data"]
    return sorted(
        (m for m in models
         if m.get("pricing", {}).get("prompt") == "0" and m.get("pricing", {}).get("completion") == "0"
         and "tools" in (m.get("supported_parameters") or [])),
        key=lambda m: m["id"],
    )


def tool_call(tool: str, /, **args) -> dict:
    """Build one scripted tool call."""
    return {"name": tool, "args": args}


class ScriptedModel:
    """Replays a script. Each step is a list of tool_call(...) dicts, a string (plain text),
    or a function that receives the conversation so far and returns either of those."""

    def __init__(self, steps: list[list[dict] | str | Callable[[list[dict]], list[dict] | str]], name: str = "scripted"):
        self.name = name
        self.steps = list(steps)
        self._ids = 0

    def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        if not self.steps:
            return {"role": "assistant", "content": "(script finished)", "tool_calls": []}
        step = self.steps.pop(0)
        if callable(step):
            step = step(messages)
        if isinstance(step, str):
            return {"role": "assistant", "content": step, "tool_calls": []}
        calls = []
        for call in step:
            self._ids += 1
            calls.append({"id": f"call_{self._ids}", "type": "function",
                          "function": {"name": call["name"], "arguments": json.dumps(call["args"])}})
        return {"role": "assistant", "content": None, "tool_calls": calls}
