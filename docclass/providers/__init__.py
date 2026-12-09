"""Model providers and the factory that builds them from settings."""

from __future__ import annotations

from ..config import ConfigError, Settings
from .anthropic_provider import AnthropicProvider
from .base import (
    LLMProvider,
    ModelRequest,
    ModelResponse,
    ProviderAuthError,
    ProviderConfigError,
    ProviderError,
    ProviderRefusalError,
    ProviderTimeoutError,
    ProviderTransientError,
    ProviderUnavailableError,
)
from .local_http import OllamaProvider, OpenAICompatibleProvider
from .mock_provider import MockProvider

PROVIDER_TYPES: dict[str, type[LLMProvider]] = {
    "anthropic": AnthropicProvider,
    "ollama": OllamaProvider,
    "openai_compatible": OpenAICompatibleProvider,
    "mock": MockProvider,
}


class ExternalProcessingNotAllowed(ConfigError):
    pass


def create_provider(settings: Settings, name: str | None = None, *, allow_external: bool | None = None) -> LLMProvider:
    """Build a provider. Refuses EXTERNAL providers unless external processing
    has been explicitly enabled (settings/env or the per-run override)."""
    name = name or settings.provider
    cfg = settings.provider_config(name)
    cls = PROVIDER_TYPES.get(str(cfg.get("type")))
    if cls is None:
        raise ConfigError(f"Provider '{name}' has unknown type '{cfg.get('type')}'. Known: {', '.join(PROVIDER_TYPES)}")
    provider = cls(name, cfg)
    allowed = settings.allow_external_processing if allow_external is None else allow_external
    if provider.is_external and not allowed:
        raise ExternalProcessingNotAllowed(
            f"Provider '{name}' sends document content outside this machine ({provider.describe()}).\n"
            "External processing is disabled. To enable it deliberately, either:\n"
            "  * pass --allow-external for this run, or\n"
            "  * set DOCCLASS_ALLOW_EXTERNAL_PROCESSING=true in .env / allow_external_processing: true in settings.yaml.\n"
            "Alternatively use a local model (provider 'ollama' or 'local_openai') or '--provider mock' for test mode."
        )
    return provider


__all__ = [
    "AnthropicProvider",
    "ExternalProcessingNotAllowed",
    "LLMProvider",
    "MockProvider",
    "ModelRequest",
    "ModelResponse",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "PROVIDER_TYPES",
    "ProviderAuthError",
    "ProviderConfigError",
    "ProviderError",
    "ProviderRefusalError",
    "ProviderTimeoutError",
    "ProviderTransientError",
    "ProviderUnavailableError",
    "create_provider",
]
