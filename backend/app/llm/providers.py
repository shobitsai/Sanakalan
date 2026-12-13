"""
providers.py — Concrete LLM Providers
========================================
One small adapter per vendor. Vendor SDKs are imported lazily so only
the active provider's package has to be importable.
"""

from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel

from app.llm.base import AbstractLLMProvider, LLMGenerationConfig


class _LangChainProvider(AbstractLLMProvider):
    """Shared plumbing: holds the built chat model and its identity."""

    provider_name: str = ""

    def __init__(self, model: str, chat_model: BaseChatModel) -> None:
        self._model_name = model
        self._chat_model = chat_model

    def get_chat_model(self) -> BaseChatModel:
        return self._chat_model

    def get_provider_name(self) -> str:
        return self.provider_name

    def get_model_name(self) -> str:
        return self._model_name


class GroqProvider(_LangChainProvider):
    """Groq Cloud (Llama, GPT-OSS, ...) via langchain-groq."""

    provider_name = "Groq"

    def __init__(self, api_key: str, model: str, gen: LLMGenerationConfig) -> None:
        from langchain_groq import ChatGroq

        super().__init__(model, ChatGroq(
            api_key=api_key,
            model=model,
            temperature=gen.temperature,
            max_tokens=gen.max_tokens,
            timeout=gen.timeout_seconds,
            max_retries=gen.max_retries,
        ))


class OpenAIProvider(_LangChainProvider):
    """OpenAI (GPT family) via langchain-openai."""

    provider_name = "OpenAI"

    def __init__(self, api_key: str, model: str, gen: LLMGenerationConfig) -> None:
        from langchain_openai import ChatOpenAI

        super().__init__(model, ChatOpenAI(
            api_key=api_key,
            model=model,
            temperature=gen.temperature,
            max_tokens=gen.max_tokens,
            timeout=gen.timeout_seconds,
            max_retries=gen.max_retries,
        ))


class OpenRouterProvider(_LangChainProvider):
    """OpenRouter (many vendors' models, e.g. NVIDIA Nemotron) via its OpenAI-compatible API."""

    provider_name = "OpenRouter"
    base_url = "https://openrouter.ai/api/v1"

    def __init__(self, api_key: str, model: str, gen: LLMGenerationConfig) -> None:
        from langchain_openai import ChatOpenAI

        super().__init__(model, ChatOpenAI(
            api_key=api_key,
            base_url=self.base_url,
            model=model,
            temperature=gen.temperature,
            max_tokens=gen.max_tokens,
            timeout=gen.timeout_seconds,
            max_retries=gen.max_retries,
            extra_body=self.reasoning(gen.reasoning_effort, gen.max_tokens),
        ))

    # share of the answer limit a reasoning model may spend thinking — the rest is kept for the answer
    _THINKING_SHARE = {"low": 0.2, "medium": 0.4, "high": 0.6}

    @classmethod
    def reasoning(cls, effort: str | None, max_tokens: int) -> dict | None:
        """OpenRouter's reasoning control (ignored by models that do not reason).

        A hard thinking budget, not a bare "effort": effort is only a hint (Nemotron spent all
        8,192 tokens thinking on a revision plan and never wrote it), a budget is obeyed exactly.
        """
        if effort is None:
            return None
        if effort == "off":
            return {"reasoning": {"enabled": False}}
        budget = int(max_tokens * cls._THINKING_SHARE.get(effort, cls._THINKING_SHARE["medium"]))
        return {"reasoning": {"max_tokens": max(budget, 256)}}


class ClaudeCodeProvider(_LangChainProvider):
    """Claude through the local Claude Code CLI (`claude -p`) — local testing only (app/llm/claude_code.py).

    Its "API key" is the CLI command (settings.llm_api_key): there is no key, the CLI uses its own login.
    """

    provider_name = "Claude Code"
    # starting the CLI and a long review take longer than an API call; never cut it off like a chained API model
    min_timeout_seconds = 300

    def __init__(self, api_key: str, model: str, gen: LLMGenerationConfig) -> None:
        from app.llm.claude_code import ClaudeCodeChatModel

        effort = gen.reasoning_effort if gen.reasoning_effort in ("low", "medium", "high") else None
        super().__init__(model, ClaudeCodeChatModel(
            command=api_key, model=model, effort=effort,
            timeout_seconds=max(gen.timeout_seconds, self.min_timeout_seconds),
        ))


class FallbackProvider(AbstractLLMProvider):
    """Several providers tried in order (see app/llm/fallback.py); named after the first."""

    def __init__(self, providers: list[AbstractLLMProvider]) -> None:
        from app.llm.fallback import FallbackChatModel

        self._providers = providers
        self._chat_model = FallbackChatModel(models=[p.get_chat_model() for p in providers],
                                             names=[p.describe() for p in providers])

    def get_chat_model(self) -> BaseChatModel:
        return self._chat_model

    def get_provider_name(self) -> str:
        return self._providers[0].get_provider_name()

    def get_model_name(self) -> str:
        return self._providers[0].get_model_name()

    def describe(self) -> str:
        return " → ".join(p.describe() for p in self._providers)


class AnthropicProvider(_LangChainProvider):
    """Anthropic (Claude) via langchain-anthropic."""

    provider_name = "Anthropic"

    def __init__(self, api_key: str, model: str, gen: LLMGenerationConfig) -> None:
        from langchain_anthropic import ChatAnthropic

        super().__init__(model, ChatAnthropic(
            api_key=api_key,
            model=model,
            temperature=gen.temperature,
            max_tokens=gen.max_tokens,
            timeout=gen.timeout_seconds,
            max_retries=gen.max_retries,
        ))


class GeminiProvider(_LangChainProvider):
    """Google Gemini via langchain-google-genai."""

    provider_name = "Google Gemini"

    def __init__(self, api_key: str, model: str, gen: LLMGenerationConfig) -> None:
        from langchain_google_genai import ChatGoogleGenerativeAI

        super().__init__(model, ChatGoogleGenerativeAI(
            google_api_key=api_key,
            model=model,
            temperature=gen.temperature,
            max_output_tokens=gen.max_tokens,
            timeout=gen.timeout_seconds,
            max_retries=gen.max_retries,
        ))
