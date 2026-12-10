"""Provider health: who is benched, for how long, and when they come back."""

import re
import time
from collections.abc import Callable, Mapping
from enum import StrEnum


class FailureKind(StrEnum):
    RATE_LIMIT = "rate_limit"  # 429: out of free quota for now
    SERVER = "server"  # 5xx, timeout, no connection
    AUTH = "auth"  # 401/403: bad or expired key
    BAD_REQUEST = "bad_request"  # other 4xx: our request was wrong, provider is fine


# Failures that bench a provider. BAD_REQUEST never does.
_BENCHING = (FailureKind.RATE_LIMIT, FailureKind.SERVER, FailureKind.AUTH)

_DURATION = re.compile(r"^(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?!s))?(?:(\d+(?:\.\d+)?)s)?$")


def _parse_duration(text: str) -> float | None:
    """Parse '7', '2m59.56s', '1h2m3s', '250ms' into seconds."""
    text = text.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    if text.endswith("ms"):
        try:
            return round(float(text[:-2]) / 1000, 3)
        except ValueError:
            return None
    match = _DURATION.match(text)
    if not match or not any(match.groups()):
        return None
    hours, minutes, seconds = (float(g) if g else 0.0 for g in match.groups())
    return round(hours * 3600 + minutes * 60 + seconds, 3)


def parse_retry_after(headers: Mapping[str, str]) -> float | None:
    """How many seconds until a rate-limited provider works again, if it told us.

    Prefers the standard `retry-after`; falls back to Groq-style
    `x-ratelimit-reset-*` headers. Returns None when nothing usable is sent.
    """
    value = headers.get("retry-after")
    if value is not None:
        try:
            return float(value)
        except ValueError:
            return None  # an HTTP-date or garbage: use the default cooldown instead
    resets = [
        parsed
        for name in ("x-ratelimit-reset-requests", "x-ratelimit-reset-tokens")
        if (raw := headers.get(name)) is not None and (parsed := _parse_duration(raw)) is not None
    ]
    return min(resets) if resets else None


class ProviderHealth:
    """Remembers which providers are cooling down. Cooldowns expire on their own,
    which is what brings Jarvis back to provider #1 once its limit resets."""

    def __init__(
        self,
        cooldowns: Mapping[FailureKind, float],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cooldowns = dict(cooldowns)
        self._clock = clock
        self._until: dict[str, float] = {}
        self._last_failure: dict[str, FailureKind] = {}

    def mark_failure(self, name: str, kind: FailureKind, retry_after: float | None = None) -> None:
        self._last_failure[name] = kind
        if kind not in _BENCHING:
            return
        seconds = retry_after if retry_after is not None else self._cooldowns[kind]
        self._until[name] = self._clock() + seconds

    def mark_success(self, name: str) -> None:
        self._until.pop(name, None)

    def seconds_left(self, name: str) -> float:
        return max(0.0, self._until.get(name, 0.0) - self._clock())

    def is_available(self, name: str) -> bool:
        return self.seconds_left(name) <= 0

    def snapshot(self, names: list[str]) -> dict[str, dict[str, object]]:
        return {
            name: {
                "available": self.is_available(name),
                "cooldown_seconds_left": round(self.seconds_left(name)),
                "last_failure": (
                    self._last_failure[name].value if name in self._last_failure else None
                ),
            }
            for name in names
        }
