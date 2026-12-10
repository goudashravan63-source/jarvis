"""Past chats, kept on this laptop, so the owner can ask what was said earlier."""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from safety.redact import ROOT, contains_secret, redact
from tools.registry import Risk, Tool, schema

LOG = ROOT / "data" / "chats.jsonl"
KEEP = 2000  # exchanges


_PRIVATE = re.compile(r"\b(password|passcode|otp|cvv|pin|card number|aadhaar)\b", re.IGNORECASE)


def record(log: Path, question: str, answer: str) -> None:
    said = f"{question} {answer}"
    if contains_secret(question) or contains_secret(answer) or _PRIVATE.search(said):
        return
    entry = {
        "time": datetime.now().isoformat(timespec="minutes"),
        "you": redact(question)[:500],
        "jarvis": redact(answer)[:800],
    }
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if log.stat().st_size > KEEP * 1500:
            lines = log.read_text("utf-8").splitlines()[-KEEP:]
            log.write_text("\n".join(lines) + "\n", "utf-8")
    except OSError:
        pass  # forgetting is better than failing the reply


def recall(query: str = "", when: str = "") -> str:
    days = {"today": 0, "yesterday": 1}
    if (back := days.get(when.strip().lower())) is not None:
        when = f"{datetime.now() - timedelta(days=back):%Y-%m-%d}"
    words = [w for w in query.casefold().split() if len(w) > 2]
    found = []
    try:
        lines = LOG.read_text("utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            e = json.loads(line)
            said = f"{e['you']} {e['jarvis']}".casefold()
        except ValueError, KeyError, TypeError:
            continue
        if e["time"].startswith(when.strip()) and (not words or any(w in said for w in words)):
            found.append(f"{e['time']} you: {e['you']} | me: {e['jarvis'][:200]}")
    return "\n".join(found[-12:]) or "Nothing about that in our past chats."


TOOLS = [
    Tool(
        name="recall",
        description="Search our past chats. when: today, yesterday or YYYY-MM-DD.",
        parameters=schema({"query": {"type": "string"}, "when": {"type": "string"}}),
        run=recall,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: "Look through past chats",
        read_only=lambda a: True,
    )
]
