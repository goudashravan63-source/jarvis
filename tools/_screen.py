"""Seeing and clicking: screenshot to Gemini (free tier), answer or screen position back."""

import base64
import ctypes
import json
import os
import time
from ctypes import wintypes

import httpx

from tools import desktop

MODEL = "gemini-3.5-flash-lite"
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"


def uncover() -> None:
    """Move the Jarvis window out of the way, so the picture shows what the owner is looking at."""
    show = desktop._user("ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    hidden = False
    for window in desktop.list_windows():
        if window.title == "Jarvis" and window.process.lower().startswith("electron"):
            show(window.handle, 6)  # minimise
            hidden = True
    if hidden:
        time.sleep(0.4)


def foreground() -> int:
    return desktop._user("GetForegroundWindow", wintypes.HWND)() or 0


def bring(handle: int) -> bool:
    """Put that window in front again. False if Windows would not."""
    uncover()
    if foreground() != handle:
        desktop.press([0x12])  # a tap on Alt lets a background program change the focus
        desktop._user("SetForegroundWindow", wintypes.BOOL, wintypes.HWND)(handle)
        time.sleep(0.3)
    return foreground() == handle


def foreground_title() -> str:
    handle = foreground()
    for window in desktop.list_windows():
        if window.handle == handle:
            return window.title
    return ""


def ask(question: str, as_json: bool = False) -> str:
    _key()
    uncover()
    return _generate(question, desktop.encode_png(*desktop.grab_screen()), as_json)


def think(prompt: str, picture: bytes | None = None) -> dict:
    """One decision as JSON. The free limit is per minute, so wait once and try again."""
    try:
        answer = _generate(prompt, picture, as_json=True)
    except OSError:
        time.sleep(8)
        answer = _generate(prompt, picture, as_json=True)
    return _as_object(answer)


def _key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise PermissionError("This needs GEMINI_API_KEY in .env.")
    return key


def _generate(question: str, picture: bytes | None, as_json: bool) -> str:
    key = _key()
    parts: list = [{"text": question}]
    if picture:
        parts.insert(0, {"inline_data": {"mime_type": "image/png", "data": _b64(picture)}})
    body: dict = {"contents": [{"parts": parts}]}
    if as_json:
        body["generationConfig"] = {"responseMimeType": "application/json"}
    response = httpx.post(URL, json=body, headers={"x-goog-api-key": key}, timeout=30.0)
    if response.status_code == 429:
        raise OSError("Gemini's free limit is used up for the moment.")
    response.raise_for_status()
    parts = response.json()["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts).strip()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def ask_json(question: str) -> dict:
    return _as_object(ask(question, as_json=True))


def _as_object(text: str) -> dict:
    answer = json.loads(text)
    if isinstance(answer, list):
        answer = answer[0] if answer else {}
    return answer if isinstance(answer, dict) else {}


def to_pixels(x: float, y: float, left: int, top: int, width: int, height: int) -> tuple[int, int]:
    """Gemini gives positions on a 0-1000 grid."""
    if not (0 <= x <= 1000 and 0 <= y <= 1000):
        raise LookupError("That position is off the screen.")
    return left + round(x / 1000 * (width - 1)), top + round(y / 1000 * (height - 1))


def locate(target: str) -> tuple[float, float] | None:
    found = ask_json(
        f"Find this on the screen: {target}. Reply as JSON "
        '{"found": true or false, "x": 0-1000, "y": 0-1000} for the centre of it. '
        "x is across, y is down. Never guess: found is false if it is not visible."
    )
    if found.get("found") is not True:
        return None
    return float(found["x"]), float(found["y"])


def click(x: float, y: float) -> None:
    i = ctypes.c_int
    awareness = desktop._user("SetThreadDpiAwarenessContext", ctypes.c_void_p, ctypes.c_void_p)
    previous = awareness(ctypes.c_void_p(-4))
    try:
        metrics = desktop._user("GetSystemMetrics", i, i)
        px, py = to_pixels(x, y, *(metrics(n) for n in (76, 77, 78, 79)))
        desktop._user("SetCursorPos", wintypes.BOOL, i, i)(px, py)
        press = desktop._user(
            "mouse_event",
            None,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        )
        press(0x0002, 0, 0, 0, None)  # left button down
        press(0x0004, 0, 0, 0, None)  # left button up
    finally:
        if previous:
            awareness(previous)


def scroll(notches: int = -5) -> None:
    """Turn the mouse wheel where the pointer is; negative goes down."""
    press = desktop._user(
        "mouse_event",
        None,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    )
    press(0x0800, 0, 0, ctypes.c_uint32(notches * 120).value, None)
