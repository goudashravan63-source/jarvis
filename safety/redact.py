"""Strip secret values out of any text before it is logged or shown to a model."""

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSW|_PWD$|CREDENTIAL|CONNECTION_STRING", re.I)
HIDDEN = "[secret hidden]"

_SHAPES = re.compile(
    r"gsk_[A-Za-z0-9]{20,}"
    r"|sk-[A-Za-z0-9_\-]{20,}"
    r"|sk_[A-Za-z0-9]{20,}"
    r"|xai-[A-Za-z0-9]{20,}"
    r"|AIza[A-Za-z0-9_\-]{30,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}"
    r"|github_pat_[A-Za-z0-9_]{30,}"
    r"|AKIA[A-Z0-9]{16}"
    r"|1//[A-Za-z0-9_\-]{30,}|ya29\.[A-Za-z0-9_\-]{30,}|GOCSPX-[A-Za-z0-9_\-]{20,}"
    r"|\b\d{8,10}:AA[A-Za-z0-9_\-]{32,}"
    # Only what looks like key material: a fake header must not hide the commands after it.
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"(?:\s|\\[rn]|(?:Proc-Type|DEK-Info):[^\r\n\\]*|[A-Za-z0-9+/=]{16,})*"
    r"(?:(?:[A-Za-z0-9+/=]{1,15}(?:\s|\\[rn])*)?-----END [A-Z ]*PRIVATE KEY-----)?"
)


def _secret_values() -> list[str]:
    values = {v for name, v in os.environ.items() if SECRET_NAME.search(name)}
    try:
        for line in (ROOT / ".env").read_text("utf-8", errors="replace").splitlines():
            name, sep, value = line.partition("=")
            if sep and SECRET_NAME.search(name):
                values.add(value.strip().strip("'\""))
    except OSError:
        pass
    return sorted((v for v in values if len(v) >= 8), key=len, reverse=True)


def redact(text: str) -> str:
    for value in _secret_values():
        text = text.replace(value, HIDDEN)
    return _SHAPES.sub(HIDDEN, text)


def contains_secret(text: str) -> bool:
    return redact(text) != text
