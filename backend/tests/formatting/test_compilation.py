"""Compilers, log parsing and DOCX conversion (no TeX install needed)."""

import asyncio
import base64
import json
import sys

import httpx
import pytest

from app.formatting.compilation.local import LocalLatexCompiler
from app.formatting.compilation.log_parser import parse_latex_log
from app.formatting.compilation.remote import RemoteLatexCompiler
from app.formatting.conversion.pandoc import RemotePandocConverter
from app.formatting.errors import CompilerUnavailableError, ConversionError
from app.formatting.process import run_process

SAMPLE_LOG = r"""
./paper.tex:14: Undefined control sequence.
l.14 \foo
./paper.tex:14: Undefined control sequence.
! LaTeX Error: File `sn-jnl.cls' not found.
LaTeX Warning: Citation `smith2020' on page 1 undefined on input line 20.
LaTeX Warning: Reference `fig:1' on page 2 undefined on input line 31.
Overfull \hbox (12.0pt too wide) in paragraph at lines 40--41
Overfull \hbox (3.0pt too wide) in paragraph at lines 50--51
Output written on paper.pdf (3 pages, 51234 bytes).
"""


def test_log_parser_extracts_diagnostics():
    d = parse_latex_log(SAMPLE_LOG)
    assert [(e.line, e.message) for e in d.errors][:1] == [(14, "Undefined control sequence.")]
    assert len([e for e in d.errors if e.message == "Undefined control sequence."]) == 1  # de-duplicated
    assert d.missing_files == ["sn-jnl.cls"]
    assert d.undefined_citations == ["smith2020"]
    assert d.undefined_references == ["fig:1"]
    assert d.overfull_boxes == 2
    assert d.page_count == 3


def test_only_the_final_pass_describes_the_output():
    """Citations are undefined on pass 1 and resolved on pass 2 — not a problem."""
    log = (
        "\n=== Pass 1 ===\nLaTeX Warning: Citation `smith2020' on page 1 undefined.\n"
        "Output written on paper.pdf (3 pages, 1 bytes).\n"
        "=== Pass 2 ===\nOutput written on paper.pdf (4 pages, 1 bytes).\n"
    )
    d = parse_latex_log(log)
    assert d.undefined_citations == [] and d.page_count == 4


def test_log_parser_clean_log():
    d = parse_latex_log("Output written on paper.pdf (1 page, 10 bytes).")
    assert d.errors == [] and d.page_count == 1


def _transport(payload: dict, status: int = 200):
    return httpx.MockTransport(lambda request: httpx.Response(status, json=payload))


async def test_remote_compiler_sends_engine():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"success": False, "log_output": ""})

    await RemoteLatexCompiler("http://svc", 2, 30, transport=httpx.MockTransport(handler)).compile("x", "pdflatex")
    assert (seen["engine"], seen["passes"]) == ("pdflatex", 2)


async def test_remote_compiler_success():
    compiler = RemoteLatexCompiler("http://svc", 2, 30, transport=_transport({
        "success": True, "pdf_base64": base64.b64encode(b"%PDF-1.7").decode(),
        "log_output": "Output written on paper.pdf (2 pages, 1 bytes).",
    }))
    result = await compiler.compile(r"\documentclass{article}", "lualatex")
    assert result.success and result.pdf == b"%PDF-1.7"
    assert result.diagnostics.page_count == 2
    assert "pdf" not in result.model_dump()  # bytes never leak into JSON


async def test_remote_compiler_failure_has_summary():
    compiler = RemoteLatexCompiler("http://svc", 2, 30, transport=_transport({
        "success": False, "log_output": "! LaTeX Error: File `sn-jnl.cls' not found.",
    }))
    result = await compiler.compile("x", "lualatex")
    assert not result.success and result.summary == "Missing LaTeX file(s): sn-jnl.cls"


async def test_remote_compiler_unreachable():
    def refuse(request):
        raise httpx.ConnectError("refused")

    compiler = RemoteLatexCompiler("http://svc", 1, 5, transport=httpx.MockTransport(refuse))
    with pytest.raises(CompilerUnavailableError, match="unreachable"):
        await compiler.compile("x", "lualatex")


async def test_local_compiler_reports_missing_engine():
    with pytest.raises(CompilerUnavailableError, match="not installed"):
        await LocalLatexCompiler({"lualatex": "definitely-not-a-tex-engine"}, 1, 5).compile("x", "lualatex")


def test_tools_run_on_the_selector_event_loop():
    """On Windows the app runs on the selector loop (psycopg needs it), which cannot spawn asyncio subprocesses."""

    async def run():
        ok = await run_process([sys.executable, "-c", "print('hello')"], timeout=30)
        with pytest.raises(TimeoutError):
            await run_process([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5)
        with pytest.raises(FileNotFoundError):
            await run_process(["definitely-not-a-program"])
        return ok

    result = asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
    assert (result.returncode, result.output.strip()) == (0, "hello")

async def test_remote_docx_conversion():
    ok = RemotePandocConverter("http://svc", 30, transport=_transport(
        {"success": True, "docx_base64": base64.b64encode(b"PK docx").decode(), "log_output": ""}))
    assert await ok.to_docx("x") == b"PK docx"
    failing = RemotePandocConverter("http://svc", 30, transport=_transport(
        {"success": False, "log_output": "parse error"}))
    with pytest.raises(ConversionError, match="parse error"):
        await failing.to_docx("x")
