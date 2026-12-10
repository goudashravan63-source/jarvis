"""The morning briefing: weather (Open-Meteo, free, no key), reminders, calendar and mail."""

import os
import re
from pathlib import Path

import httpx

from tools import _google, gcal, gmail, reminders
from tools.registry import Risk, Tool, schema

ABOUT = Path(__file__).resolve().parent.parent / "data" / "about_me.md"
GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
_SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy"}


def _home() -> str:
    try:
        found = re.search(r"^city:[ \t]*(.+)$", ABOUT.read_text(encoding="utf-8-sig"), re.I | re.M)
    except OSError:
        found = None
    return found[1].strip() if found else os.environ.get("JARVIS_CITY", "").strip()


def _sky(code: int) -> str:
    if code >= 95:
        return "thunderstorms"
    if code >= 51:
        return "snow" if 71 <= code <= 77 or code in (85, 86) else "rain"
    return _SKY.get(code, "cloudy")


def weather(city: str) -> str:
    try:
        places = httpx.get(GEOCODE, params={"name": city, "count": 1}, timeout=10).json()
        place = places["results"][0]
        data = httpx.get(
            FORECAST,
            params={
                "latitude": place["latitude"],
                "longitude": place["longitude"],
                "current": "temperature_2m,weather_code",
                "daily": "temperature_2m_max,temperature_2m_min,"
                "precipitation_probability_max,weather_code",
                "forecast_days": 2,
                "timezone": "auto",
            },
            timeout=10,
        ).json()
        now, day = data["current"], data["daily"]
        lines = [
            f"{place['name']} now: {now['temperature_2m']:.0f}°C, {_sky(now['weather_code'])}."
        ]
        for i, label in enumerate(("Today", "Tomorrow")):
            lines.append(
                f"{label}: {day['temperature_2m_min'][i]:.0f} to "
                f"{day['temperature_2m_max'][i]:.0f}°C, {_sky(day['weather_code'][i])}, "
                f"{day['precipitation_probability_max'][i] or 0}% chance of rain."
            )
    except httpx.HTTPError, ValueError, KeyError, IndexError, TypeError:
        return f"Weather for {city} is not available right now."
    return "\n".join(lines)


def briefing(city: str = "") -> str:
    where = city.strip() or _home()
    parts = [weather(where) if where else "No city known: ask which city they live in."]
    parts.append("Reminders:\n" + reminders.list_reminders())
    if _google.connected():
        parts.append("Calendar today:\n" + gcal.calendar_events(1))
        parts.append("Unread mail:\n" + gmail.read_email(count=3))
    return "\n\n".join(parts)


TOOLS = [
    Tool(
        name="briefing",
        description="Weather, reminders, calendar and new mail. For good morning, weather, "
        "or 'my day'. city only if they name one.",
        parameters=schema({"city": {"type": "string"}}),
        run=briefing,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: "Your briefing",
        untrusted=True,  # mail and invitations are written by other people
        read_only=lambda a: not a.get("city"),  # a city name is sent to the weather service
    )
]
