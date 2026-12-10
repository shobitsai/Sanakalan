"""
process.py — Run a local tool (TeX engine, kpsewhich, pandoc) without blocking the event loop
================================================================================================
The process runs in a worker thread, not through asyncio's subprocess API:
on Windows the app uses the selector event loop (psycopg needs it), and that
loop cannot start subprocesses. A thread works with every event loop.
"""

from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    output: str  # stdout and stderr together


async def run_process(args: list[str], cwd: Optional[str] = None, timeout: Optional[float] = None) -> ProcessResult:
    """Run `args`; FileNotFoundError if the program is missing, TimeoutError if it overruns (it is killed)."""

    def run() -> ProcessResult:
        try:
            completed = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"{args[0]} did not finish within {timeout}s") from exc
        return ProcessResult(completed.returncode, completed.stdout.decode("utf-8", errors="replace"))

    return await asyncio.to_thread(run)
