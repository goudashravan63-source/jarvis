import asyncio

import numpy as np
import pytest

from app.session import Session, wants_stop
from voice.listen import FRAME, Recorder

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "said",
    [
        "No, don't tell this.",
        "stop",
        "Jarvis stop talking",
        "Okay, that's enough, sir.",
        "I don\u2019t want this",
        "wait",
        "leave it",
        "no no stop",
        "रहने दो",
        "ఆపు",
    ],
)
def test_phrases_that_interrupt(said):
    assert wants_stop(said)


@pytest.mark.parametrize(
    "said",
    ["", "the bus will stop at the station", "no problem at all", "tell me more", "you know"],
)
def test_ordinary_words_do_not_interrupt(said):
    assert not wants_stop(said)


LOUD = np.full(FRAME, 1000, dtype=np.int16).tobytes()
QUIET = np.zeros(FRAME, dtype=np.int16).tobytes()


def recorder():
    return Recorder(lambda frame: float(frame.any()))


async def answering(said, loud_frames=5):
    """A session in the middle of a long answer, which then hears `said`."""
    events = []

    async def send(event):
        events.append(event)

    async def transcribe(pcm):
        return said

    session = Session(send, None, None, transcribe, recorder(), None, barge=recorder())
    session._turn = asyncio.create_task(asyncio.sleep(30))  # a long answer
    session._speaking = True
    session._state = "speaking"
    for chunk in [LOUD] * loud_frames + [QUIET] * 12:
        await session.audio(chunk)
    for _ in range(20):
        await asyncio.sleep(0)
    return session, events


async def test_saying_stop_cuts_the_answer_and_waits_for_the_next_question():
    session, events = await answering("no, don't tell this")
    assert session._turn.cancelled()
    assert {"type": "stop_audio"} in events
    assert events[-1] == {"type": "state", "state": "listening"}


async def test_other_talk_does_not_cut_the_answer():
    session, events = await answering("what a nice day")
    assert not session._turn.done()
    assert {"type": "stop_audio"} not in events
    session._turn.cancel()


async def test_a_long_sentence_is_not_even_transcribed():
    session, _ = await answering("stop", loud_frames=80)
    assert not session._turn.done()
    session._turn.cancel()
