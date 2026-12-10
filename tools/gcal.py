"""Google Calendar through the official API. Offered only after the owner has signed in."""

from datetime import datetime, timedelta

from tools import _google
from tools.registry import Risk, Tool, schema

API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def calendar_events(days: int = 1) -> str:
    now = datetime.now().astimezone()
    end = now.replace(hour=23, minute=59) + timedelta(days=max(1, min(days, 31)) - 1)
    try:
        items = _google.call(
            "GET",
            API,
            params={
                "timeMin": now.isoformat(timespec="seconds"),
                "timeMax": end.isoformat(timespec="seconds"),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": 20,
            },
        ).get("items", [])
    except _google.GoogleError as exc:
        return str(exc)
    lines = []
    for event in items:
        start = event.get("start", {})
        when = start.get("dateTime") or start.get("date", "")
        lines.append(f"{when[:16].replace('T', ' ')}: {event.get('summary', '(no title)')}")
    return "\n".join(lines) or "Nothing on the calendar."


def add_event(title: str, start: str, minutes: int = 60) -> str:
    try:
        begin = datetime.strptime(start.strip().replace("T", " "), "%Y-%m-%d %H:%M").astimezone()
    except ValueError:
        return 'Not added: start must be "YYYY-MM-DD HH:MM".'
    end = begin + timedelta(minutes=max(1, min(minutes, 1440)))
    try:
        _google.call(
            "POST",
            API,
            json={
                "summary": " ".join(title.split())[:200],
                "start": {"dateTime": begin.isoformat()},
                "end": {"dateTime": end.isoformat()},
            },
        )
    except _google.GoogleError as exc:
        return f"Not added: {exc}"
    return f"Added {title} on {begin:%A} {begin.day} {begin:%B} at {begin:%H:%M}."


TOOLS = (
    [
        Tool(
            name="calendar_events",
            description="The user's Google Calendar, from now. days=1 is today.",
            parameters=schema({"days": {"type": "integer"}}),
            run=calendar_events,
            risk=lambda a: Risk.SAFE,
            summary=lambda a: "Check your calendar",
            untrusted=True,  # invitations are written by other people
            read_only=lambda a: True,
        ),
        Tool(
            name="add_event",
            description="Add a calendar event.",
            parameters=schema(
                {
                    "title": {"type": "string"},
                    "start": {"type": "string", "description": '"YYYY-MM-DD HH:MM"'},
                    "minutes": {"type": "integer"},
                },
                "title",
                "start",
            ),
            run=add_event,
            risk=lambda a: Risk.SAFE,  # no guests, easy to delete; asks after untrusted text
            summary=lambda a: f"Add event: {a.get('title', '')} at {a.get('start', '')}",
        ),
    ]
    if _google.connected()
    else []
)
