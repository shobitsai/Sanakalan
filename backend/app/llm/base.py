"""
base.py — Model-Agnostic LLM Provider Interface
==================================================
Shared infrastructure for every agent in Sankalan 2.0 (Formatting,
Humanisation, Revision, LLM Council). Agents depend ONLY on
`AbstractLLMProvider`, never on a concrete vendor SDK.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

from langchain_core.language_models.chat_models import BaseChatModel


@dataclass(frozen=True)
class LLMGenerationConfig:
    """Provider-independent generation parameters (sourced from config.py)."""

    temperature: float
    max_tokens: int
    timeout_seconds: int
    max_retries: int
    # how much a "thinking" model may reason before it answers (off, low, medium, high); None: its default.
    # Reasoning shares the output allowance — too much of it leaves an empty answer.
    reasoning_effort: Optional[str] = None


class AbstractLLMProvider(ABC):
    """
    Uniform interface over a LangChain chat model.

    The returned BaseChatModel supports `.ainvoke()`, `.astream()` and
    `.with_structured_output()` for typed (Pydantic) responses.
    """

    @abstractmethod
    def get_chat_model(self) -> BaseChatModel:
        """Return the configured LangChain chat model."""

    @abstractmethod
    def get_provider_name(self) -> str:
        """Human-readable provider name, e.g. 'Groq'."""

    @abstractmethod
    def get_model_name(self) -> str:
        """Model identifier, e.g. 'gpt-4o-mini'."""

    def describe(self) -> str:
        """'<Provider> (<model>)' — for logs and progress messages."""
        return f"{self.get_provider_name()} ({self.get_model_name()})"
