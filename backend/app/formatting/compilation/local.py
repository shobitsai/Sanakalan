"""local.py — Compile with a TeX engine installed on this machine."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from app.formatting.compilation.base import LatexCompiler
from app.formatting.compilation.log_parser import parse_latex_log
from app.formatting.compilation.models import CompileResult, CompilerCapabilities
from app.formatting.errors import CompilerUnavailableError
from app.formatting.process import run_process
from app.journals.models import TexEngine


class LocalLatexCompiler(LatexCompiler):
    def __init__(self, engine_paths: dict[str, str], passes: int, timeout_seconds: int, pandoc_path: str = "pandoc") -> None:
        self._engine_paths = engine_paths  # engine name → executable
        self._pandoc = pandoc_path
        self._passes = passes
        self._timeout = timeout_seconds

    async def compile(self, source: str, engine: TexEngine) -> CompileResult:
        executable = self._engine_paths.get(engine, engine)
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "paper.tex").write_text(source, encoding="utf-8")
            log, exit_code = "", None
            for number in range(1, self._passes + 1):
                try:
                    process = await run_process([executable, "-interaction=nonstopmode", "-file-line-error", "paper.tex"],
                                                cwd=tmpdir, timeout=self._timeout)
                except FileNotFoundError as exc:
                    raise CompilerUnavailableError(
                        f"TeX engine '{executable}' is not installed. Install TeX Live or set "
                        "compiler.backend='remote' in config.py."
                    ) from exc
                except TimeoutError:
                    return CompileResult(success=False, log=log, timed_out=True,
                                         diagnostics=parse_latex_log(log))
                log += f"\n=== Pass {number} ===\n" + process.output
                exit_code = process.returncode
                if exit_code != 0:
                    break
            pdf_path = Path(tmpdir, "paper.pdf")
            pdf = pdf_path.read_bytes() if pdf_path.exists() else None
            return CompileResult(
                success=exit_code == 0 and pdf is not None,
                pdf=pdf,
                log=log,
                diagnostics=parse_latex_log(log),
            )

    async def capabilities(self, document_classes: list[str]) -> CompilerCapabilities:
        engines = [name for name, path in self._engine_paths.items() if shutil.which(path)]
        if not engines:
            return CompilerCapabilities(available=False, error="No TeX engine is installed on this machine")
        classes = {name: await self._class_installed(name) for name in document_classes}
        return CompilerCapabilities(available=True, engines=engines, pandoc=shutil.which(self._pandoc) is not None,
                                    classes=classes)

    @staticmethod
    async def _class_installed(document_class: str) -> bool:
        if not shutil.which("kpsewhich"):
            return False
        process = await run_process(["kpsewhich", f"{document_class}.cls"], timeout=30)
        return process.returncode == 0 and bool(process.output.strip())
