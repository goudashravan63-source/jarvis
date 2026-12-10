"""Look a topic up on Wikipedia (official API), show the page and return its introduction."""

from urllib.parse import quote

import httpx

from safety.redact import contains_secret
from tools import web
from tools.registry import Risk, Tool, schema

API = "https://en.wikipedia.org/w/api.php"


def wikipedia(topic: str, show: bool = True) -> str:
    response = httpx.get(
        API,
        params={
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": topic,
            "gsrlimit": 1,
            "prop": "extracts",
            "exintro": 1,
            "explaintext": 1,
        },
        headers={"user-agent": "Jarvis-assistant/1.0"},
        timeout=10.0,
    )
    response.raise_for_status()
    pages = response.json().get("query", {}).get("pages", {})
    if not pages:
        raise LookupError(f"Wikipedia has nothing on {topic!r}.")
    page = next(iter(pages.values()))
    if show:
        web.browse(f"https://en.wikipedia.org/wiki/{quote(page['title'].replace(' ', '_'))}")
    return f"{page['title']}: {page.get('extract', '')[:1800]}"


TOOLS = [
    Tool(
        name="wikipedia",
        description="Open a Wikipedia article and get its introduction to summarise.",
        parameters=schema({"topic": {"type": "string"}}, "topic"),
        run=wikipedia,
        risk=lambda a: Risk.BLOCKED if contains_secret(a.get("topic", "")) else Risk.SAFE,
        summary=lambda a: f"Look up {a.get('topic', '')} on Wikipedia",
        untrusted=True,
    )
]
