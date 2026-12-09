"""Claude via the Anthropic API (official `anthropic` SDK).

EXTERNAL provider: only usable when external processing is explicitly enabled.
Uses structured outputs (output_config.format = JSON schema) and adaptive
thinking (the default on Claude Opus 5.5; depth controlled by `effort`).
"""

from __future__ import annotations

import os
from typing import Any

from .base import (
    LLMProvider,
    ModelRequest,
    ModelResponse,
    ProviderAuthError,
    ProviderConfigError,
    ProviderError,
    ProviderRefusalError,
    ProviderTransientError,
    ProviderUnavailableError,
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(LLMProvider):
    type = "anthropic"

    def __init__(self, name: str, config: dict[str, Any]):
        super().__init__(name, config)
        self.model_id = str(config.get("model") or "claude-opus-5-5")
        self.effort = str(config.get("effort") or "high")
        self.max_tokens = int(config.get("max_tokens") or 16000)
        self.refusal_fallback = str(config.get("refusal_fallback", True)).lower() in {"1", "true", "yes"}
        self.timeout = float(config.get("timeout_seconds") or 300)
        self.sdk_max_retries = int(config.get("sdk_max_retries", 3))
        self.api_key_env = str(config.get("api_key_env") or "ANTHROPIC_API_KEY")
        self._client = None

    @property
    def is_external(self) -> bool:
        return True

    def _get_client(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover
                raise ProviderConfigError("The 'anthropic' package is not installed: pip install anthropic") from exc
            api_key = os.environ.get(self.api_key_env) or None
            try:
                # Without an explicit key the SDK also resolves ANTHROPIC_AUTH_TOKEN
                # or an `ant auth login` profile.
                self._client = anthropic.Anthropic(api_key=api_key, timeout=self.timeout, max_retries=self.sdk_max_retries)
            except Exception as exc:  # noqa: BLE001
                raise ProviderConfigError(
                    f"No Anthropic credentials found. Set {self.api_key_env} in your environment or .env file "
                    f"(see .env.example), or run `ant auth login`. ({type(exc).__name__})"
                ) from exc
        return self._client

    def _missing_credentials(self, exc: Exception) -> ProviderConfigError:
        return ProviderConfigError(
            f"No Anthropic credentials found. Set {self.api_key_env} in your environment or .env file "
            f"(see .env.example), or run `ant auth login`. ({type(exc).__name__})"
        )

    def health_check(self) -> None:
        """Verify credentials and model access with a metadata-only request.

        The SDK resolves credentials lazily, so building the client proves nothing.
        A model lookup sends no document content and is not billed.
        """
        import anthropic

        client = self._get_client()
        try:
            client.models.retrieve(self.model_id, timeout=30)
        except TypeError as exc:  # SDK could not resolve any auth method
            raise self._missing_credentials(exc) from exc
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise ProviderAuthError(f"Anthropic API rejected the credentials ({exc.status_code})") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderConfigError(f"Model '{self.model_id}' not found or not available to this account") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderUnavailableError(f"Cannot reach the Anthropic API ({type(exc).__name__})") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic API error during health check ({exc.status_code})") from exc

    def generate(self, request: ModelRequest) -> ModelResponse:
        import anthropic

        client = self._get_client()
        kwargs: dict[str, Any] = {
            "model": self.model_id,
            "max_tokens": self.max_tokens,
            "system": request.system,
            "messages": request.messages,
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": request.json_schema},
            },
        }
        try:
            if self.refusal_fallback:
                resp = client.beta.messages.create(**kwargs, betas=[FALLBACK_BETA], fallbacks="default")
            else:
                resp = client.messages.create(**kwargs)
        except TypeError as exc:  # SDK could not resolve any auth method
            raise self._missing_credentials(exc) from exc
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise ProviderAuthError(f"Anthropic API rejected the credentials ({exc.status_code})") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderConfigError(f"Model '{self.model_id}' not found or not available to this account") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderTransientError("Anthropic API rate limit reached (after SDK retries)") from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError(f"Anthropic API rejected the request: {exc.message[:300]}") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                raise ProviderTransientError(f"Anthropic API server error ({exc.status_code})") from exc
            raise ProviderError(f"Anthropic API error ({exc.status_code})") from exc
        except anthropic.APIConnectionError as exc:  # includes timeouts
            raise ProviderUnavailableError(f"Cannot reach the Anthropic API ({type(exc).__name__})") from exc

        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise ProviderRefusalError(f"Model declined to classify this document (category: {category or 'unspecified'})")
        if resp.stop_reason == "max_tokens":
            raise ProviderTransientError("Model output was cut off at max_tokens")

        text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
        usage = {}
        if getattr(resp, "usage", None):
            usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
        return ModelResponse(text=text, model_id=str(resp.model), stop_reason=resp.stop_reason, usage=usage)
