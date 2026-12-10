"""The line to the browser extension: a WebSocket on this computer only.

Web pages can also try 127.0.0.1, so a caller must be an extension and know the token that
is written into the extension's own folder.
"""

import itertools
import json
import os
import queue
import secrets
import threading
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import Server, ServerConnection, serve

from safety.redact import ROOT

PORT = 8767  # the extension has the same number
CALL_SECONDS = 25.0


class Bridge:
    def __init__(
        self, port: int = PORT, token_file: Path = ROOT / "extension" / "token.json"
    ) -> None:
        self.port = port
        self.token_file = token_file
        self._token = ""
        self._server: Server | None = None
        self._link: ServerConnection | None = None
        self._joined = threading.Event()
        self._waiting: dict[int, queue.Queue] = {}
        self._ids = itertools.count(1)

    @property
    def connected(self) -> bool:
        return self._link is not None

    def wait_connected(self, seconds: float) -> bool:
        return self._joined.wait(seconds)

    def start(self) -> None:
        if self._server:
            return
        self._token = _token(self.token_file)
        self._server = serve(
            self._handle,
            "127.0.0.1",
            self.port,
            process_request=self._check,
            max_size=2**22,
        )
        self.port = self._server.socket.getsockname()[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        if self._server:
            if self._link:
                self._link.close()
            self._server.shutdown()
            self._server = None

    def _check(self, link: ServerConnection, request: Any) -> Any:
        origin = request.headers.get("Origin") or ""
        given = parse_qs(urlsplit(request.path).query).get("token", [""])[0]
        if not origin.startswith("chrome-extension://") or not secrets.compare_digest(
            given.encode(), self._token.encode()
        ):
            return link.respond(HTTPStatus.FORBIDDEN, "no\n")
        return None

    def _handle(self, link: ServerConnection) -> None:
        self._link = link  # the newest browser wins
        self._joined.set()
        try:
            for raw in link:
                message = json.loads(raw)
                if waiting := self._waiting.get(message.get("id")):
                    waiting.put(message)
        except ConnectionClosed, ValueError, AttributeError:
            pass
        finally:
            if self._link is link:
                self._link = None
                self._joined.clear()

    def call(self, method: str, params: dict, timeout: float = CALL_SECONDS) -> dict:
        link = self._link
        if link is None:
            raise ConnectionError("The Jarvis extension is not connected.")
        number = next(self._ids)
        answer: queue.Queue = queue.Queue()
        self._waiting[number] = answer
        try:
            link.send(json.dumps({"id": number, "method": method, "params": params}))
            message = answer.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("The browser did not answer in time.") from None
        except ConnectionClosed:
            raise ConnectionError("The browser connection closed.") from None
        finally:
            del self._waiting[number]
        if error := message.get("error"):
            raise RuntimeError(str(error)[:200])
        return message.get("result") or {}


def _token(path: Path) -> str:
    try:
        token = json.loads(path.read_text("utf-8"))["token"]
        if isinstance(token, str) and len(token) >= 20:
            return token
    except OSError, ValueError, KeyError, TypeError:
        pass
    token = secrets.token_urlsafe(24)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"token": token}), "utf-8")
    return token


BRIDGE = Bridge(port=int(os.environ.get("JARVIS_EXT_PORT") or PORT))
