"""
fallback.py — One chat model that tries several in order
============================================================
`FallbackChatModel` wraps an ordered list of chat models (e.g. Nemotron on
OpenRouter → Gemini → Groq). A call goes to the first; when it fails — a
quota or rate limit, an overloaded or timed-out server, a request too large
for that model, an empty answer — the next one gets the same call. Only when every model
fails is the error raised (the first model's, which says the most).

Works for both ways the app talks to models: plain replies (`ainvoke`) and
typed answers (`with_structured_output`, each model with its own schema
binding, chained with LangChain's `with_fallbacks`).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

logger = logging.getLogger(__name__)


def short_error(exc: BaseException, limit: int = 160) -> str:
    text = " ".join(str(exc).split())
    return f"{type(exc).__name__}: {text[:limit]}{'…' if len(text) > limit else ''}"


class EmptyAnswerError(Exception):
    """The model answered with no text and no tool call (e.g. it spent its whole allowance reasoning)."""


def is_empty(message: BaseMessage) -> bool:
    return not message.text.strip() and not getattr(message, "tool_calls", None)


class FallbackChatModel(BaseChatModel):
    """Chat models tried in order; `names` label them in the logs."""

    models: list[BaseChatModel]
    names: list[str]

    @property
    def _llm_type(self) -> str:
        return "fallback-chain"

    def _generate(self, messages: list[BaseMessage], stop: Optional[list[str]] = None,
                  run_manager: Optional[CallbackManagerForLLMRun] = None, **kwargs: Any) -> ChatResult:
        first: Optional[BaseException] = None
        for name, model in zip(self.names, self.models):
            try:
                message = model.invoke(messages, stop=stop, **kwargs)
                if is_empty(message):
                    raise EmptyAnswerError(f"{name} returned an empty answer")
                return ChatResult(generations=[ChatGeneration(message=message)])
            except Exception as exc:
                first = first or exc
                logger.warning("%s failed (%s) — trying the next model", name, short_error(exc))
        assert first is not None
        raise first

    async def _agenerate(self, messages: list[BaseMessage], stop: Optional[list[str]] = None,
                         run_manager: Optional[AsyncCallbackManagerForLLMRun] = None, **kwargs: Any) -> ChatResult:
        first: Optional[BaseException] = None
        for name, model in zip(self.names, self.models):
            try:
                message = await model.ainvoke(messages, stop=stop, **kwargs)
                if is_empty(message):
                    raise EmptyAnswerError(f"{name} returned an empty answer")
                return ChatResult(generations=[ChatGeneration(message=message)])
            except Exception as exc:
                first = first or exc
                logger.warning("%s failed (%s) — trying the next model", name, short_error(exc))
        assert first is not None
        raise first

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Runnable:  # type: ignore[override]
        chains = [model.with_structured_output(schema, **kwargs) for model in self.models]
        return chains[0].with_fallbacks(chains[1:]) if len(chains) > 1 else chains[0]
