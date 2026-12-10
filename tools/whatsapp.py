"""Send a WhatsApp message through the official web app, checking the chat before sending."""

import re
import time

from safety.redact import contains_secret
from tools import _screen, desktop, web
from tools.registry import Risk, Tool, schema

URL = "https://web.whatsapp.com/"


def _words(name: str) -> list[str]:
    return re.sub(r"[^\w ]", " ", name.casefold()).split()


def same_contact(wanted: str, shown: str) -> bool:
    """The open chat's name must be, or begin with, the name the owner said."""
    want, have = _words(wanted), _words(shown)
    return bool(want) and have[: len(want)] == want


def _in_front() -> None:
    if "whatsapp" not in _screen.foreground_title().lower():
        raise OSError("WhatsApp is not in front, so I did not type anything.")


def _click(target: str, tries: int = 1) -> None:
    for attempt in range(tries):
        if place := _screen.locate(target):
            _screen.click(*place)
            time.sleep(0.5)
            return
        if attempt + 1 < tries:
            time.sleep(3.0)
    raise LookupError(
        f"I could not find {target}. If WhatsApp shows a QR code, scan it once with your phone."
    )


def _open() -> None:
    _screen.uncover()
    try:
        desktop.focus_window("whatsapp")
    except LookupError:
        web.browse(URL)
        time.sleep(4.0)
    time.sleep(0.5)


def send_whatsapp(contact: str, message: str) -> str:
    text = " ".join(message.split())  # a line break would send half a message
    _open()
    _click("the WhatsApp chat search box, labelled 'Search' or 'Search or start a new chat'", 4)
    _in_front()
    desktop.press(desktop.parse_hotkey("ctrl+a"))
    desktop.type_text(contact)
    time.sleep(1.5)
    _click(f"the chat or contact named '{contact}' in the search results list on the left")
    time.sleep(0.8)
    shown = str(
        _screen.ask_json(
            "In WhatsApp, what name is in the header at the top of the open conversation on the "
            'right? Reply as JSON {"name": "..."}; use an empty string if no chat is open.'
        ).get("name", "")
    )
    if not same_contact(contact, shown):
        raise LookupError(
            f"Not sent: the open chat is {shown or 'unclear'!r}, not {contact!r}. "
            "Say the name exactly as it is saved."
        )
    _click("the message box at the bottom, labelled 'Type a message'")
    _in_front()
    desktop.type_text(text)
    time.sleep(0.3)
    _in_front()
    desktop.press([0x0D])
    return f"Sent to {shown}: {text}"


TOOLS = [
    Tool(
        name="send_whatsapp",
        outward=True,
        description="Send a WhatsApp message to a contact. Use only this for WhatsApp messages.",
        parameters=schema(
            {"contact": {"type": "string"}, "message": {"type": "string"}}, "contact", "message"
        ),
        run=send_whatsapp,
        risk=lambda a: (
            Risk.BLOCKED
            if contains_secret(a.get("message", "")) or not _words(a.get("contact", ""))
            else Risk.RISKY
        ),
        summary=lambda a: f"Send to {a.get('contact', '')} on WhatsApp: {a.get('message', '')}",
        untrusted=True,
    )
]
