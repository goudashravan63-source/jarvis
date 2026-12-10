"""Speech-to-text (Whisper: Groq, else local) and text-to-speech (ElevenLabs, else Windows)."""

import hashlib
import io
import json
import re
import time
import wave
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from pathlib import Path

import httpx

from brain.chat import BrainError

STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
STT_MODEL = "whisper-large-v3"  # better Telugu/Hindi than turbo
TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech"
TTS_MODEL = "eleven_flash_v2_5"  # lowest latency, half the credits
DEFAULT_VOICE = "JBFqnCBsd6RMkjVDRZzb"  # "George", a premade British voice
CACHE_LIMIT = 80  # only short, repeatable phrases are kept on disk


async def transcribe(
    client: httpx.AsyncClient,
    key: str,
    pcm: bytes,
    local: Callable[[bytes], Awaitable[str]] | None = None,
) -> str:
    """Groq first. With no key, no internet or no free quota, `local` takes over."""
    try:
        return await _groq(client, key, pcm)
    except BrainError:
        if local is None:
            raise
        return await local(pcm)


async def _groq(client: httpx.AsyncClient, key: str, pcm: bytes) -> str:
    if not key:
        raise BrainError("Voice input needs GROQ_API_KEY in .env.")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm)
    try:
        response = await client.post(
            STT_URL,
            headers={"authorization": f"Bearer {key}"},
            files={"file": ("speech.wav", buffer.getvalue(), "audio/wav")},
            data={"model": STT_MODEL, "response_format": "verbose_json"},
        )
        response.raise_for_status()
        body = response.json()
        if str(body.get("language", "")).lower() == "urdu":  # spoken Hindi, wrong script
            response = await client.post(
                STT_URL,
                headers={"authorization": f"Bearer {key}"},
                files={"file": ("speech.wav", buffer.getvalue(), "audio/wav")},
                data={"model": STT_MODEL, "response_format": "json", "language": "hi"},
            )
            response.raise_for_status()
            body = response.json()
        return str(body.get("text", "")).strip()
    except (httpx.HTTPError, ValueError) as exc:
        raise BrainError("I could not turn that into text. Check the internet.") from exc


class Voice:
    """ElevenLabs with a disk cache and a monthly character cap. None means: use Windows voice."""

    def __init__(self, client: httpx.AsyncClient, env: Mapping[str, str], data: Path) -> None:
        self._client = client
        self._key = env.get("ELEVENLABS_API_KEY", "").strip()
        self._voice = env.get("ELEVENLABS_VOICE_ID", "").strip() or DEFAULT_VOICE
        self._limit = int(env.get("ELEVENLABS_MONTHLY_CHARS", "") or 10000)
        self._cache = data / "tts_cache"
        self._usage = data / "tts_usage.json"
        self._benched_until = 0.0
        self.problem = ""

    @property
    def name(self) -> str:
        return "elevenlabs" if self._key else "system"

    async def speak(self, text: str) -> bytes | None:
        if not self._key:
            return None
        digest = hashlib.sha256(f"{self._voice}|{TTS_MODEL}|{text}".encode()).hexdigest()[:32]
        cached = self._cache / f"{digest}.mp3"
        if cached.exists():
            return cached.read_bytes()
        if time.monotonic() < self._benched_until or self._used() + len(text) > self._limit:
            return None
        try:
            response = await self._client.post(
                f"{TTS_URL}/{self._voice}/stream",
                params={"output_format": "mp3_44100_64"},
                headers={"xi-api-key": self._key},
                json={"text": text, "model_id": TTS_MODEL},
                timeout=8.0,
            )
        except httpx.HTTPError:
            return self._bench(60, "ElevenLabs is unreachable")
        if response.status_code != 200 or not response.content:
            wait = 3600 if response.status_code in (401, 402, 403) else 60
            return self._bench(wait, f"ElevenLabs refused ({response.status_code})")
        self._count(len(text))
        if len(text) <= CACHE_LIMIT:
            self._cache.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(response.content)
        return response.content

    def _bench(self, seconds: int, why: str) -> None:
        self._benched_until = time.monotonic() + seconds
        self.problem = f"{why}; using the Windows voice."

    def _used(self) -> int:
        try:
            return int(json.loads(self._usage.read_text())[f"{datetime.now():%Y-%m}"])
        except OSError, ValueError, KeyError, TypeError:
            return 0

    def _count(self, characters: int) -> None:
        total = self._used() + characters
        self._usage.parent.mkdir(parents=True, exist_ok=True)
        self._usage.write_text(json.dumps({f"{datetime.now():%Y-%m}": total}))
        if total >= self._limit * 0.8:
            self.problem = f"ElevenLabs: {total} of {self._limit} characters used this month."


_SENTENCE = re.compile(r"(?<=[.!?:।])\s+|\n+")


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """Complete sentences ready to be spoken, and the unfinished rest."""
    parts = _SENTENCE.split(buffer)
    return [clean(p) for p in parts[:-1] if clean(p)], parts[-1]


def clean(text: str) -> str:
    """Drop markdown marks so they are not read aloud."""
    return re.sub(r"[*_`#>|]+", "", text).strip()
