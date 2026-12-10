"""Live facts from free public APIs that need no key."""

import re
from urllib.parse import quote
from xml.etree import ElementTree

import httpx

from safety.redact import contains_secret
from tools.registry import Risk, Tool, schema

_NEWS = "https://news.google.com/rss"
_INDIA = "hl=en-IN&gl=IN&ceid=IN:en"


def _get(url: str) -> httpx.Response:
    response = httpx.get(url, timeout=8.0, follow_redirects=True)
    response.raise_for_status()
    return response


def _news(query: str) -> str:
    url = f"{_NEWS}/search?q={quote(query)}&{_INDIA}" if query else f"{_NEWS}?{_INDIA}"
    items = ElementTree.fromstring(_get(url).text).findall("./channel/item/title")
    return "\n".join(f"- {t.text}" for t in items[:5]) or "No news found."


def _currency(query: str) -> str:
    found = re.fullmatch(r"([\d.,]*)\s*([A-Za-z]{3})\s*(?:to|in|into|/|)\s*([A-Za-z]{3})?", query)
    if not found:
        raise ValueError("Ask like '100 USD to INR'.")
    amount = float(found[1].replace(",", "") or 1)
    base, target = found[2].upper(), (found[3] or "INR").upper()
    rate = _get(f"https://open.er-api.com/v6/latest/{base}").json().get("rates", {}).get(target)
    if rate is None:
        raise LookupError(f"No rate for {base} to {target}.")
    return f"{amount:g} {base} = {amount * rate:.2f} {target}"


def _crypto(query: str) -> str:
    coin = query.lower() or "bitcoin"
    if not re.fullmatch(r"[a-z0-9\-]{2,40}", coin):
        raise ValueError("Name one coin, such as bitcoin.")
    url = f"https://api.coingecko.com/api/v3/simple/price?ids={coin}&vs_currencies=inr,usd"
    price = _get(url).json().get(coin)
    if not price:
        raise LookupError(f"I do not know the coin {coin!r}.")
    return f"{coin}: Rs {price['inr']:,} (${price['usd']:,})"


def _meaning(query: str) -> str:
    if not re.fullmatch(r"[A-Za-z][A-Za-z' \-]{0,40}", query):
        raise ValueError("Give one English word.")
    entry = _get(f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(query)}").json()[0]
    return "\n".join(
        f"{m['partOfSpeech']}: {m['definitions'][0]['definition']}" for m in entry["meanings"][:3]
    )


def _joke(query: str) -> str:
    url = "https://v2.jokeapi.dev/joke/Programming,Misc,Pun?safe-mode&type=single"
    return str(_get(url).json()["joke"])


def _pincode(query: str) -> str:
    if not re.fullmatch(r"[1-9]\d{5}", query):
        raise ValueError("A pincode has six digits.")
    offices = _get(f"https://api.postalpincode.in/pincode/{query}").json()[0].get("PostOffice")
    if not offices:
        raise LookupError("No such pincode.")
    first = offices[0]
    names = ", ".join(o["Name"] for o in offices[:4])
    return f"{query}: {names} ({first['District']}, {first['State']})"


_KINDS = {
    "news": _news,
    "currency": _currency,
    "crypto": _crypto,
    "meaning": _meaning,
    "joke": _joke,
    "pincode": _pincode,
}


def info(kind: str, query: str = "") -> str:
    return _KINDS[kind](query.strip())


TOOLS = [
    Tool(
        name="info",
        description="Live news, currency, crypto price, word meaning, joke or Indian pincode.",
        parameters=schema(
            {"kind": {"type": "string", "enum": list(_KINDS)}, "query": {"type": "string"}},
            "kind",
        ),
        run=info,
        risk=lambda a: Risk.BLOCKED if contains_secret(a.get("query", "")) else Risk.SAFE,
        summary=lambda a: f"Look up {a.get('kind', '')} {a.get('query', '')}".strip(),
        untrusted=True,
    )
]
