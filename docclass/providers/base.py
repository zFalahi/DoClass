"""Model-provider interface.

The classification engine only talks to `LLMProvider`. A provider receives a
system prompt, messages and a JSON schema, and returns raw text. Parsing,
validation, retries and decision logic stay in the engine, so swapping the
Anthropic API for a local model needs no engine changes.
"""

from __future__ import annotations

import ipaddress
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse


@dataclass
class ModelRequest:
    system: str
    messages: list[dict[str, str]]          # [{"role": "user"|"assistant", "content": str}]
    json_schema: dict[str, Any]
    context: dict[str, Any] = field(default_factory=dict)  # structured facts (used by the mock provider)


@dataclass
class ModelResponse:
    text: str
    model_id: str
    stop_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)


class ProviderError(Exception):
    """Base error. `retryable` = worth trying the same request again."""

    retryable = False
    fatal = False  # the provider cannot be used for the rest of the batch


class ProviderTransientError(ProviderError):
    retryable = True


class ProviderTimeoutError(ProviderError):
    """The model did not answer in time for THIS document. Not retried (a deterministic
    local model would time out again) and not fatal: the next document is tried normally."""

    retryable = False
    fatal = False


class ProviderUnavailableError(ProviderError):
    """Server unreachable / not configured. Retryable briefly, then fatal."""

    retryable = True
    fatal = True


class ProviderAuthError(ProviderError):
    fatal = True


class ProviderConfigError(ProviderError):
    fatal = True


class ProviderRefusalError(ProviderError):
    """The model declined the request (safety refusal)."""


class LLMProvider(ABC):
    type: str = "abstract"

    def __init__(self, name: str, config: dict[str, Any]):
        self.name = name
        self.config = config
        self.model_id: str = str(config.get("model", "unknown"))

    @property
    @abstractmethod
    def is_external(self) -> bool:
        """True if document content would leave this machine / private network."""

    @property
    def context_char_budget(self) -> int | None:
        """Approximate number of prompt characters the model can accept, if limited."""
        return None

    @abstractmethod
    def health_check(self) -> None:
        """Raise ProviderError (with setup instructions) if the provider can't be used."""

    @abstractmethod
    def generate(self, request: ModelRequest) -> ModelResponse:
        ...

    def describe(self) -> str:
        where = "EXTERNAL" if self.is_external else "local"
        return f"{self.name} ({self.type}, model={self.model_id}, {where})"


def url_is_local(url: str) -> bool:
    """Loopback / private-network host? Hostnames other than localhost are
    treated as external (conservative: no DNS lookup is trusted)."""
    host = (urlparse(url).hostname or "").lower()
    if host in {"localhost", "host.docker.internal"} or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local
