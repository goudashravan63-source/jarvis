"""Long-term memory: facts the owner asks Jarvis to keep, loaded into every reply."""

from datetime import date
from pathlib import Path

from tools.registry import Risk, Tool

MEMORY = Path(__file__).resolve().parent.parent / "data" / "memory.md"


def remember(fact: str) -> str:
    MEMORY.parent.mkdir(parents=True, exist_ok=True)
    with MEMORY.open("a", encoding="utf-8") as file:
        file.write(f"- {' '.join(fact.split())[:300]} ({date.today():%Y-%m-%d})\n")
    return "Saved."


TOOLS = [
    Tool(
        name="remember",
        outward=True,
        description="Save a lasting fact about the user, only when they tell you to or share one.",
        parameters={
            "type": "object",
            "properties": {"fact": {"type": "string"}},
            "required": ["fact"],
        },
        run=remember,
        risk=lambda a: Risk.SAFE,  # not read_only: after untrusted text it needs a "yes"
        summary=lambda a: f"Remember: {a.get('fact', '')}",
    )
]
