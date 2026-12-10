"""Play a video on YouTube, full screen."""

import json
import logging
import re
import threading
import time

import httpx

from safety.redact import contains_secret
from tools import _screen, desktop, web
from tools._ps import powershell
from tools.registry import Risk, Tool, schema

SEARCH = "https://www.youtube.com/results"
log = logging.getLogger("jarvis")
_VIDEO = re.compile(
    r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":("(?:[^"\\]|\\.)*")'
)


def first_video(page: str) -> tuple[str, str] | None:
    found = _VIDEO.search(page)
    return (found[1], json.loads(found[2])) if found else None


def _set_full_screen(wanted: bool, tries: int = 6) -> bool:
    """Press F until the window really is (or is not) full screen. Only ever on YouTube."""
    for attempt in range(tries):
        if "- youtube" not in _screen.foreground_title().lower():
            return False
        if desktop.is_full_screen(_screen.foreground()) == wanted:
            return True
        if attempt and wanted:  # F did nothing: the browser's menu may have the keyboard
            desktop.press(desktop.parse_hotkey("esc"))
            time.sleep(0.3)
        desktop.press(desktop.parse_hotkey("f"))
        time.sleep(1.5)  # the player ignores F until it has loaded
    return desktop.is_full_screen(_screen.foreground()) == wanted


def _open_full(title: str) -> bool:
    """Full screen, once the new video's own tab is in front."""
    start = title[:20].lower()
    for _ in range(40):
        time.sleep(0.3)
        if any(start in w.title.lower() for w in desktop.list_windows()):
            break
    else:
        return False
    time.sleep(1.0)
    desktop.focus_window(title[:20])
    time.sleep(0.3)
    return _set_full_screen(True)


# Presses the player's own "Skip" button, found through Windows accessibility. No ad blocking:
# it only does what the owner could click, once YouTube offers it.
_SKIP = r"""
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$kind = [System.Windows.Automation.AutomationElement]::ControlTypeProperty
$buttons = New-Object System.Windows.Automation.PropertyCondition($kind,
    [System.Windows.Automation.ControlType]::Button)
$end = (Get-Date).AddSeconds(SECONDS)
$done = 0
do {
    $page = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]HANDLE)
    if ($page.Current.Name -notmatch '- YouTube') { break }
    foreach ($b in $page.FindAll([System.Windows.Automation.TreeScope]::Descendants, $buttons)) {
        if ($b.Current.Name -match '^\s*skip(\s+ads?)?\b(?!\s*navigation)') {
            $b.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            $done++
            Start-Sleep -Seconds 1
            break
        }
    }
    if ($done -and ONCE) { break }
    Start-Sleep -Milliseconds 800
} while ((Get-Date) -lt $end)
$done
"""
WATCH_SECONDS = 180  # ads after this are skipped when the owner asks
_watching = threading.Lock()


def _skip_button(handle: int, seconds: int, once: bool = True) -> bool:
    script = _SKIP.replace("SECONDS", str(seconds)).replace("HANDLE", str(handle))
    script = script.replace("ONCE", "$true" if once else "$false")
    return powershell(script, timeout=seconds + 30).split()[-1:] not in ([], ["0"])


def _watch_for_ads() -> None:
    """Skip ads by itself for the first minutes of a video, without holding up the reply."""
    handle = _screen.foreground()
    if "- youtube" not in _screen.foreground_title().lower():
        return

    def watch() -> None:
        if not _watching.acquire(blocking=False):
            return  # one watcher is enough
        try:
            _skip_button(handle, WATCH_SECONDS, once=False)
        except OSError, RuntimeError:
            log.warning("could not watch for ads")
        finally:
            _watching.release()

    threading.Thread(target=watch, daemon=True).start()


def player(action: str) -> str:
    if "- youtube" not in _screen.foreground_title().lower():
        _screen.uncover()
        desktop.focus_window("- youtube")
        time.sleep(0.3)
        if "- youtube" not in _screen.foreground_title().lower():
            raise LookupError("I could not bring the YouTube window to the front.")
    if action == "skip_ad":
        if not _skip_button(_screen.foreground(), 8):
            raise LookupError("There is no Skip button yet; this ad may not be skippable.")
        return "I skipped the ad."
    wanted = action == "full_screen"
    if not _set_full_screen(wanted):
        raise LookupError("The video did not change; click it once and ask me again.")
    return "The video is full screen." if wanted else "I left full screen."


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
    large = full_screen and _open_full(title)
    _watch_for_ads()
    if large:
        return f"Playing {title} in full screen."
    if full_screen:
        return f"Playing {title}, but I could not make it full screen."
    return f"Playing {title}."


TOOLS = [
    Tool(
        name="play_youtube",
        description="Find a song or video on YouTube and play it full screen.",
        parameters=schema({"query": {"type": "string"}}, "query"),
        run=play_youtube,
        risk=lambda a: Risk.BLOCKED if contains_secret(a.get("query", "")) else Risk.SAFE,
        summary=lambda a: f"Play {a.get('query', '')} on YouTube",
    ),
]
