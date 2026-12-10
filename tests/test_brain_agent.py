"""Running Hermes as a subprocess, with Python standing in for the hermes command."""

import sys

import pytest

from brain.agent import HermesAgent
from brain.chat import BrainError

pytestmark = pytest.mark.anyio


def fake(script: str, **kwargs) -> HermesAgent:
    return HermesAgent(command=[sys.executable, "-c", script], **kwargs)


async def test_returns_what_hermes_prints():
    agent = fake("print('  Noted, sir.  ')")
    assert await agent("remember x") == "Noted, sir."


async def test_text_is_passed_as_one_argument_never_through_a_shell():
    agent = fake("import sys; print(sys.argv[-1])")
    text = 'say "hi" & del * ; $(x)'
    assert await agent(text) == text


async def test_text_starting_with_a_dash_is_not_read_as_an_option():
    agent = fake("import sys; print(repr(sys.argv[-1]))")
    assert await agent("-rf") == "' -rf'"


async def test_non_zero_exit_is_a_clear_error():
    with pytest.raises(BrainError, match="exit code 3"):
        await fake("import sys; sys.exit(3)")("x")


async def test_empty_answer_is_an_error():
    with pytest.raises(BrainError):
        await fake("pass")("x")


async def test_timeout_kills_the_process():
    with pytest.raises(BrainError, match="too long"):
        await fake("import time; time.sleep(30)", timeout=1)("x")


async def test_missing_program_is_a_clear_error():
    with pytest.raises(BrainError, match="not found"):
        await HermesAgent(command=["definitely-not-a-program-xyz"])("x")
