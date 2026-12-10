"""Gmail through Google's official API. Offered only after the owner has signed in."""

import base64
from email.message import EmailMessage
from email.utils import parseaddr

from tools import _google
from tools.registry import Risk, Tool, schema

API = "https://gmail.googleapis.com/gmail/v1/users/me"


def read_email(query: str = "is:unread in:inbox", count: int = 5) -> str:
    try:
        found = _google.call(
            "GET", f"{API}/messages", params={"q": query, "maxResults": max(1, min(count, 10))}
        ).get("messages", [])
        lines = []
        for item in found:
            mail = _google.call(
                "GET",
                f"{API}/messages/{item['id']}",
                params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
            )
            head = {h["name"]: h["value"] for h in mail.get("payload", {}).get("headers", [])}
            lines.append(
                f"From {head.get('From', '?')}: {head.get('Subject', '(no subject)')}. "
                f"{mail.get('snippet', '')[:160]}"
            )
    except _google.GoogleError as exc:
        return str(exc)
    return "\n".join(lines) or "No mail matches."


def send_email(to: str, subject: str, body: str) -> str:
    address = parseaddr(to)[1]
    if "@" not in address or "," in to or ";" in to:
        return "Not sent: give one full email address."
    message = EmailMessage()
    message["To"] = address
    message["Subject"] = " ".join(subject.split())[:200]
    message.set_content(body)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    try:
        _google.call("POST", f"{API}/messages/send", json={"raw": raw})
    except _google.GoogleError as exc:
        return f"Not sent: {exc}"
    return f"Sent to {address}."


TOOLS = (
    [
        Tool(
            name="read_email",
            description="Read recent mail. query uses Gmail search; default is unread.",
            parameters=schema({"query": {"type": "string"}, "count": {"type": "integer"}}),
            run=read_email,
            risk=lambda a: Risk.SAFE,
            summary=lambda a: "Read your mail",
            untrusted=True,
            read_only=lambda a: True,
        ),
        Tool(
            name="send_email",
            description="Send an email. Use only an address the user gave or that you know.",
            parameters=schema(
                {k: {"type": "string"} for k in ("to", "subject", "body")}, "to", "subject", "body"
            ),
            run=send_email,
            risk=lambda a: Risk.RISKY,
            summary=lambda a: f"Email {a.get('to', '?')}: {a.get('subject', '')}",
            outward=True,
        ),
    ]
    if _google.connected()
    else []
)
