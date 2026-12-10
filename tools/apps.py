"""Open and close apps by name; a popular website opens in the browser if there is no app."""

import difflib
import json
import os
import re
import subprocess
import threading
from collections.abc import Iterable
from pathlib import Path

from safety.redact import ROOT
from tools import desktop, web
from tools._ps import powershell
from tools.registry import Risk, Tool, schema

CACHE = ROOT / "data" / "app_index.json"
_ALIASES = {
    "vs code": "visual studio code",
    "vscode": "visual studio code",
    "cmd": "command prompt",
}
# Fixed addresses only: a name is never turned into a guessed domain.
_WEBSITES = {
    name: f"https://{host}"
    for name, host in {
        "amazon": "www.amazon.in",
        "chatgpt": "chatgpt.com",
        "claude": "claude.ai",
        "facebook": "www.facebook.com",
        "flipkart": "www.flipkart.com",
        "github": "github.com",
        "gmail": "mail.google.com",
        "google": "www.google.com",
        "googledrive": "drive.google.com",
        "googlemaps": "maps.google.com",
        "hotstar": "www.hotstar.com",
        "instagram": "www.instagram.com",
        "linkedin": "www.linkedin.com",
        "naukri": "www.naukri.com",
        "netflix": "www.netflix.com",
        "primevideo": "www.primevideo.com",
        "reels": "www.instagram.com/reels/",
        "reddit": "www.reddit.com",
        "shorts": "www.youtube.com/shorts",
        "youtubeshorts": "www.youtube.com/shorts",
        "spotify": "open.spotify.com",
        "telegram": "web.telegram.org",
        "twitter": "x.com",
        "whatsapp": "web.whatsapp.com",
        "x": "x.com",
        "youtube": "www.youtube.com",
    }.items()
}
_lock = threading.Lock()
_found_shortcuts: dict[str, str] = {}
_found_store: dict[str, str] = {}
_store_fresh = False


def _words(name: str) -> list[str]:
    return re.findall(r"[^\W_]+", name.lower())


def _squash(name: str) -> str:
    return "".join(_words(name))


def match_app(query: str, index: Iterable[str]) -> str | None:
    wanted = _ALIASES.get(query.strip().lower(), query)
    words, squashed = _words(wanted), _squash(wanted)
    if len(squashed) < 2:
        return None
    names = sorted(index, key=len)
    for name in names:
        if _squash(name) == squashed:
            return name
    for name in names:
        if set(words) <= set(_words(name)):
            return name
    if len(squashed) >= 4:
        for name in names:
            if _squash(name).startswith(squashed):
                return name
    keys = {_squash(name): name for name in names}
    close = difflib.get_close_matches(squashed, keys, n=1, cutoff=0.8)
    return keys[close[0]] if close else None


def _is_uninstaller(name: str) -> bool:
    return "uninstall" in name.lower()


def scan_shortcuts(folders: Iterable[Path]) -> dict[str, str]:
    found = {}
    for folder in folders:
        for link in sorted(folder.rglob("*")):
            if link.suffix.lower() in (".lnk", ".url", ".appref-ms") and not _is_uninstaller(
                link.stem
            ):
                found.setdefault(link.stem, str(link))
    return found


def _shortcuts() -> dict[str, str]:
    if not _found_shortcuts:
        menu = "Microsoft/Windows/Start Menu/Programs"
        bases = [os.environ.get(name) for name in ("APPDATA", "ProgramData")]
        _found_shortcuts.update(scan_shortcuts(Path(b) / menu for b in bases if b))
    return dict(_found_shortcuts)


def _refresh_store() -> None:
    global _store_fresh
    with _lock:
        if _store_fresh:
            return
        try:
            raw = powershell("Get-StartApps | ConvertTo-Json -Compress", timeout=20)
            entries = json.loads(raw)
            apps = {
                e["Name"]: f"store:{e['AppID']}"
                for e in (entries if isinstance(entries, list) else [entries])
                if not _is_uninstaller(e["Name"])
            }
        except OSError, RuntimeError, ValueError, KeyError, TypeError:
            return
        _found_store.clear()
        _found_store.update(apps)
        _store_fresh = True
        try:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(apps), "utf-8")
        except OSError:
            pass


def _store_apps(wait: bool) -> dict[str, str]:
    """Store apps from memory or disk; asking Windows takes seconds, so it runs behind."""
    if not _found_store:
        try:
            cached = json.loads(CACHE.read_text("utf-8"))
            _found_store.update({n: t for n, t in cached.items() if str(t).startswith("store:")})
        except OSError, ValueError, AttributeError:
            pass
    if wait:
        _refresh_store()
    elif not _store_fresh and not _lock.locked():
        threading.Thread(target=_refresh_store, daemon=True).start()
    return dict(_found_store)


def warm_up() -> int:
    """Build the app index ahead of time; returns how many apps are known."""
    return len({**_store_apps(wait=True), **_shortcuts()})


def launch(target: str) -> None:
    if target.startswith("store:"):
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + target.removeprefix("store:")])
    else:
        os.startfile(target)


def open_app(name: str) -> str:
    index = {**_store_apps(wait=False), **_shortcuts()}
    found = match_app(name, index)
    if not found:
        _found_shortcuts.clear()  # it may have been installed a moment ago
        index = {**_store_apps(wait=True), **_shortcuts()}
        found = match_app(name, index)
    if not found:
        if site := _WEBSITES.get(_squash(name)):
            web.browse(site)
            return f"Opening {name} in the browser."
        raise LookupError(f"No app called {name!r} is installed. Use open_url to find it online.")
    launch(index[found])
    return f"Opening {found}."


def windows_of(name: str, windows: list[desktop.Window]) -> list[desktop.Window]:
    """Windows that belong to the named app. Exact names only, never part of a word."""
    wanted = _squash(_ALIASES.get(name.strip().lower(), name))
    if len(wanted) < 2:
        return []
    matches = []
    for window in windows:
        if window.title == "Program Manager" or window.pid == os.getpid():
            continue
        names = {
            _squash(window.process.rsplit(".", 1)[0]),
            _squash(window.title),
            _squash(window.title.rsplit(" - ", 1)[-1]),
        }
        explorer = wanted == "fileexplorer" and window.process.lower() == "explorer.exe"
        if wanted in names or explorer:
            matches.append(window)
    return matches


def close_app(name: str) -> str:
    matches = windows_of(name, desktop.list_windows())
    if not matches:
        raise LookupError(f"No open window for {name!r}.")
    for window in matches:
        desktop.close_window(window.handle)  # a polite close: apps can still ask to save
    return f"Asked {name} to close ({len(matches)} window(s))."


_NAME = schema({"name": {"type": "string"}}, "name")

TOOLS = [
    Tool(
        name="open_app",
        description="Open an app or popular website by name.",
        parameters=_NAME,
        run=open_app,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: f"Open {a.get('name', '')}",
    ),
    Tool(
        name="close_app",
        description="Close an app's windows.",
        parameters=_NAME,
        run=close_app,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: f"Close {a.get('name', '')}",
    ),
]
