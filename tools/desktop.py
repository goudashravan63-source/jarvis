"""Windows, screenshot, clipboard and keyboard, straight through the Win32 API."""

import ctypes
import struct
import time
import zlib
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

import psutil

from safety.powershell import is_destructive
from safety.redact import contains_secret
from tools.registry import Risk, Tool, schema


class Window(NamedTuple):
    handle: int
    title: str
    process: str
    pid: int


def _api(library: str, name: str, result: Any, *arguments: Any) -> Any:
    """A Win32 function with its types declared, so 64-bit handles are not cut short."""
    function = getattr(ctypes.WinDLL(library, use_last_error=True), name)
    function.restype, function.argtypes = result, arguments
    return function


def _user(name: str, result: Any, *arguments: Any) -> Any:
    return _api("user32", name, result, *arguments)


# --- windows -----------------------------------------------------------------------------------


def list_windows() -> list[Window]:
    """The windows you would see on the taskbar."""
    found: list[Window] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    visible = _user("IsWindowVisible", wintypes.BOOL, wintypes.HWND)
    length = _user("GetWindowTextLengthW", ctypes.c_int, wintypes.HWND)
    text = _user("GetWindowTextW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    style = _user("GetWindowLongW", wintypes.LONG, wintypes.HWND, ctypes.c_int)
    owner = _user(
        "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
    )
    attribute = _api(
        "dwmapi",
        "DwmGetWindowAttribute",
        ctypes.c_long,
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    )

    def collect(handle: int, _: int) -> bool:
        size = length(handle)
        if not visible(handle) or not size or style(handle, -20) & 0x80:  # tool window
            return True
        cloaked = wintypes.DWORD()
        attribute(handle, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:  # on another desktop or a suspended Store app
            return True
        title = ctypes.create_unicode_buffer(size + 1)
        text(handle, title, size + 1)
        pid = wintypes.DWORD()
        owner(handle, ctypes.byref(pid))
        try:
            process = psutil.Process(pid.value).name()
        except psutil.Error:
            process = ""
        found.append(Window(handle, title.value, process, pid.value))
        return True

    _user("EnumWindows", wintypes.BOOL, callback_type, wintypes.LPARAM)(callback_type(collect), 0)
    return found


class _Monitor(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("screen", wintypes.RECT),
        ("work", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


def is_full_screen(handle: int) -> bool:
    """No title bar and covering the whole monitor, taskbar included."""
    style = _user("GetWindowLongW", wintypes.LONG, wintypes.HWND, ctypes.c_int)(handle, -16)
    if style & 0x00C00000 == 0x00C00000:
        return False
    box, monitor = wintypes.RECT(), _Monitor(size=ctypes.sizeof(_Monitor))
    _user("GetWindowRect", wintypes.BOOL, wintypes.HWND, ctypes.c_void_p)(handle, ctypes.byref(box))
    near = _user("MonitorFromWindow", wintypes.HANDLE, wintypes.HWND, wintypes.DWORD)(handle, 2)
    info = _user("GetMonitorInfoW", wintypes.BOOL, wintypes.HANDLE, ctypes.c_void_p)
    if not info(near, ctypes.byref(monitor)):
        return False
    screen = monitor.screen
    return (
        box.left <= screen.left
        and box.top <= screen.top
        and box.right >= screen.right
        and box.bottom >= screen.bottom
    )


def close_window(handle: int) -> None:
    post = _user(
        "PostMessageW",
        wintypes.BOOL,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    post(handle, 0x0010, 0, 0)  # WM_CLOSE


def focus_window(title: str) -> str:
    wanted = title.strip().lower()
    if not wanted:
        raise ValueError("Say which window.")
    for window in list_windows():
        if wanted in window.title.lower() or wanted == window.process.lower().removesuffix(".exe"):
            if _user("GetForegroundWindow", wintypes.HWND)() == window.handle:
                return f"Switched to {window.title}."  # an Alt tap would open its menu
            if _user("IsIconic", wintypes.BOOL, wintypes.HWND)(window.handle):
                _user("ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)(window.handle, 9)
            press([0x12])  # a tap on Alt lets a background program change the focus
            if not _user("SetForegroundWindow", wintypes.BOOL, wintypes.HWND)(window.handle):
                raise OSError(f"Windows would not switch to {window.title}.")
            return f"Switched to {window.title}."
    raise LookupError(f"No window matching {title!r}.")


def window(action: str, title: str = "") -> str:
    if action == "focus":
        return focus_window(title)
    return "\n".join(f"{w.title[:80]} ({w.process})" for w in list_windows()[:25]) or "No windows."


# --- screenshot --------------------------------------------------------------------------------


def encode_png(width: int, height: int, bgrx: bytes) -> bytes:
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = bgrx[2::4], bgrx[1::4], bgrx[0::4]
    row = width * 3
    pixels = b"".join(b"\x00" + rgb[y * row : (y + 1) * row] for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels, 3))
        + chunk(b"IEND", b"")
    )


def grab_screen() -> tuple[int, int, bytes]:
    """All monitors as 32-bit BGRX pixels."""
    h, i = wintypes.HANDLE, ctypes.c_int
    metrics = _user("GetSystemMetrics", i, i)
    awareness = _user("SetThreadDpiAwarenessContext", ctypes.c_void_p, ctypes.c_void_p)
    previous = awareness(ctypes.c_void_p(-4))  # real pixels, not scaled ones
    screen = _user("GetDC", h, wintypes.HWND)(None)
    memory = bitmap = None
    try:
        left, top, width, height = (metrics(n) for n in (76, 77, 78, 79))
        memory = _api("gdi32", "CreateCompatibleDC", h, h)(screen)
        bitmap = _api("gdi32", "CreateCompatibleBitmap", h, h, i, i)(screen, width, height)
        select = _api("gdi32", "SelectObject", h, h, h)
        old = select(memory, bitmap)
        copy = _api("gdi32", "BitBlt", wintypes.BOOL, h, i, i, i, i, h, i, i, wintypes.DWORD)
        copied = copy(memory, 0, 0, width, height, screen, left, top, 0x40CC0020)
        select(memory, old)
        # BITMAPINFOHEADER: negative height means rows run top to bottom
        header = ctypes.create_string_buffer(
            struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        )
        pixels = ctypes.create_string_buffer(width * height * 4)
        read = _api(
            "gdi32",
            "GetDIBits",
            i,
            h,
            h,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.UINT,
        )
        if not copied or not read(memory, bitmap, 0, height, pixels, header, 0):
            raise OSError("Windows would not give a picture of the screen (is it locked?).")
        return width, height, pixels.raw
    finally:
        if bitmap:
            _api("gdi32", "DeleteObject", wintypes.BOOL, h)(bitmap)
        if memory:
            _api("gdi32", "DeleteDC", wintypes.BOOL, h)(memory)
        _user("ReleaseDC", i, wintypes.HWND, h)(None, screen)
        if previous:
            awareness(previous)


def screenshot() -> str:
    folder = Path.home() / "Pictures" / "Jarvis"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"screen-{datetime.now():%Y%m%d-%H%M%S-%f}.png"
    path.write_bytes(encode_png(*grab_screen()))
    return f"Screenshot saved to {path}"


# --- clipboard ---------------------------------------------------------------------------------


def _open_clipboard() -> None:
    opener = _user("OpenClipboard", wintypes.BOOL, wintypes.HWND)
    for _ in range(10):
        if opener(None):
            return
        time.sleep(0.02)  # another program is using it
    raise OSError("The clipboard is busy.")


def clipboard_get() -> str:
    h = wintypes.HANDLE
    _open_clipboard()
    try:
        handle = _user("GetClipboardData", h, wintypes.UINT)(13)  # unicode text
        if not handle:
            return "The clipboard has no text."
        pointer = _api("kernel32", "GlobalLock", ctypes.c_void_p, h)(handle)
        if not pointer:
            raise OSError("Could not read the clipboard.")
        try:
            text = ctypes.wstring_at(pointer)
        finally:
            _api("kernel32", "GlobalUnlock", wintypes.BOOL, h)(handle)
    finally:
        _user("CloseClipboard", wintypes.BOOL)()
    return text if len(text) <= 4000 else text[:4000] + "\n... (truncated)"


def clipboard_set(text: str) -> str:
    h = wintypes.HANDLE
    data = text.encode("utf-16-le") + b"\x00\x00"
    handle = _api("kernel32", "GlobalAlloc", h, wintypes.UINT, ctypes.c_size_t)(2, len(data))
    pointer = _api("kernel32", "GlobalLock", ctypes.c_void_p, h)(handle)
    if not pointer:
        raise MemoryError("Could not copy to the clipboard.")
    ctypes.memmove(pointer, data, len(data))
    _api("kernel32", "GlobalUnlock", wintypes.BOOL, h)(handle)
    _open_clipboard()
    try:
        _user("EmptyClipboard", wintypes.BOOL)()
        if not _user("SetClipboardData", h, wintypes.UINT, h)(13, handle):
            raise OSError("Could not copy to the clipboard.")
    finally:
        _user("CloseClipboard", wintypes.BOOL)()
    return "Copied to the clipboard."


def clipboard(action: str, text: str = "") -> str:
    return clipboard_set(text) if action == "set" else clipboard_get()


# --- keyboard ----------------------------------------------------------------------------------

_KEYS = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "enter": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
}


def parse_hotkey(combo: str) -> list[int]:
    names = [part.strip().lower() for part in combo.split("+")]
    if not all(name in _KEYS for name in names):
        raise ValueError(f"Unknown key combination: {combo!r}")
    return [_KEYS[name] for name in names]


class _KeyInput(ctypes.Structure):
    _fields_ = [
        ("vk", wintypes.WORD),
        ("scan", wintypes.WORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
        ("padding", ctypes.c_byte * 8),  # INPUT is as large as its mouse variant
    ]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("key", _KeyInput)]


def _send(events: list[tuple[int, int, int]]) -> None:
    inputs = (_Input * len(events))(
        *(_Input(1, _KeyInput(vk, scan, flags)) for vk, scan, flags in events)
    )
    send = _user("SendInput", wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_int)
    if send(len(events), inputs, ctypes.sizeof(_Input)) != len(events):
        raise OSError("Windows blocked the key press (a higher-privilege window may be open).")


def press(codes: list[int]) -> None:
    extended = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B}
    flags = [1 if code in extended else 0 for code in codes]
    down = [(code, 0, f) for code, f in zip(codes, flags, strict=True)]
    up = [(code, 0, f | 2) for code, f in zip(codes, flags, strict=True)]
    _send(down + up[::-1])


def type_text(text: str) -> None:
    events = []
    for unit in memoryview(text.replace("\r\n", "\n").encode("utf-16-le")).cast("H"):
        if unit == 0x0A:
            events += [(0x0D, 0, 0), (0x0D, 0, 2)]
        else:
            events += [(0, unit, 4), (0, unit, 6)]
    if events:
        _send(events)


def keyboard(text: str = "", hotkey: str = "", window: str = "") -> str:
    if bool(text) == bool(hotkey):
        raise ValueError("Give either text or a hotkey.")
    codes = parse_hotkey(hotkey) if hotkey else []
    if window:
        focus_window(window)
        time.sleep(0.15)
    if hotkey:
        press(codes)
        return f"Pressed {hotkey}."
    type_text(text)
    return f"Typed {len(text)} characters."


def _keyboard_risk(args: dict) -> Risk:
    text, hotkey = args.get("text", ""), args.get("hotkey", "")
    if bool(text) == bool(hotkey) or len(text) > 2000:
        return Risk.BLOCKED
    if text and (is_destructive(text) or contains_secret(text)):
        return Risk.BLOCKED
    return Risk.RISKY


def _keyboard_summary(args: dict) -> str:
    what = f"Press {args['hotkey']}" if args.get("hotkey") else f"Type: {args.get('text', '')}"
    return f"{what} (in {args['window']})" if args.get("window") else what


TOOLS = [
    Tool(
        name="window",
        description="List open windows, or focus one by title.",
        parameters=schema(
            {"action": {"type": "string", "enum": ["list", "focus"]}, "title": {"type": "string"}},
            "action",
        ),
        run=window,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: (
            f"Switch to {a.get('title', '')}" if a.get("action") == "focus" else "List windows"
        ),
        untrusted=True,
        read_only=lambda a: a.get("action") == "list",
    ),
    Tool(
        name="screenshot",
        description="Save a picture of the screen.",
        parameters=schema({}),
        run=screenshot,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: "Take a screenshot",
    ),
    Tool(
        name="clipboard",
        outward=True,
        description="Read or set clipboard text.",
        parameters=schema(
            {"action": {"type": "string", "enum": ["get", "set"]}, "text": {"type": "string"}},
            "action",
        ),
        run=clipboard,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: (
            "Replace the clipboard" if a.get("action") == "set" else "Read the clipboard"
        ),
        untrusted=True,
        read_only=lambda a: a.get("action") == "get",
    ),
    Tool(
        name="keyboard",
        outward=True,
        description="Type text or press a hotkey like ctrl+s, optionally in a named window.",
        parameters=schema(
            {
                "text": {"type": "string"},
                "hotkey": {"type": "string"},
                "window": {"type": "string"},
            }
        ),
        run=keyboard,
        risk=_keyboard_risk,
        summary=_keyboard_summary,
    ),
]
