"""Which files may be read, written or deleted. Anything unclear is refused."""

import os
import re
from pathlib import Path

from tools.registry import Risk

ROOT = Path(__file__).resolve().parent.parent

_SECRET_NAME = re.compile(
    r"^(\.env(\..*)?|.*\.env"
    r"|id_(rsa|dsa|ecdsa|ed25519).*"
    r"|.*\.(pem|key|pfx|p12|ppk|kdbx|keystore|jks)"
    r"|\.?credentials?(\..*)?|secrets?(\..*)?|auth\.json|(.*[_\-])?token\.json"
    r"|(google_)?client(_secret.*)?\.json"
    r"|\.netrc|_netrc|\.npmrc|\.pypirc|\.git-credentials"
    r"|login data.*|cookies(\.sqlite.*|-journal)?|web data|local state|logins\.json|key[34]\.db"
    r"|ntuser\.dat.*|consolehost_history\.txt|rclone\.conf)$"
)
_SECRET_FOLDER = re.compile(
    r"/(\.ssh|\.aws|\.azure|\.gnupg|\.kube)(/|$)"
    r"|/google/chrome[^/]*/user data|/microsoft/edge[^/]*/user data|/bravesoftware(/|$)"
    r"|/mozilla/firefox(/|$)|/opera software(/|$)|/chromium/user data"
    r"|/microsoft/(credentials|protect|vault|crypto)(/|$)"
    r"|/system32/config(/|$)|/github cli(/|$)|/\.docker/config\.json$"
)
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d|conin\$|conout\$)(\.|$)", re.I)


def _slashed(path: str) -> str:
    """Lower case, forward slashes, without the endings Windows silently ignores."""
    parts = path.replace("\\", "/").lower().split("/")
    return "/".join(p if p in (".", "..") else p.rstrip(". ") for p in parts)


def is_secret_path(path: str | Path) -> bool:
    text = str(path).replace("\\", "/")
    # An alternate data stream (name::$DATA) still reads the file in front of it.
    head, rest = text[:2], text[2:]
    text = head + "/".join(part.split(":")[0] for part in rest.split("/"))
    slashed = _slashed(text)
    return bool(_SECRET_NAME.match(slashed.rsplit("/", 1)[-1]) or _SECRET_FOLDER.search(slashed))


def resolve_path(raw: str) -> Path | None:
    """The real file behind a path from the model, or None if the path is not acceptable.

    Relative paths start at the home folder, never at the Jarvis project.
    """
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 1000:
        return None
    if any(ord(c) < 32 or c in '*?"<>|' for c in raw):
        return None
    text = os.path.expanduser(os.path.expandvars(raw.strip())).replace("/", "\\")
    if text.startswith("\\\\"):
        return None  # network shares and device paths
    drive, rest = (text[:2], text[2:]) if re.match(r"[A-Za-z]:", text) else ("", text)
    if ":" in rest or (drive and not rest.startswith("\\")):
        return None
    parts = [p if p in (".", "..") else p.rstrip(". ") for p in rest.split("\\")]
    if any(_RESERVED.match(p) for p in parts):
        return None
    rest = "\\".join(parts)
    if drive:
        full = drive + rest
    elif rest.startswith("\\"):
        full = os.environ.get("SystemDrive", "C:") + rest
    else:
        full = os.path.join(str(Path.home()), rest)
    try:
        real = os.path.realpath(full)  # follows links, junctions and short names
    except OSError, ValueError:
        return None
    return None if real.startswith("\\\\") else Path(real)


def _within(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def _env_folder(name: str) -> list[Path]:
    value = os.environ.get(name)
    return [Path(os.path.realpath(value))] if value else []


def _system_folders() -> list[Path]:
    names = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData")
    return [folder for name in names for folder in _env_folder(name)]


def _persistence_folders() -> list[Path]:
    """Places where a dropped file runs by itself or changes how Jarvis behaves."""
    home = Path(os.path.realpath(Path.home()))
    start = "Microsoft/Windows/Start Menu/Programs/Startup"
    folders = [ROOT, home / "AppData/Roaming" / start]
    folders += [data / start for data in _env_folder("ProgramData")]
    for documents in (home / "Documents", home / "OneDrive/Documents"):
        folders += [documents / "WindowsPowerShell", documents / "PowerShell"]
    folders += [local / "hermes" for local in _env_folder("LOCALAPPDATA")]
    return folders


def _user_roots() -> list[Path]:
    """Folders that may be written into but never removed as a whole."""
    home = Path(os.path.realpath(Path.home()))
    names = ["Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "OneDrive"]
    names += ["OneDrive/Desktop", "OneDrive/Documents", "OneDrive/Pictures"]
    names += ["AppData", "AppData/Local", "AppData/Roaming", "AppData/LocalLow"]
    return [home, home.parent, *(home / name for name in names)]


def write_risk(raw: str) -> Risk:
    path = resolve_path(raw)
    if path is None or is_secret_path(path) or is_secret_path(raw):
        return Risk.BLOCKED
    if any(_within(path, f) for f in [*_system_folders(), *_persistence_folders()]):
        return Risk.BLOCKED
    return Risk.RISKY


def delete_risk(raw: str) -> Risk:
    path = resolve_path(raw)
    if path is None or write_risk(raw) is Risk.BLOCKED or path.parent == path:
        return Risk.BLOCKED
    keep = [*_user_roots(), *_system_folders(), *_persistence_folders()]
    if any(_within(folder, path) for folder in keep):  # the folder itself or something above it
        return Risk.BLOCKED
    return Risk.RISKY


def read_risk(raw: str) -> Risk:
    path = resolve_path(raw)
    if path is None or is_secret_path(path) or is_secret_path(raw):
        return Risk.BLOCKED
    return Risk.SAFE
