"""Reminders, alarms and timers, kept in data/reminders.json. They fire while Jarvis is running."""

import json
import re
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from tools.registry import Risk, Tool, schema

FILE = Path(__file__).resolve().parent.parent / "data" / "reminders.json"
LATE_SECONDS = 90
_lock = threading.Lock()  # tools run in threads; the scheduler runs in the main loop


def _load() -> list[dict]:
    try:
        items = json.loads(FILE.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return []
    return [i for i in items if isinstance(i, dict) and {"id", "text", "at"} <= i.keys()]


def _save(items: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


def _when(at: str, now: datetime) -> datetime | None:
    """ "18:30" means the next time the clock shows it; "2026-12-11 09:00" means exactly then."""
    at = at.strip().replace("T", " ")
    if clock := re.fullmatch(r"(\d{1,2}):(\d{2})", at):
        hour, minute = int(clock[1]), int(clock[2])
        if hour > 23 or minute > 59:
            return None
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return due if due > now else due + timedelta(days=1)
    try:
        return datetime.strptime(at, "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def _spoken(due: datetime, now: datetime) -> str:
    day = "today" if due.date() == now.date() else f"on {due:%A} {due.day} {due:%B}"
    if due.date() == (now + timedelta(days=1)).date():
        day = "tomorrow"
    return f"{due:%H:%M} {day}"


def set_reminder(text: str, minutes: float | None = None, at: str = "", daily: bool = False) -> str:
    now = datetime.now()
    if minutes is not None and 0 < minutes <= 60 * 24 * 366:
        due = now + timedelta(minutes=minutes)
    elif due := _when(at, now):
        if due <= now:
            return "That time has already passed. Nothing was set."
    else:
        return 'Say when: minutes, or at as "HH:MM" or "YYYY-MM-DD HH:MM". Nothing was set.'
    item = {
        "id": uuid.uuid4().hex[:6],
        "text": " ".join(text.split())[:300] or "Time is up",
        "at": due.isoformat(timespec="seconds"),
        "daily": daily,
    }
    with _lock:
        _save([*_load(), item])
    return f"Set for {_spoken(due, now)}{', every day' if daily else ''}: {item['text']}"


def list_reminders() -> str:
    now = datetime.now()
    with _lock:
        items = sorted(_load(), key=lambda i: i["at"])
    if not items:
        return "No reminders set."
    return "\n".join(
        f"[{i['id']}] {_spoken(datetime.fromisoformat(i['at']), now)}"
        f"{' (daily)' if i.get('daily') else ''}: {i['text']}"
        for i in items[:20]
    )


def cancel_reminder(which: str) -> str:
    wanted = which.strip().casefold()
    with _lock:
        items = _load()
        gone = [
            i
            for i in items
            if wanted == "all" or wanted == i["id"] or (wanted and wanted in i["text"].casefold())
        ]
        if not gone:
            return "No reminder matched that."
        _save([i for i in items if i not in gone])
    return "Cancelled: " + ", ".join(i["text"] for i in gone)


def due(now: datetime | None = None) -> list[str]:
    """Take out everything that is due and return what to tell the owner."""
    now = now or datetime.now()
    with _lock:
        keep, ready = [], []
        for item in _load():
            try:
                at = datetime.fromisoformat(item["at"])
            except ValueError, TypeError:
                continue
            if at > now:
                keep.append(item)
                continue
            late = (now - at).total_seconds() > LATE_SECONDS
            ready.append(f"{item['text']} (was due at {at:%H:%M})" if late else item["text"])
            if item.get("daily"):
                while at <= now:
                    at += timedelta(days=1)
                keep.append({**item, "at": at.isoformat(timespec="seconds")})
        if ready:
            _save(keep)
    return ready


TOOLS = [
    Tool(
        name="set_reminder",
        outward=True,
        description="Set a reminder, alarm or timer: give minutes from now, or at.",
        parameters=schema(
            {
                "text": {"type": "string"},
                "minutes": {"type": "number"},
                "at": {"type": "string", "description": '"HH:MM" or "YYYY-MM-DD HH:MM"'},
                "daily": {"type": "boolean"},
            },
            "text",
        ),
        run=set_reminder,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: f"Reminder: {a.get('text', '')}",
    ),
    Tool(
        name="list_reminders",
        description="List the reminders that are set.",
        parameters=schema({}),
        run=list_reminders,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: "List reminders",
        read_only=lambda a: True,
    ),
    Tool(
        name="cancel_reminder",
        description='Cancel a reminder by its id or words in it, or "all".',
        parameters=schema({"which": {"type": "string"}}, "which"),
        run=cancel_reminder,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: f"Cancel reminder: {a.get('which', '')}",
    ),
]
