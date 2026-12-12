"""
structured.py — Typed (Pydantic) answers from any chat model, robustly
=========================================================================
`ask_structured` asks a chat model for an answer of a Pydantic type and

* retries once when the answer is malformed (prose instead of JSON, a
  schema mismatch) — other errors (network, quota, auth) are raised;
* recovers the answer when a provider rejected it only for its form
  (Groq: a wrong tool name, or the bare list without a tool call);
* counts the tokens the calls used, for budgets.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional, Sequence, TypeVar

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens


class StructuredOutputError(Exception):
    """The model's answers could not be read as the requested type."""


async def ask_structured(
    chat_model: BaseChatModel, schema: type[T], messages: Sequence[Any], attempts: int = 2
) -> tuple[T, Usage]:
    """The model's answer as `schema`, and the tokens used (see the module docstring)."""
    runnable = chat_model.with_structured_output(schema, include_raw=True)
    usage = Usage()
    problem: Any = None
    for _ in range(attempts):
        try:
            answer = await runnable.ainvoke(list(messages))
        except Exception as exc:
            if not is_malformed_output(exc):
                raise
            recovered = recover(exc, schema)
            if recovered is not None:
                return recovered, usage
            problem = exc
            logger.warning("Malformed %s answer (%s); asking again", schema.__name__, _short(exc))
            continue
        parsed, raw, error = _unpack(answer)
        usage.add(_usage(raw))
        if parsed is not None:
            try:
                return (parsed if isinstance(parsed, schema) else schema.model_validate(parsed)), usage
            except ValidationError as exc:
                error = exc
        problem = error or "empty answer"
        logger.warning("Unreadable %s answer (%s); asking again", schema.__name__, _short(problem))
    raise StructuredOutputError(f"The model's answer could not be read: {_short(problem)}")


def is_malformed_output(exc: BaseException) -> bool:
    """True for errors about the FORM of an answer (worth asking again), not network/quota/auth errors."""
    text = str(exc)
    return ("tool_use_failed" in text or "output_parse_failed" in text or "Failed to parse tool call" in text
            or type(exc).__name__ in {"OutputParserException", "ValidationError"})


def recover(exc: BaseException, schema: type[T]) -> Optional[T]:
    """The answer from a generation the provider rejected only for its form (Groq's `failed_generation`)."""
    body = getattr(exc, "body", None)
    generation = body.get("error", {}).get("failed_generation") if isinstance(body, dict) else None
    if not isinstance(generation, str):
        return None
    try:
        data = _xml_tool_call(generation) if generation.lstrip().startswith("<") else json.loads(generation)
        if data is None:
            return None
        data = data.get("arguments", data) if isinstance(data, dict) else data
        data = json.loads(data) if isinstance(data, str) else data
        if isinstance(data, list):  # the bare list a one-list schema wraps
            fields = list(schema.model_fields)
            if len(fields) != 1:
                return None
            data = {fields[0]: data}
        return schema.model_validate(data)
    except (ValueError, TypeError, AttributeError):
        return None


def _xml_tool_call(text: str) -> Optional[dict[str, Any]]:
    """Arguments of an XML-style tool call: <tool_call><function=x><parameter=name>value</parameter>..."""
    found = re.findall(r"<parameter=([\w-]+)>\s*(.*?)\s*</parameter>", text, re.S)
    if not found:
        return None
    data: dict[str, Any] = {}
    for name, value in found:
        try:
            data[name] = json.loads(value)
        except ValueError:
            data[name] = value
    return data


def _unpack(answer: Any) -> tuple[Any, Any, Any]:
    """(parsed, raw message, parsing error) from an include_raw answer (or a plain parsed answer)."""
    if isinstance(answer, dict) and "parsed" in answer:
        return answer.get("parsed"), answer.get("raw"), answer.get("parsing_error")
    return answer, None, None


def _usage(raw: Any) -> Usage:
    meta = getattr(raw, "usage_metadata", None) or {}
    return Usage(int(meta.get("input_tokens") or 0), int(meta.get("output_tokens") or 0))


def _short(problem: Any, limit: int = 300) -> str:
    text = str(problem)
    return text if len(text) <= limit else text[:limit] + "..."
