"""Text chat:  uv run python -m brain [--timing] ["a single question"]"""

import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any, TextIO

import httpx
from dotenv import load_dotenv

from brain.agent import HermesAgent
from brain.chat import Brain, BrainError

ROOT = Path(__file__).resolve().parent.parent


async def run_turn(brain: Any, text: str, out: TextIO, timing: bool = False) -> None:
    started = time.perf_counter()
    first: float | None = None
    out.write("Jarvis: ")
    out.flush()
    try:
        async for piece in brain.reply(text):
            first = first or time.perf_counter() - started
            out.write(piece)
            out.flush()
    except BrainError as exc:
        out.write(f"(problem) {exc}")
    out.write("\n")
    if timing and first is not None:
        out.write(f"  [first words {first:.2f}s, total {time.perf_counter() - started:.2f}s]\n")


async def chat(args: list[str]) -> None:
    timing = "--timing" in args
    question = " ".join(a for a in args if a != "--timing")
    port = int(os.environ.get("JARVIS_ROUTER_PORT", "8765"))
    timeout = httpx.Timeout(90.0, connect=3.0)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/v1/", timeout=timeout) as c:
        brain = Brain(c, HermesAgent())
        if question:
            await run_turn(brain, question, sys.stdout, timing)
            return
        print("Jarvis is ready. Type 'exit' to leave.")
        while True:
            try:
                text = (await asyncio.to_thread(input, "You: ")).strip()
            except EOFError:
                return
            if text.lower() in {"exit", "quit"}:
                return
            if text:
                await run_turn(brain, text, sys.stdout, timing)


def main() -> None:
    load_dotenv(ROOT / ".env")
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        asyncio.run(chat(sys.argv[1:]))
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
