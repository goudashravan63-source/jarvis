import io
import wave

import httpx
import numpy as np
import pytest

from brain.chat import BrainError
from voice.listen import END_SILENCE, FRAME, NO_SPEECH, Recorder
from voice.speech import Voice, split_sentences, transcribe

LOUD = np.full(FRAME, 1000, dtype=np.int16)
QUIET = np.zeros(FRAME, dtype=np.int16)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def recorder():
    return Recorder(lambda frame: 1.0 if frame.any() else 0.0)


def test_sentence_ends_after_silence_and_keeps_pre_roll():
    r = recorder()
    r.feed(QUIET)
    assert r.feed(LOUD) == (False, b"")
    results = [r.feed(QUIET) for _ in range(END_SILENCE)]
    assert [done for done, _ in results] == [False] * (END_SILENCE - 1) + [True]
    assert len(results[-1][1]) == (1 + 1 + END_SILENCE) * FRAME * 2


def test_silence_gives_up_with_no_audio():
    r = recorder()
    results = [r.feed(QUIET) for _ in range(NO_SPEECH)]
    assert results[-1] == (True, b"")
    assert not any(done for done, _ in results[:-1])


def test_split_sentences():
    assert split_sentences("Done. Opening **Chrome**. Anyth") == (
        ["Done.", "Opening Chrome."],
        "Anyth",
    )
    assert split_sentences("It is 3.5 gig") == ([], "It is 3.5 gig")


@pytest.mark.anyio
async def test_transcribe_sends_a_wav_file():
    def handle(request):
        assert request.headers["authorization"] == "Bearer k"
        body = request.read()
        sound = body[body.index(b"RIFF") :]
        with wave.open(io.BytesIO(sound)) as wav:
            assert wav.getframerate() == 16000
        return httpx.Response(200, json={"text": " open chrome "})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        assert await transcribe(client, "k", LOUD.tobytes()) == "open chrome"
        with pytest.raises(BrainError):
            await transcribe(client, "", b"")


@pytest.mark.anyio
async def test_voice_caches_short_phrases_and_respects_the_cap(tmp_path):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, content=b"mp3")

    env = {"ELEVENLABS_API_KEY": "k", "ELEVENLABS_MONTHLY_CHARS": "20"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        voice = Voice(client, env, tmp_path)
        assert await voice.speak("Yes sir.") == b"mp3"
        assert await voice.speak("Yes sir.") == b"mp3"
        assert await voice.speak("This one is over the cap.") is None
    assert len(calls) == 1


@pytest.mark.anyio
async def test_voice_falls_back_without_key_or_credit(tmp_path):
    refuse = httpx.MockTransport(lambda request: httpx.Response(401))
    async with httpx.AsyncClient(transport=refuse) as client:
        assert await Voice(client, {}, tmp_path).speak("Hi.") is None
        voice = Voice(client, {"ELEVENLABS_API_KEY": "bad"}, tmp_path)
        assert await voice.speak("Hi.") is None
        assert "401" in voice.problem
