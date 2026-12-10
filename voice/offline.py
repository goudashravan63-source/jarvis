"""The parts that work with no internet: local Whisper, and starting the Ollama server."""

import asyncio
import logging
import os
import shutil
import socket
import subprocess
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

from brain.chat import BrainError

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "data" / "models"
LANGUAGES = ("en", "hi", "te")  # the owner speaks only these; guessing others goes wrong


@cache
def _model() -> Any:
    # the fast-transfer add-on can stall for ever on a home connection
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from faster_whisper import WhisperModel

    name = os.environ.get("JARVIS_WHISPER_MODEL", "").strip() or "small"
    options = {"device": "cpu", "compute_type": "int8", "download_root": str(MODELS)}
    try:
        return WhisperModel(name, local_files_only=True, **options)
    except Exception:  # not downloaded yet: needs the internet once
        return WhisperModel(name, **options)


def _words(pcm: bytes) -> str:
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    model = _model()
    language, _, scores = model.detect_language(audio)
    if language not in LANGUAGES:
        language = max(LANGUAGES, key=dict(scores).get)
    segments, _ = model.transcribe(audio, language=language, beam_size=1)
    return " ".join(segment.text.strip() for segment in segments).strip()


async def transcribe(pcm: bytes) -> str:
    try:
        return await asyncio.to_thread(_words, pcm)
    except Exception as exc:
        logging.getLogger("jarvis").exception("offline speech-to-text failed")
        raise BrainError("I could not turn that into text, even offline.") from exc


def prepare() -> None:
    """Fetch and load the model ahead of time, so it is there when the internet is not."""
    try:
        _model()
    except Exception:
        logging.getLogger("jarvis").warning("offline speech model is not available yet")


def _ollama_running() -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", 11434)) == 0


def start_ollama(
    is_running: Callable[[], bool] = _ollama_running,
    find: Callable[[str], str | None] = shutil.which,
    spawn: Callable[..., Any] = subprocess.Popen,
) -> None:
    program = find("ollama")
    if not program or is_running():
        return
    try:
        spawn(
            [program, "serve"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        logging.getLogger("jarvis").warning("could not start Ollama")
