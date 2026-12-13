"""
factory.py — Build the Active LLM Provider from Configuration
================================================================
Provider/model/generation params come from config.py; the API key
from .env. To add a provider: implement AbstractLLMProvider in
providers.py and register it in `_PROVIDERS` — nothing else changes.
"""

from __future__ import annotations

from dataclasses import replace
from collections.abc import Sequence
from typing import Optional

from app.config import Settings
from app.llm.base import AbstractLLMProvider, LLMGenerationConfig
from app.llm.providers import (
    AnthropicProvider, ClaudeCodeProvider, FallbackProvider, GeminiProvider, GroqProvider, OpenAIProvider,
    OpenRouterProvider,
)

_PROVIDERS: dict[str, type[AbstractLLMProvider]] = {
    "claude_code": ClaudeCodeProvider,
    "groq": GroqProvider,
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
    "openrouter": OpenRouterProvider,
}


def create_llm_provider(
    provider_name: str,
    api_key: str,
    model: str,
    gen: LLMGenerationConfig,
) -> AbstractLLMProvider:
    """Instantiate a provider by registry name."""
    provider_cls = _PROVIDERS.get(provider_name)
    if provider_cls is None:
        raise ValueError(
            f"Unknown LLM provider '{provider_name}'. "
            f"Available providers: {', '.join(_PROVIDERS)}"
        )
    return provider_cls(api_key=api_key, model=model, gen=gen)


def build_model_chain(
    settings: Settings, provider: str, model: str, gen: LLMGenerationConfig,
    fallbacks: Optional[list[str]] = None, backups: Sequence[tuple[str, str]] = (),
) -> Optional[AbstractLLMProvider]:
    """The given model, then the specific `backups` (provider, model), then each provider in `fallbacks`
    (default `settings.llm.fallbacks`) with its default model — each model once.

    Providers without an API key are left out; None when no provider in the chain has one. In a chain
    each model gets few retries and a short timeout, so a busy or exhausted model hands over quickly.
    """
    wanted: list[tuple[str, str]] = []
    for pair in [(provider, model), *backups,
                 *((name, settings.llm_model(name))
                   for name in (settings.llm.fallbacks if fallbacks is None else fallbacks) if name != provider)]:
        if pair not in wanted:
            wanted.append(pair)
    if gen.reasoning_effort is None:
        gen = replace(gen, reasoning_effort=settings.llm.reasoning_effort)
    chained = len(wanted) > 1
    if chained:
        gen = replace(gen, timeout_seconds=min(gen.timeout_seconds, settings.llm.chain_timeout_seconds),
                      max_retries=min(gen.max_retries, settings.llm.chain_max_retries))
    built = [create_llm_provider(name, api_key=key, model=name_model, gen=gen)
             for name, name_model in wanted if (key := settings.llm_api_key(name))]  # type: ignore[arg-type]
    if not built:
        return None
    return built[0] if len(built) == 1 else FallbackProvider(built)


def build_llm_provider(settings: Settings) -> AbstractLLMProvider:
    """The main model (`settings.llm.provider`) with its backups."""
    provider_name = settings.llm.provider
    chain = build_model_chain(settings, provider_name, settings.llm_model(provider_name), LLMGenerationConfig(
        temperature=settings.llm.temperature,
        max_tokens=settings.llm.max_tokens,
        timeout_seconds=settings.llm.request_timeout_seconds,
        max_retries=settings.llm.max_retries,
    ))
    if chain is None:
        raise ValueError(
            f"LLM provider is '{provider_name}' but {provider_name.upper()}_API_KEY "
            f"is not set (nor a key for a backup provider). Add it to backend/.env."
        )
    return chain


def build_fast_provider(
    settings: Settings, gen: Optional[LLMGenerationConfig] = None, provider: Optional[str] = None,
    model: Optional[str] = None,
) -> Optional[AbstractLLMProvider]:
    """The fast model (`settings.llm.fast`, or the given one) for quick, small jobs, with the fast
    backups; thinking models in the chain answer without reasoning. None when no key is set."""
    fast = settings.llm.fast
    gen = gen or LLMGenerationConfig(temperature=settings.llm.temperature, max_tokens=settings.llm.max_tokens,
                                     timeout_seconds=settings.llm.request_timeout_seconds,
                                     max_retries=settings.llm.max_retries)
    return build_model_chain(settings, provider or fast.provider, model or fast.model,
                             replace(gen, reasoning_effort=fast.reasoning_effort), fast.fallbacks)
