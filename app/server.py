"""The local web server the interface connects to. Localhost only, token and Origin checked."""

import asyncio
import contextlib
import hmac
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from app.session import Session, parse

MakeSession = Callable[[Callable[[dict[str, Any]], Any]], Session]


def create_app(
    make_session: MakeSession,
    hello: dict[str, Any],
    token: str,
    port: int,
    web: Path,
    sessions: set[Session] | None = None,
) -> FastAPI:
    app = FastAPI(title="Jarvis", docs_url=None, redoc_url=None, openapi_url=None)
    origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        # This socket can control the laptop: no other web page may open it.
        if socket.headers.get("origin") not in origins or not hmac.compare_digest(
            socket.query_params.get("token", "").encode(), token.encode()
        ):
            await socket.close(code=1008)
            return
        await socket.accept()
        lock = asyncio.Lock()

        async def send(event: dict[str, Any]) -> None:
            async with lock:
                with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                    await socket.send_json(event)

        session = make_session(send)
        await send(hello)
        if sessions is not None:
            sessions.add(session)  # for reminders
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if message.get("bytes"):
                    await session.audio(message["bytes"])
                elif message.get("text"):
                    await session.message(parse(message["text"]))
        except WebSocketDisconnect:
            pass
        finally:
            if sessions is not None:
                sessions.discard(session)
            await session.close()

    app.mount("/", StaticFiles(directory=web, html=True, check_dir=False), name="ui")
    return app
