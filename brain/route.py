"""Decide, with no model call, whether a turn needs Hermes (memory, past talks, tasks).

Deliberately narrow: anything missed here can still be handed over by the fast model itself.
"""

import re

_LEAD = r"^(?:(?:hey|ok|okay|please|can you|could you|jarvis)[,\s]+)*"

_PATTERNS = [
    _LEAD + r"(?:remember|forget)\b",
    r"\bdo you (?:remember|recall)\b",
    r"\bwhat do you (?:know|remember) about me\b",
    r"\b(?:did|have) i (?:say|said|tell|told|mention|mentioned)\b",
    r"\b(?:our|the) last (?:conversation|chat)\b",
    r"\bwe (?:talked|discussed|spoke) about\b",
    r"\bwhat(?:'s| is| are) my (?:name|preferences?|profile|goals?|routine)\b",
    r"\bto-?do\b",
    r"\bmy to do list\b",
]
_NEEDS_AGENT = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)


def needs_agent(text: str) -> bool:
    return _NEEDS_AGENT.search(text.strip()) is not None
