"""Official Google sign-in (OAuth for desktop apps) and signed requests for Gmail and Calendar.

Connect once with:  uv run python -m tools._google
It needs data/google_client.json, the "Desktop app" OAuth client the owner downloads from Google.
"""

import base64
import hashlib
import json
import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

DATA = Path(__file__).resolve().parent.parent / "data"
CLIENT = DATA / "google_client.json"
TOKEN = DATA / "google_token.json"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly "
    "https://www.googleapis.com/auth/gmail.send "
    "https://www.googleapis.com/auth/calendar.events"
)
_access: tuple[str, float] = ("", 0.0)


class GoogleError(Exception):
    pass


def connected() -> bool:
    return CLIENT.exists() and TOKEN.exists()


def _client() -> dict:
    return json.loads(CLIENT.read_text(encoding="utf-8"))["installed"]


def _token(data: dict) -> dict:
    client = _client()
    response = httpx.post(
        TOKEN_URL,
        data={
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            **data,
        },
        timeout=20,
    )
    if response.status_code != 200:
        raise GoogleError("Google sign-in expired. Run: uv run python -m tools._google")
    return response.json()


def _access_token() -> str:
    global _access
    if time.monotonic() >= _access[1]:
        refresh = json.loads(TOKEN.read_text(encoding="utf-8"))["refresh_token"]
        reply = _token({"grant_type": "refresh_token", "refresh_token": refresh})
        _access = (reply["access_token"], time.monotonic() + reply.get("expires_in", 3600) - 60)
    return _access[0]


def call(method: str, url: str, **kwargs: object) -> dict:
    try:
        response = httpx.request(
            method,
            url,
            headers={"authorization": f"Bearer {_access_token()}"},
            timeout=20,
            **kwargs,
        )
    except (httpx.HTTPError, OSError, KeyError, ValueError) as exc:
        raise GoogleError(f"Could not reach Google ({type(exc).__name__}).") from exc
    if response.status_code >= 400:
        raise GoogleError(f"Google refused the request ({response.status_code}).")
    return response.json() if response.content else {}


def login() -> None:
    """Open the browser, let the owner approve, and keep the refresh token."""
    if not CLIENT.exists():
        raise SystemExit(f"Put the OAuth client file you downloaded at {CLIENT}")
    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    answer: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = parse_qs(urlparse(self.path).query)
            if query.get("state") == [state]:
                answer["code"] = query.get("code", [""])[0]
                answer["done"] = "yes"
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and go back to Jarvis.")

        def log_message(self, *args: object) -> None:
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        redirect = f"http://127.0.0.1:{server.server_port}"
        url = f"{AUTH_URL}?" + urlencode(
            {
                "client_id": _client()["client_id"],
                "redirect_uri": redirect,
                "response_type": "code",
                "scope": SCOPES,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": challenge.decode().rstrip("="),
                "code_challenge_method": "S256",
            }
        )
        print("Opening your browser. If it does not open, visit:\n" + url)
        webbrowser.open(url)
        while "done" not in answer:
            server.handle_request()
    if not answer["code"]:
        raise SystemExit("Google did not give permission. Nothing was saved.")
    reply = _token(
        {
            "grant_type": "authorization_code",
            "code": answer["code"],
            "redirect_uri": redirect,
            "code_verifier": verifier,
        }
    )
    DATA.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(json.dumps({"refresh_token": reply["refresh_token"]}), encoding="utf-8")
    print("Connected. Restart Jarvis to use Gmail and Calendar.")


if __name__ == "__main__":
    login()
