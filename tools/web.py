"""Open a web page or a web search in the default browser. Only http and https ever."""

import re
import webbrowser
from urllib.parse import quote_plus, unquote, urlsplit

from safety.redact import contains_secret
from tools.registry import Risk, Tool, schema

_ADDRESS = re.compile(r"([A-Za-z0-9\-]+\.)+[A-Za-z]{2,}(:\d+)?([/?#]\S*)?")


def build_url(target: str) -> str:
    text = target.strip()
    if not text or len(text) > 2000 or any(ord(c) < 32 for c in text):
        raise PermissionError("That is not something I can open.")
    if text.startswith(("\\", "//")) or re.match(r"[A-Za-z]:", text):
        raise PermissionError("Only web pages can be opened, not files or network shares.")
    if contains_secret(text) or contains_secret(unquote(text)):
        raise PermissionError("That address contains a secret.")
    scheme = re.match(r"([A-Za-z][A-Za-z0-9+.\-]*):(?!\s)", text)
    if scheme and scheme[1].lower() in ("http", "https"):
        url = text
    elif _ADDRESS.fullmatch(text):
        url = f"https://{text}"
    elif scheme:
        raise PermissionError("Only http and https addresses can be opened.")
    else:
        return f"https://www.google.com/search?q={quote_plus(text)}"
    parts = urlsplit(url)
    if "\\" in url or " " in url or not parts.hostname or "@" in parts.netloc:
        raise PermissionError("That web address looks unsafe.")
    return url


def browse(url: str) -> None:
    if not webbrowser.open(url):
        raise OSError("No web browser could be opened.")


def open_url(target: str) -> str:
    url = build_url(target)
    browse(url)
    return f"Opened {url}"


def _risk(args: dict) -> Risk:
    try:
        build_url(args.get("target", ""))
    except PermissionError, ValueError:
        return Risk.BLOCKED
    return Risk.SAFE


TOOLS = [
    Tool(
        name="open_url",
        outward=True,
        description="Open a web address, or web-search any other text, in the browser.",
        parameters=schema({"target": {"type": "string"}}, "target"),
        run=open_url,
        risk=_risk,
        summary=lambda a: f"Open in the browser: {a.get('target', '')}",
    )
]
