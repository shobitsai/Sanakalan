"""LLM provider factory — built purely from configuration."""

import dataclasses

import pytest

from app.llm import LLMGenerationConfig, build_llm_provider
from app.llm.factory import create_llm_provider
from app.llm.providers import GroqProvider


def test_requires_api_key_of_active_provider(make_settings):
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        build_llm_provider(make_settings())


def test_uses_configured_model_and_generation_params(make_settings):
    s = make_settings(
        GROQ_API_KEY="gsk-test",
        LLM__MODELS__GROQ="llama-test",
        LLM__TEMPERATURE="0.3",
        LLM__MAX_TOKENS="1234",
    )
    provider = build_llm_provider(s)
    assert isinstance(provider, GroqProvider)
    assert provider.describe() == "Groq (llama-test)"
    chat = provider.get_chat_model()
    assert chat.temperature == 0.3
    assert chat.max_tokens == 1234


def test_unknown_provider_rejected():
    gen = LLMGenerationConfig(temperature=0, max_tokens=1, timeout_seconds=1, max_retries=0)
    with pytest.raises(ValueError, match="Unknown LLM provider"):
        create_llm_provider("nope", "key", "model", gen)


# ── backup chain ──────────────────────────────────────────────────────────

from typing import Any  # noqa: E402

from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from langchain_core.runnables import RunnableLambda  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from app.llm.factory import build_model_chain  # noqa: E402
from app.llm.fallback import FallbackChatModel  # noqa: E402
from app.llm.providers import FallbackProvider, OpenRouterProvider  # noqa: E402
from app.llm.structured import ask_structured  # noqa: E402


class _Answer(BaseModel):
    verdict: str


class _Fake(BaseChatModel):
    reply: str = ""
    error: str = ""
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        self.calls += 1
        if self.error:
            raise RuntimeError(self.error)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.reply))])

    def with_structured_output(self, schema, **kwargs):  # type: ignore[override]
        def answer(_messages):
            self.calls += 1
            if self.error:
                raise RuntimeError(self.error)
            return {"raw": AIMessage(content=self.reply), "parsed": schema(verdict=self.reply), "parsing_error": None}
        return RunnableLambda(answer)


async def test_a_failing_model_hands_the_call_to_the_next():
    busy, backup = _Fake(error="429 rate limit"), _Fake(reply="from the backup")
    chain = FallbackChatModel(models=[busy, backup], names=["Nemotron", "Gemini"])
    assert (await chain.ainvoke([HumanMessage(content="hi")])).text == "from the backup"
    assert busy.calls == 1 and backup.calls == 1


async def test_when_every_model_fails_the_first_error_is_raised():
    chain = FallbackChatModel(models=[_Fake(error="429 first"), _Fake(error="503 second")], names=["a", "b"])
    with pytest.raises(RuntimeError, match="429 first"):
        await chain.ainvoke([HumanMessage(content="hi")])


async def test_typed_answers_fall_back_too():
    first, second = _Fake(error="413 too large"), _Fake(reply="fine")
    chain = FallbackChatModel(models=[first, second], names=["a", "b"])
    answer, _ = await ask_structured(chain, _Answer, [HumanMessage(content="hi")])
    assert answer.verdict == "fine" and first.calls == 1


def test_the_chain_is_nemotron_then_gemini_then_groq_and_skips_missing_keys(make_settings):
    gen = LLMGenerationConfig(temperature=0, max_tokens=100, timeout_seconds=180, max_retries=3)
    full = build_model_chain(make_settings(OPENROUTER_API_KEY="or-k", GEMINI_API_KEY="g-k", GROQ_API_KEY="gsk-k"),
                             "openrouter", "nvidia/nemotron-3.5-super-vl:free", gen)
    assert isinstance(full, FallbackProvider)
    assert full.describe() == ("OpenRouter (nvidia/nemotron-3.5-super-vl:free) → Google Gemini (gemini-3.5-flash) "
                               "→ Groq (openai/gpt-oss-120b)")
    nemotron = full._providers[0]
    assert isinstance(nemotron, OpenRouterProvider)
    assert nemotron.get_chat_model().max_retries == 1 and nemotron.get_chat_model().request_timeout == 90
    no_keys = {"OPENROUTER_API_KEY": "", "GEMINI_API_KEY": "", "GROQ_API_KEY": ""}  # env set above stays set
    only_groq = build_model_chain(make_settings(**{**no_keys, "GROQ_API_KEY": "gsk-k"}), "openrouter", "x", gen)
    assert isinstance(only_groq, GroqProvider)
    assert build_model_chain(make_settings(**no_keys), "openrouter", "x", gen) is None


async def test_an_empty_answer_counts_as_a_failure():
    thinker, backup = _Fake(reply="   "), _Fake(reply="an answer")
    chain = FallbackChatModel(models=[thinker, backup], names=["Nemotron", "Gemini"])
    assert (await chain.ainvoke([HumanMessage(content="hi")])).text == "an answer"


def test_nemotron_reasons_for_reasoning_jobs(make_settings):
    gen = LLMGenerationConfig(temperature=0, max_tokens=8192, timeout_seconds=60, max_retries=1)
    provider = build_model_chain(make_settings(OPENROUTER_API_KEY="or-k", GEMINI_API_KEY="", GROQ_API_KEY=""),
                                 "openrouter", "nvidia/nemotron-3.5-super-vl:free", gen)
    # a hard thinking budget (40% of the answer limit), so the answer always has room
    assert provider.get_chat_model().extra_body == {"reasoning": {"max_tokens": 3276}}
    low = build_model_chain(make_settings(OPENROUTER_API_KEY="or-k", LLM__REASONING_EFFORT="low"),
                            "openrouter", "m", dataclasses.replace(gen, max_tokens=1000))
    assert low.get_chat_model().extra_body == {"reasoning": {"max_tokens": 256}}  # never below a floor
    off = build_model_chain(make_settings(OPENROUTER_API_KEY="or-k", LLM__REASONING_EFFORT="off"),
                            "openrouter", "m", gen)
    assert off.get_chat_model().extra_body == {"reasoning": {"enabled": False}}


def test_quick_edits_use_flash_lite_then_nemotron_without_reasoning_then_groq(make_settings):
    from app.llm import build_fast_provider

    fast = build_fast_provider(make_settings(OPENROUTER_API_KEY="or-k", GEMINI_API_KEY="g-k", GROQ_API_KEY="gsk-k"))
    assert fast.describe() == ("Google Gemini (gemini-3.5-flash-lite) → OpenRouter (nvidia/nemotron-3.5-super-vl:free) "
                               "→ Groq (openai/gpt-oss-120b)")
    assert fast._providers[1].get_chat_model().extra_body == {"reasoning": {"enabled": False}}
