"""
claude_code.py — Claude through the local Claude Code CLI (`claude -p`)
==========================================================================
For local testing on a machine where the user has installed Claude Code and
logged in: every request runs `claude -p` once, with no tools, no MCP
servers, no slash commands and no saved session, and reads the JSON it
prints. Typed answers use the CLI's own `--json-schema` validation.

Not for reported metrics: the model version, sampling and usage limits are
those of the user's Claude plan, not fixed API settings.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Optional

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel

# the child must use the user's own Claude Code login — never credentials inherited from the process
# that started the backend (e.g. a desktop app's private session)
_INHERITED_AUTH = ("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE")
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


class ClaudeCodeError(RuntimeError):
    """`claude -p` failed (not installed, not logged in, usage limit, timeout, error result)."""


class ClaudeCodeChatModel(BaseChatModel):
    """A LangChain chat model backed by `claude -p --output-format json`."""

    command: str = "claude"
    model: str = "sonnet"
    effort: Optional[str] = None  # low | medium | high (None: the CLI's default)
    timeout_seconds: int = 300

    @property
    def _llm_type(self) -> str:
        return "claude-code"

    # ── one CLI call ──────────────────────────────────────────

    def _argv(self, system_file: Optional[str], schema: Optional[dict]) -> list[str]:
        argv = [self.command, "-p", "--output-format", "json", "--model", self.model, "--tools", "",
                "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"]
        if self.effort:
            argv += ["--effort", self.effort]
        if system_file:
            argv += ["--system-prompt-file", system_file]
        if schema is not None:
            argv += ["--json-schema", json.dumps(schema)]
        return argv

    def _call(self, messages: list[BaseMessage], schema: Optional[dict] = None) -> dict:
        system = "\n\n".join(m.text for m in messages if isinstance(m, SystemMessage))
        prompt = _conversation([m for m in messages if not isinstance(m, SystemMessage)])
        env = {k: v for k, v in os.environ.items() if not k.startswith(_INHERITED_AUTH)}
        system_file = None
        try:
            if system:  # a file: system prompts can be longer than a Windows command line allows
                with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as handle:
                    handle.write(system)
                    system_file = handle.name
            argv = self._argv(system_file, schema)
            argv[0] = shutil.which(self.command) or self.command  # finds claude.exe or npm's claude.cmd
            try:
                done = subprocess.run(argv, input=prompt, capture_output=True,
                                      text=True, encoding="utf-8", timeout=self.timeout_seconds, env=env)
            except FileNotFoundError as exc:
                raise ClaudeCodeError(f"'{self.command}' was not found — install Claude Code and log in "
                                      "(run `claude` once), or set LLM__CLAUDE_CODE__COMMAND") from exc
            except subprocess.TimeoutExpired as exc:
                raise ClaudeCodeError(f"claude -p took longer than {self.timeout_seconds}s") from exc
        finally:
            if system_file:
                os.unlink(system_file)
        return _result(done)

    @staticmethod
    def _message(result: dict) -> AIMessage:
        usage = result.get("usage") or {}
        tokens_in = sum(int(usage.get(k) or 0) for k in
                        ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        tokens_out = int(usage.get("output_tokens") or 0)
        return AIMessage(content=str(result.get("result") or ""),
                         usage_metadata={"input_tokens": tokens_in, "output_tokens": tokens_out,
                                         "total_tokens": tokens_in + tokens_out},
                         response_metadata={"model_name": ", ".join(result.get("modelUsage") or {}) or "claude-code",
                                            "cost_usd": result.get("total_cost_usd")})

    # ── LangChain interface ───────────────────────────────────

    def _generate(self, messages: list[BaseMessage], stop: Optional[list[str]] = None,
                  run_manager: Optional[CallbackManagerForLLMRun] = None, **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._message(self._call(messages)))])

    async def _agenerate(self, messages: list[BaseMessage], stop: Optional[list[str]] = None,
                         run_manager: Optional[AsyncCallbackManagerForLLMRun] = None, **kwargs: Any) -> ChatResult:
        result = await asyncio.to_thread(self._call, messages)  # a thread: works under every event loop
        return ChatResult(generations=[ChatGeneration(message=self._message(result))])

    def with_structured_output(self, schema: Any, *, include_raw: bool = False, **kwargs: Any) -> Runnable:
        """Typed answers, validated by the CLI against the schema's JSON Schema (`--json-schema`)."""
        json_schema = schema.model_json_schema() if isinstance(schema, type) and issubclass(schema, BaseModel) \
            else schema

        async def ask(messages: Any) -> Any:
            messages = messages.to_messages() if hasattr(messages, "to_messages") else list(messages)
            result = await asyncio.to_thread(self._call, messages, json_schema)
            raw = self._message(result)
            parsed, error = None, None
            try:
                parsed = _parse(result, schema)
            except Exception as exc:  # noqa: BLE001 — reported like LangChain's parsers do
                error = exc
            if include_raw:
                return {"raw": raw, "parsed": parsed, "parsing_error": error}
            if error is not None:
                raise error
            return parsed

        return RunnableLambda(ask)


def _conversation(messages: list[BaseMessage]) -> str:
    if len(messages) == 1:
        return messages[0].text
    return "\n\n".join(f"{'Assistant' if isinstance(m, AIMessage) else 'User'}: {m.text}" for m in messages)


def _result(done: subprocess.CompletedProcess) -> dict:
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError:
        detail = (done.stderr or done.stdout or "").strip()[:400]
        raise ClaudeCodeError(f"claude -p failed (exit {done.returncode}): {detail or 'no output'}") from None
    if done.returncode != 0 or result.get("is_error") or result.get("subtype", "success") != "success":
        raise ClaudeCodeError(f"claude -p failed: {str(result.get('result') or result.get('subtype'))[:400]}")
    return result


def _parse(result: dict, schema: Any) -> Any:
    data = result.get("structured_output")
    if data is None:  # older CLIs: the JSON is the text answer
        data = json.loads(_FENCE.sub("", str(result.get("result") or "").strip()))
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        return schema.model_validate(data)
    return data
