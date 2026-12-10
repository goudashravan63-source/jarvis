"""Play a video on YouTube, full screen."""

import json
import re
import time

import httpx

from safety.redact import contains_secret
from tools import _screen, desktop, web
from tools.registry import Risk, Tool, schema

SEARCH = "https://www.youtube.com/results"
_VIDEO = re.compile(
    r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":("(?:[^"\\]|\\.)*")'
)


def first_video(page: str) -> tuple[str, str] | None:
    found = _VIDEO.search(page)
    return (found[1], json.loads(found[2])) if found else None


def _full_screen(title: str) -> bool:
    """Press F once the video's own tab is in front."""
    start = title[:20].lower()
    for _ in range(40):
        time.sleep(0.3)
        if any(start in w.title.lower() for w in desktop.list_windows()):
            break
    else:
        return False
    time.sleep(2.0)  # let the player load
    desktop.focus_window(title[:20])
    time.sleep(0.3)
    if "youtube" not in _screen.foreground_title().lower():
        return False
    desktop.press(desktop.parse_hotkey("f"))
    return True


def play_youtube(query: str, full_screen: bool = True) -> str:
    response = httpx.get(
        SEARCH,
        params={"search_query": query},
        headers={"accept-language": "en", "user-agent": "Mozilla/5.0"},
        cookies={"CONSENT": "YES+1"},
        timeout=10.0,
        follow_redirects=True,
    )
    video = first_video(response.text)
    if video is None:  # the page changed: show the search instead
        web.browse(f"{SEARCH}?search_query={httpx.QueryParams({'q': query})['q']}")
        return f"I opened the YouTube search for {query}; pick one."
    ident, title = video
    _screen.uncover()
    web.browse(f"https://www.youtube.com/watch?v={ident}")
    if full_screen and _full_screen(title):
        return f"Playing {title} in full screen."
    return f"Playing {title}."


TOOLS = [
    Tool(
        name="play_youtube",
        description="Find a song or video on YouTube and play it full screen.",
        parameters=schema({"query": {"type": "string"}}, "query"),
        run=play_youtube,
        risk=lambda a: Risk.BLOCKED if contains_secret(a.get("query", "")) else Risk.SAFE,
        summary=lambda a: f"Play {a.get('query', '')} on YouTube",
    )
]
