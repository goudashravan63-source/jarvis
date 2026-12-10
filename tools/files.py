"""Find, read, write and delete (to the Recycle Bin) files."""

import fnmatch
import os
import time
from pathlib import Path

from safety.paths import delete_risk, is_secret_path, read_risk, resolve_path, write_risk
from safety.redact import redact
from tools.registry import Risk, Tool, schema

MAX_CHARS = 4000
MAX_RESULTS = 20
SEARCH_SECONDS = 3.0
_SKIP = {"appdata", "node_modules", ".git", ".venv", "venv", "__pycache__", "$recycle.bin"}


def _allowed(path: str, risk: Risk) -> Path:
    real = resolve_path(path)
    if real is None or risk is Risk.BLOCKED:
        raise PermissionError("That path is protected.")
    return real


def find_files(query: str, folder: str = "") -> str:
    root = _allowed(folder or "~", read_risk(folder or "~"))
    wanted = query.strip().lower()
    if not wanted:
        raise ValueError("Say what to look for.")
    if not any(c in wanted for c in "*?"):
        wanted = f"*{wanted}*"
    found: list[str] = []
    queue, deadline = [str(root)], time.monotonic() + SEARCH_SECONDS
    for current in queue:  # breadth first: nearby files come first
        if len(found) >= MAX_RESULTS or time.monotonic() > deadline:
            break
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            if is_secret_path(entry.path):
                continue
            if fnmatch.fnmatchcase(entry.name.lower(), wanted):
                found.append(entry.path)
            if entry.name.lower() not in _SKIP and not os.path.isjunction(entry.path):
                try:
                    if entry.is_dir(follow_symlinks=False):
                        queue.append(entry.path)
                except OSError:
                    pass
    return "\n".join(found[:MAX_RESULTS]) or "No files found."


def read_file(path: str) -> str:
    real = _allowed(path, read_risk(path))
    if not real.is_file():
        raise FileNotFoundError(f"No file at {real}")
    with real.open("rb") as handle:
        data = handle.read(MAX_CHARS * 4 + 1)
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    elif b"\x00" in data:
        raise ValueError("That is a binary file, not text.")
    else:
        text = data.decode("utf-8-sig", errors="replace")
    text = redact(text)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + "\n... (truncated)"


def write_file(path: str, content: str, append: bool = False) -> str:
    real = _allowed(path, write_risk(path))
    real.parent.mkdir(parents=True, exist_ok=True)
    with real.open("a" if append else "w", encoding="utf-8", newline="") as handle:
        handle.write(content)
    return f"{'Added to' if append else 'Saved'} {real}"


# documents and media only: never anything that runs
_OPENABLE = set(
    ".pdf .doc .docx .txt .md .rtf .xls .xlsx .csv .ppt .pptx .jpg .jpeg .png .gif .webp "
    ".mp3 .wav .m4a .mp4 .mkv .mov .avi".split()
)


def _places() -> list[Path]:
    names = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")
    homes = (Path.home(), Path.home() / "OneDrive")
    return [home / name for home in homes for name in names if (home / name).is_dir()]


def open_file(name: str) -> str:
    words = [w for w in name.casefold().split() if w not in ("my", "the", "file", "a")]
    if not words:
        raise ValueError("Say which file.")
    found: list[tuple[float, str]] = []
    deadline = time.monotonic() + SEARCH_SECONDS
    for place in _places():
        for folder, subfolders, names in os.walk(place):
            subfolders[:] = [s for s in subfolders if s.lower() not in _SKIP]
            for each in names:
                path = os.path.join(folder, each)
                stem, suffix = os.path.splitext(each.casefold())
                if suffix in _OPENABLE and all(w in stem for w in words):
                    if not is_secret_path(path):
                        found.append((os.path.getmtime(path), path))
            if time.monotonic() > deadline:
                break
    if not found:
        raise LookupError(f"I found no document called {name!r}.")
    newest = max(found)[1]
    os.startfile(newest)
    return f"Opening {os.path.basename(newest)}."


def recycle(path: Path) -> None:
    """Move to the Recycle Bin. Windows warns first if it could only delete for good."""
    import ctypes
    from ctypes import wintypes

    class Operation(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("func", wintypes.UINT),
            ("source", wintypes.LPCWSTR),
            ("target", wintypes.LPCWSTR),
            ("flags", wintypes.WORD),
            ("aborted", wintypes.BOOL),
            ("mappings", wintypes.LPVOID),
            ("title", wintypes.LPCWSTR),
        ]

    source = ctypes.create_unicode_buffer(f"{path}\0")  # the list ends with two nulls
    # delete; allow undo, no yes/no box, no progress, warn before a permanent delete
    operation = Operation(
        func=3,
        source=ctypes.cast(source, wintypes.LPCWSTR),
        flags=0x40 | 0x10 | 0x4 | 0x400 | 0x4000,
    )
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result or operation.aborted:
        raise OSError(f"Windows could not recycle it (code {result}).")


def delete_file(path: str) -> str:
    real = _allowed(path, delete_risk(path))
    if not real.exists():
        raise FileNotFoundError(f"Nothing at {real}")
    recycle(real)
    return f"Moved {real} to the Recycle Bin."


def _find_risk(args: dict) -> Risk:
    return read_risk(args.get("folder") or "~")


_PATH = {"type": "string", "description": "full path, or relative to the home folder"}

TOOLS = [
    Tool(
        name="find_files",
        description="Search file and folder names (* allowed).",
        parameters=schema({"query": {"type": "string"}, "folder": {"type": "string"}}, "query"),
        run=find_files,
        risk=_find_risk,
        summary=lambda a: f"Search for files named {a.get('query', '')}",
        untrusted=True,
        read_only=lambda a: True,
    ),
    Tool(
        name="open_file",
        description="Open the user's newest document, photo or video matching a name.",
        parameters=schema({"name": {"type": "string"}}, "name"),
        run=open_file,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: f"Open the file {a.get('name', '')}",
        untrusted=True,
    ),
    Tool(
        name="read_file",
        description="Read a text file.",
        parameters=schema({"path": _PATH}, "path"),
        run=read_file,
        risk=lambda a: read_risk(a.get("path", "")),
        summary=lambda a: f"Read {a.get('path', '')}",
        untrusted=True,
        read_only=lambda a: True,
    ),
    Tool(
        name="write_file",
        outward=True,
        description="Create, overwrite or append a text file.",
        parameters=schema(
            {"path": _PATH, "content": {"type": "string"}, "append": {"type": "boolean"}},
            "path",
            "content",
        ),
        run=write_file,
        risk=lambda a: write_risk(a.get("path", "")),
        summary=lambda a: (
            f"{'Add to' if a.get('append') else 'Write'} the file {a.get('path', '')}"
        ),
    ),
    Tool(
        name="delete_file",
        outward=True,
        description="Move a file or folder to the Recycle Bin.",
        parameters=schema({"path": _PATH}, "path"),
        run=delete_file,
        risk=lambda a: delete_risk(a.get("path", "")),
        summary=lambda a: f"Move {a.get('path', '')} to the Recycle Bin",
    ),
]
