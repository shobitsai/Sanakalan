"""The Claude Code provider: one `claude -p` call per request (the CLI is faked here)."""

import json
import subprocess

import pytest
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.llm import claude_code
from app.llm.claude_code import ClaudeCodeChatModel, ClaudeCodeError
from app.llm.factory import build_fast_provider, build_model_chain
from app.llm.base import LLMGenerationConfig
from app.llm.structured import ask_structured


class Verdict(BaseModel):
    score: int
    reason: str


@pytest.fixture
def cli(monkeypatch):
    """Records each CLI call; answers with `cli.reply` (a dict printed as JSON, or a CompletedProcess)."""

    class Fake:
        calls: list[dict] = []
        reply: object = {"type": "result", "subtype": "success", "is_error": False, "result": "Hello.",
                         "usage": {"input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 3}}

        def run(self, argv, input, env, **kwargs):
            system = None
            if "--system-prompt-file" in argv:
                with open(argv[argv.index("--system-prompt-file") + 1], encoding="utf-8") as handle:
                    system = handle.read()
            self.calls.append({"argv": argv, "input": input, "env": env, "system": system})
            if isinstance(self.reply, subprocess.CompletedProcess):
                return self.reply
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(self.reply), stderr="")

    fake = Fake()
    fake.calls = []
    monkeypatch.setattr(claude_code.subprocess, "run", fake.run)
    monkeypatch.setattr(claude_code.shutil, "which", lambda command: None)
    return fake


async def test_a_reply_is_one_cli_call_without_tools_or_inherited_logins(cli, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "someone-elses-session")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-for-the-cli")
    model = ClaudeCodeChatModel(model="haiku")
    answer = await model.ainvoke([SystemMessage(content="Be brief."), HumanMessage(content="Say hello.")])

    assert answer.text == "Hello."
    assert answer.usage_metadata["input_tokens"] == 15 and answer.usage_metadata["output_tokens"] == 3
    [call] = cli.calls
    argv = call["argv"]
    assert argv[:6] == ["claude", "-p", "--output-format", "json", "--model", "haiku"]
    assert argv[argv.index("--tools") + 1] == ""  # no tools at all
    assert {"--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"} <= set(argv)
    assert "--effort" not in argv  # quick edits: no effort setting
    assert (call["system"], call["input"]) == ("Be brief.", "Say hello.")
    # the CLI uses the user's own login, never credentials the backend process inherited
    assert not any(key.startswith(("ANTHROPIC_", "CLAUDE_CODE_")) for key in call["env"])


async def test_typed_answers_use_the_clis_json_schema_validation(cli):
    cli.reply = {**cli.reply, "result": "", "structured_output": {"score": 4, "reason": "clear"}}
    verdict, usage = await ask_structured(ClaudeCodeChatModel(effort="low"), Verdict,
                                          [HumanMessage(content="Rate it.")])
    assert verdict == Verdict(score=4, reason="clear") and usage.output_tokens == 3
    argv = cli.calls[0]["argv"]
    assert json.loads(argv[argv.index("--json-schema") + 1])["required"] == ["score", "reason"]
    assert argv[argv.index("--effort") + 1] == "low"


async def test_a_usage_limit_or_missing_cli_is_an_error_the_backups_can_take_over_from(cli):
    cli.reply = {"type": "result", "subtype": "success", "is_error": True, "result": "Claude usage limit reached"}
    with pytest.raises(ClaudeCodeError, match="usage limit"):
        await ClaudeCodeChatModel().ainvoke([HumanMessage(content="hi")])
    cli.reply = subprocess.CompletedProcess([], 1, stdout="", stderr="Invalid API key · Please run /login")
    with pytest.raises(ClaudeCodeError, match="/login"):
        await ClaudeCodeChatModel().ainvoke([HumanMessage(content="hi")])


def test_off_unless_enabled_then_sonnet_thinks_and_haiku_edits(make_settings):
    gen = LLMGenerationConfig(temperature=0, max_tokens=8192, timeout_seconds=60, max_retries=1)
    off = make_settings(OPENROUTER_API_KEY="", GEMINI_API_KEY="", GROQ_API_KEY="")
    assert build_model_chain(off, "claude_code", "sonnet", gen) is None  # not enabled → never used

    on = make_settings(OPENROUTER_API_KEY="", GEMINI_API_KEY="", GROQ_API_KEY="", LLM__CLAUDE_CODE__ENABLED="true",
                       LLM__REASONING_EFFORT="low", LLM__FAST__PROVIDER="claude_code", LLM__FAST__MODEL="haiku")
    thinker = build_model_chain(on, "claude_code", "sonnet", gen).get_chat_model()
    assert (thinker.model, thinker.effort, thinker.timeout_seconds) == ("sonnet", "low", 300)
    editor = build_fast_provider(on).get_chat_model()
    assert (editor.model, editor.effort) == ("haiku", None)
