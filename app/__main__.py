"""Start Jarvis:  uv run python -m app   (the Electron window does this for you)."""

import asyncio
import contextlib
import logging
import os
import secrets
import socket
from pathlib import Path

import httpx
import uvicorn
from dotenv import load_dotenv

from app.server import create_app
from app.session import Session
from app.telegram import Telegram
from brain.assistant import Assistant
from brain.live import MODELS, VOICE, LiveBrain
from router.__main__ import DEFAULT_CONFIG, DEFAULT_LOG, build_router
from router.server import create_app as create_router_app
from safety.guard import Guard
from tools import reminders
from tools._bridge import BRIDGE
from tools.apps import warm_up
from tools.registry import load_tools
from voice import offline
from voice.listen import Recorder, WakeWord, silero
from voice.speech import Voice, transcribe

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
log = logging.getLogger("jarvis")

ABOUT_ME = """# Jarvis reads this file before every reply. Fill in what you like and save it.
# Empty lines and lines starting with # are ignored. Do not put passwords here.
Name:
Call me:
City:
I speak: English, Hindi, Telugu

People (name as saved in WhatsApp, and email if you want):
Brother:
Mom:
Best friend:

Favourite music:
Daily routine:
How you should talk to me:
Anything else:
"""


def _make_profile() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    if not (DATA / "about_me.md").exists():
        (DATA / "about_me.md").write_text(ABOUT_ME, encoding="utf-8")


async def _remind(sessions: set[Session], phone: Telegram | None) -> None:
    """Every second, deliver what is due. Nothing is taken while there is no way to say it."""
    told: set[asyncio.Task] = set()
    while True:
        await asyncio.sleep(1)
        if not sessions and not (phone and phone.ready):
            continue
        try:
            for text in reminders.due():
                for session in list(sessions):
                    task = asyncio.create_task(session.announce(text))
                    told.add(task)
                    task.add_done_callback(told.discard)
                sent = phone is not None and await phone.send(f"Reminder: {text}")
                if not sent and not sessions:
                    reminders.set_reminder(text, minutes=1)  # try again shortly
        except Exception:
            log.exception("reminder failed")


def _port_busy(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _server(app: object, port: int, host: str = "127.0.0.1") -> uvicorn.Server:
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    return uvicorn.Server(config)


async def run() -> None:
    port = int(os.environ.get("JARVIS_UI_PORT", "8766"))
    router_port = int(os.environ.get("JARVIS_ROUTER_PORT", "8765"))
    token = os.environ.get("JARVIS_TOKEN") or secrets.token_urlsafe(24)

    offline.start_ollama()
    router, usage = build_router(DEFAULT_CONFIG, os.environ, DEFAULT_LOG)
    configured = [p["name"] for p in router.status() if p["has_key"]]
    servers = []
    if not _port_busy(router_port):
        servers.append(_server(create_router_app(router, usage), router_port))

    async with (
        httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{router_port}/v1/",
            timeout=httpx.Timeout(90.0, connect=3.0),
        ) as llm,
        httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=4.0)) as web,
    ):
        tools = load_tools()
        ask_first = os.environ.get("JARVIS_CONFIRM", "on").strip().lower() != "off"
        voice = Voice(web, os.environ, DATA)
        indexing = asyncio.create_task(asyncio.to_thread(warm_up))  # so "open X" is instant
        whisper = asyncio.create_task(asyncio.to_thread(offline.prepare))
        try:
            wake = WakeWord()
            speech = silero()
        except Exception:
            log.exception("wake word unavailable")
            wake, speech = None, None

        _make_profile()
        try:
            BRIDGE.start()  # so the browser extension can connect before it is needed
        except OSError:
            log.warning("port %s is busy: the browser extension cannot connect", BRIDGE.port)
        guard = Guard(ask_first=ask_first)
        gemini = os.environ.get("GEMINI_API_KEY", "").strip()
        use_live = os.environ.get("JARVIS_VOICE_MODE", "live").strip().lower() != "classic"
        model = os.environ.get("JARVIS_LIVE_MODEL", "").strip()
        sessions: set[Session] = set()

        def assistant() -> Assistant:
            return Assistant(llm, tools, guard, DATA / "memory.md")

        def make_session(send: object) -> Session:
            # without the voice detector, treat every frame as speech and stop on the time limit
            brain = assistant()
            live = None
            if use_live and gemini:
                live = LiveBrain(
                    brain,
                    gemini,
                    (model, *MODELS) if model else MODELS,
                    os.environ.get("JARVIS_VOICE", "").strip() or VOICE,
                )
            return Session(
                send,
                brain,
                voice,
                lambda pcm: transcribe(
                    web, os.environ.get("GROQ_API_KEY", ""), pcm, offline.transcribe
                ),
                Recorder(speech or (lambda frame: 1.0)),
                wake,
                live,
                Recorder(silero()) if speech else None,
            )

        token_bot = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        phone = None
        if token_bot:
            chat = os.environ.get("TELEGRAM_CHAT_ID", "")
            phone = Telegram(web, token_bot, chat, assistant())

        hello = {
            "type": "hello",
            "voice": "live" if use_live and gemini else voice.name,
            "wake": wake is not None,
            "providers": configured,
        }
        app = create_app(make_session, hello, token, port, ROOT / "ui" / "renderer", sessions)
        # only the Docker image changes this; its port is still published to this computer alone
        servers.append(_server(app, port, os.environ.get("JARVIS_HOST", "127.0.0.1")))
        print(f"Jarvis is up: http://127.0.0.1:{port}/?token={token}", flush=True)
        background = [asyncio.create_task(_remind(sessions, phone))]
        if phone:
            background.append(asyncio.create_task(phone.run()))
        try:
            await asyncio.gather(indexing, whisper, *(s.serve() for s in servers))
        finally:
            for task in background:
                task.cancel()


def main() -> None:
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.WARNING)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()
