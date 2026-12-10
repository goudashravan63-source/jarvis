"""The terminal front end: prints the reply as it streams, shows errors politely."""

import io

import pytest

from brain.__main__ import run_turn
from brain.chat import BrainError

pytestmark = pytest.mark.anyio


class FakeBrain:
    def __init__(self, pieces, error: str | None = None) -> None:
        self.pieces, self.error = pieces, error

    async def reply(self, text):
        for piece in self.pieces:
            yield piece
        if self.error:
            raise BrainError(self.error)


async def test_prints_the_reply():
    out = io.StringIO()
    await run_turn(FakeBrain(["Hello, ", "sir."]), "hi", out)
    assert out.getvalue() == "Jarvis: Hello, sir.\n"


async def test_timing_shows_first_words_and_total():
    out = io.StringIO()
    await run_turn(FakeBrain(["ok"]), "hi", out, timing=True)
    assert "first words" in out.getvalue() and "total" in out.getvalue()


async def test_error_is_shown_not_raised():
    out = io.StringIO()
    await run_turn(FakeBrain([], error="The router is not running."), "hi", out)
    assert "The router is not running." in out.getvalue()
