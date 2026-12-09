"""Locally hosted models over HTTP: Ollama and OpenAI-compatible servers
(LM Studio, llama.cpp server, vLLM, ...). Uses only the standard library.

System proxy settings are deliberately bypassed so document content sent to a
local model is never routed through a proxy.
"""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.request
from typing import Any

from .base import (
    LLMProvider,
    ModelRequest,
    ModelResponse,
    ProviderAuthError,
    ProviderConfigError,
    ProviderError,
    ProviderTimeoutError,
    ProviderTransientError,
    ProviderUnavailableError,
    url_is_local,
)

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
CHARS_PER_TOKEN = 3.0          # conservative estimate for budget checks
OUTPUT_TOKEN_RESERVE = 2500


class _HTTPProvider(LLMProvider):
    setup_help = ""

    def __init__(self, name: str, config: dict[str, Any]):
        super().__init__(name, config)
        self.base_url = str(config.get("base_url", "")).rstrip("/")
        if not self.base_url:
            raise ProviderConfigError(f"Provider '{name}' needs a base_url")
        self.timeout = float(config.get("timeout_seconds") or 300)

    @property
    def is_external(self) -> bool:
        return not url_is_local(self.base_url)

    def _headers(self) -> dict[str, str]:
        return {"Content-Type": "application/json"}

    def _request(self, method: str, url: str, payload: dict | None = None, timeout: float | None = None) -> dict:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)
        opener = _NO_PROXY_OPENER if not self.is_external else urllib.request.build_opener()
        try:
            with opener.open(req, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:  # noqa: BLE001
                pass
            if exc.code in (401, 403):
                raise ProviderAuthError(f"{self.name}: authentication failed ({exc.code})") from exc
            if exc.code == 404:
                raise ProviderConfigError(f"{self.name}: endpoint or model not found ({detail})\n{self.setup_help}") from exc
            if exc.code == 429 or exc.code >= 500:
                raise ProviderTransientError(f"{self.name}: server error {exc.code} {detail}") from exc
            raise ProviderError(f"{self.name}: HTTP {exc.code} {detail}") from exc
        except (urllib.error.URLError, ConnectionError, socket.timeout, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(exc, (socket.timeout, TimeoutError)) or isinstance(reason, (socket.timeout, TimeoutError)):
                # The server is there but this request took too long (e.g. a very slow or stuck answer).
                raise ProviderTimeoutError(
                    f"{self.name}: no answer within {timeout or self.timeout:.0f} s for this document"
                ) from exc
            raise ProviderUnavailableError(
                f"{self.name}: cannot reach {self.base_url} ({getattr(exc, 'reason', exc)})\n{self.setup_help}"
            ) from exc
        except json.JSONDecodeError as exc:
            raise ProviderTransientError(f"{self.name}: server returned invalid JSON") from exc


def _strip_think_tags(text: str) -> str:
    """Drop a leading <think>...</think> block that some model builds put in the answer."""
    stripped = text.lstrip()
    if stripped.startswith("<think>") and "</think>" in stripped:
        return stripped.split("</think>", 1)[1].strip()
    return text


class OllamaProvider(_HTTPProvider):
    type = "ollama"
    setup_help = (
        "To use a local model with Ollama:\n"
        "  1. Install Ollama from https://ollama.com and start it.\n"
        "  2. Pull a model, e.g.:  ollama pull qwen2.5:7b-instruct\n"
        "  3. Set OLLAMA_MODEL (and OLLAMA_BASE_URL if not http://localhost:11434) in .env,\n"
        "     or edit providers.ollama in config/settings.yaml.\n"
        "To try the pipeline without any model, use:  --provider mock"
    )

    def __init__(self, name: str, config: dict[str, Any]):
        super().__init__(name, config)
        self.context_tokens = int(config.get("context_tokens") or 16384)
        # Hard cap on generated tokens (reasoning included) so a stuck answer fails fast.
        self.max_output_tokens = int(config.get("max_output_tokens") or OUTPUT_TOKEN_RESERVE)
        # Reasoning models (Qwen3, DeepSeek-R1, ...) "think" before answering.
        # None = leave Ollama's default; true/false = switch it explicitly.
        think = config.get("think")
        if isinstance(think, str):
            think = {"true": True, "false": False}.get(think.strip().lower())
        self.think: bool | None = think if isinstance(think, bool) else None

    @property
    def context_char_budget(self) -> int | None:
        return int((self.context_tokens - self.max_output_tokens) * CHARS_PER_TOKEN)

    def health_check(self) -> None:
        data = self._request("GET", f"{self.base_url}/api/tags", timeout=10)
        names = {m.get("name") for m in data.get("models", [])}
        wanted = {self.model_id, f"{self.model_id}:latest"}
        if not names & wanted:
            available = ", ".join(sorted(n for n in names if n)) or "none"
            raise ProviderConfigError(
                f"Ollama is running but model '{self.model_id}' is not installed (available: {available}).\n"
                f"Run:  ollama pull {self.model_id}\n{self.setup_help}"
            )

    def generate(self, request: ModelRequest) -> ModelResponse:
        payload = {
            "model": self.model_id,
            "messages": [{"role": "system", "content": request.system}, *request.messages],
            "stream": False,
            "format": request.json_schema,
            "options": {"temperature": 0, "num_ctx": self.context_tokens, "num_predict": self.max_output_tokens},
        }
        if self.think is not None:
            payload["think"] = self.think
        data = self._request("POST", f"{self.base_url}/api/chat", payload)
        # Reasoning text arrives separately in message.thinking and is ignored:
        # only the final JSON answer is used (and it is never logged).
        text = _strip_think_tags((data.get("message") or {}).get("content", ""))
        if data.get("done_reason") == "length":
            # Retrying the same deterministic request would only repeat it: fail this document.
            raise ProviderError(f"{self.name}: the answer exceeded {self.max_output_tokens} tokens and was cut off")
        usage = {"input_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count")}
        return ModelResponse(text=text, model_id=str(data.get("model") or self.model_id), stop_reason=data.get("done_reason"), usage=usage)


class OpenAICompatibleProvider(_HTTPProvider):
    """Local servers exposing /v1/chat/completions (LM Studio, llama.cpp, vLLM)."""

    type = "openai_compatible"
    setup_help = (
        "Start your local OpenAI-compatible server (LM Studio, llama.cpp `llama-server`, vLLM, ...)\n"
        "and set LOCAL_LLM_BASE_URL (e.g. http://localhost:1234/v1) and LOCAL_LLM_MODEL in .env."
    )

    def __init__(self, name: str, config: dict[str, Any]):
        super().__init__(name, config)
        self.response_format = str(config.get("response_format") or "json_schema")
        self.api_key_env = config.get("api_key_env")

    def _headers(self) -> dict[str, str]:
        headers = super()._headers()
        key = os.environ.get(self.api_key_env) if self.api_key_env else None
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def health_check(self) -> None:
        self._request("GET", f"{self.base_url}/models", timeout=10)

    def generate(self, request: ModelRequest) -> ModelResponse:
        payload: dict[str, Any] = {
            "model": self.model_id,
            "messages": [{"role": "system", "content": request.system}, *request.messages],
            "temperature": 0,
        }
        if self.response_format == "json_schema":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "document_classification", "schema": request.json_schema, "strict": True},
            }
        elif self.response_format == "json_object":
            payload["response_format"] = {"type": "json_object"}
        data = self._request("POST", f"{self.base_url}/chat/completions", payload)
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderTransientError(f"{self.name}: unexpected response shape") from exc
        if choice.get("finish_reason") == "length":
            raise ProviderTransientError("Model output was cut off (length limit)")
        usage = data.get("usage") or {}
        return ModelResponse(
            text=text,
            model_id=str(data.get("model") or self.model_id),
            stop_reason=choice.get("finish_reason"),
            usage={"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")},
        )
