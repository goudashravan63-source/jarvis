"""Run one Hermes turn (`hermes -z`). The text is a single argument and never meets a shell."""

import asyncio
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from brain.chat import BrainError


def default_command() -> list[str]:
    installed = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "bin" / "hermes.exe"
    program = shutil.which("hermes") or (str(installed) if installed.exists() else "hermes")
    return [program, "-z"]


class HermesAgent:
    def __init__(self, command: Sequence[str] | None = None, timeout: float = 90.0) -> None:
        self._command = list(command) if command else default_command()
        self._timeout = timeout

    async def __call__(self, text: str) -> str:
        if text.startswith("-"):
            text = " " + text  # otherwise it would be parsed as an option
        try:
            process = await asyncio.create_subprocess_exec(
                *self._command,
                text,
                stdin=subprocess.DEVNULL,  # it must never sit waiting for typed input
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
        except OSError as exc:
            raise BrainError(f"Hermes not found ({self._command[0]}).") from exc
        try:
            output, _ = await asyncio.wait_for(process.communicate(), self._timeout)
        except TimeoutError as exc:
            await _kill_tree(process)
            raise BrainError("Hermes took too long to answer.") from exc
        except asyncio.CancelledError:
            await _kill_tree(process)
            raise
        if process.returncode != 0:
            raise BrainError(f"Hermes failed (exit code {process.returncode}).")
        reply = output.decode("utf-8", errors="replace").strip()
        if not reply:
            raise BrainError("Hermes sent an empty reply.")
        return reply


async def _kill_tree(process: asyncio.subprocess.Process) -> None:
    """Kill the launcher and its children; on Windows the real work runs in a child process."""
    if sys.platform == "win32":
        killer = await asyncio.create_subprocess_exec(
            "taskkill",
            "/T",
            "/F",
            "/PID",
            str(process.pid),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        await killer.wait()
    else:
        process.kill()
    await process.wait()
