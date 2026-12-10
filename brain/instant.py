"""Everyday commands recognised by plain rules: no model call, no tokens, instant.

The whole sentence must match. Anything else, or a failed tool, goes to the model as usual.
"""

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Command:
    tool: str
    args: dict[str, Any]
    reply: str


_POLITE_START = r"^(?:(?:hey|ok|okay|jarvis|please|can you|could you)[,\s]+)*"
_POLITE_END = r"(?:[,\s]+(?:please|for me|sir|jarvis))*[.!?\s]*$"
_NOT_AN_APP = {"the", "a", "my", "this", "that", "it", "file", "folder", "and", "then", "all"}

_FIXED: list[tuple[str, Command]] = [
    (r"(?:next|skip(?: this)?) (?:short|reel|video)", Command("keyboard", {"hotkey": "down"}, "")),
    (r"previous (?:short|reel|video)", Command("keyboard", {"hotkey": "up"}, "")),
    (r"(?:turn )?(?:the )?volume up", Command("media", {"action": "volume_up", "times": 5}, "")),
    (
        r"(?:turn )?(?:the )?volume down",
        Command("media", {"action": "volume_down", "times": 5}, ""),
    ),
    (r"(?:un)?mute(?: the (?:volume|sound))?", Command("media", {"action": "mute"}, "")),
    (
        r"(?:play|pause|resume)(?: the)?(?: music| song| video)?",
        Command("media", {"action": "play_pause"}, ""),
    ),
    (r"next (?:song|track)", Command("media", {"action": "next"}, "")),
    (r"previous (?:song|track)", Command("media", {"action": "previous"}, "")),
    (
        r"skip(?: (?:the|this|that))? (?:ad|ads|advert|advertisement)",
        Command("media", {"action": "skip_ad"}, ""),
    ),
    (
        r"(?:(?:keep|make|put)(?: (?:it|this|the video|that))?(?: (?:in|on|to))? |go )?"
        r"full ?screen",
        Command("media", {"action": "full_screen"}, ""),
    ),
    (
        r"(?:exit|leave|close)(?: the)? full ?screen",
        Command("media", {"action": "exit_full_screen"}, ""),
    ),
    (r"take a screenshot", Command("screenshot", {}, "Screenshot saved, sir.")),
    (r"lock (?:the |my )?(?:laptop|computer|screen|pc)", Command("power", {"action": "lock"}, "")),
]
_SEE = r"(?:open|play|click(?: on)?|show(?: me)?|watch|go to)(?: the)?"
# "shots" is how speech-to-text often writes "shorts"
_SHORTS = (
    rf"(?:(?:open|go to) youtube and )?{_SEE}(?: youtube)? (?:shorts|shots|short videos)"
    r"(?: (?:in|on) youtube)?"
)
_REELS = rf"{_SEE}(?: instagram)? reels(?: (?:in|on) instagram)?"
_ROUTINE = r"(start my work|time pass|(?:run|start) (?:my |the )?(.{2,30}?) routine)"
_APP = r"(open|launch|start|close) ([\w+.\- ]{2,40}?)"
# "open youtube and play X"  or  "play X on youtube"
_YOUTUBE = (
    r"(?:(?:open|go to) youtube and (?:go and )?(?:play|put on) (.{2,80}?)(?: song| video)?"
    r"|(?:play|put on) (.{2,80}?) (?:on|in|from) youtube)"
)
_TIMER = (
    r"(?:set (?:a |an )?(?:timer|alarm) (?:for|in)|wake me (?:up )?in) "
    r"(\d{1,3}) (seconds?|minutes?|mins?|hours?)"
)
_SITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "wikipedia": "https://www.wikipedia.org",
    "gmail": "https://mail.google.com",
    "whatsapp": "https://web.whatsapp.com",
}
_SITE = rf"(?:open|go to) ({'|'.join(_SITES)})"


def _full(pattern: str, text: str) -> re.Match[str] | None:
    return re.match(_POLITE_START + pattern + _POLITE_END, text.strip(), re.IGNORECASE)


def match(text: str) -> Command | None:
    for pattern, command in _FIXED:
        if _full(pattern, text):
            return Command(command.tool, command.args, command.reply or "Done, sir.")
    if found := _full(_TIMER, text):
        number, unit = int(found[1]), found[2].lower()
        minutes = number / 60 if unit[0] == "s" else number * 60 if unit[0] == "h" else number
        label = f"{number} {unit} timer is done"
        return Command(
            "set_reminder", {"text": label, "minutes": minutes}, f"Timer set for {number} {unit}."
        )
    if _full(_SHORTS, text):
        url = "https://www.youtube.com/shorts"
        return Command("open_url", {"target": url}, "Playing Shorts, sir.")
    if _full(_REELS, text):
        url = "https://www.instagram.com/reels/"
        return Command("open_url", {"target": url}, "Playing Reels, sir.")
    if found := _full(_ROUTINE, text):
        name = (found[2] or found[1]).lower()
        return Command("run_routine", {"name": name}, "Done, sir. All opened.")
    if found := _full(_YOUTUBE, text):
        query = found[1] or found[2]
        return Command("play_youtube", {"query": query.strip()}, f"Playing {query.strip()}, sir.")
    if found := _full(_SITE, text):
        site = found[1].lower()
        return Command("open_url", {"target": _SITES[site]}, f"Opening {found[1]}.")
    if found := _full(_APP, text):
        verb, name = found[1].lower(), found[2].strip()
        words = name.lower().split()
        if len(words) > 3 or _NOT_AN_APP & set(words):
            return None
        if verb == "close":
            return Command("close_app", {"name": name}, f"Closing {name}.")
        return Command("open_app", {"name": name}, f"Opening {name}.")
    return None
