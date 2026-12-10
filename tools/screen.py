"""Read the screen and click things on it."""

from safety.redact import contains_secret
from tools import _screen
from tools.registry import Risk, Tool, schema


def look_at_screen(question: str = "") -> str:
    ask = question.strip() or "Describe what is on the screen."
    return _screen.ask(
        f"{ask}\nAnswer from this screenshot, briefly (under 150 words). "
        "Do not repeat passwords, keys or card numbers."
    )


def click_on(target: str) -> str:
    place = _screen.locate(target)
    if place is None:
        raise LookupError(f"I cannot see {target!r} on the screen.")
    _screen.click(*place)
    return f"Clicked {target}."


TOOLS = [
    Tool(
        name="look_at_screen",
        description="See the screen: read, explain or summarise what is on it.",
        parameters=schema({"question": {"type": "string"}}),
        run=look_at_screen,
        risk=lambda a: Risk.BLOCKED if contains_secret(a.get("question", "")) else Risk.SAFE,
        summary=lambda a: "Look at the screen",
        untrusted=True,
        read_only=lambda a: True,
    ),
    Tool(
        name="click_on",
        outward=True,
        description="Click something visible on screen, described in words.",
        parameters=schema({"target": {"type": "string"}}, "target"),
        run=click_on,
        risk=lambda a: Risk.RISKY,
        summary=lambda a: f"Click {a.get('target', '')}",
        untrusted=True,
    ),
]
