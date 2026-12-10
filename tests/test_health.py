"""Provider health: cooldowns decide who gets skipped, and expire so we return to #1."""

from router.health import FailureKind, ProviderHealth, parse_retry_after


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_health() -> tuple[ProviderHealth, FakeClock]:
    clock = FakeClock()
    cooldowns = {
        FailureKind.RATE_LIMIT: 60.0,
        FailureKind.SERVER: 30.0,
        FailureKind.AUTH: 3600.0,
    }
    return ProviderHealth(cooldowns=cooldowns, clock=clock), clock


def test_unknown_provider_is_available():
    health, _ = make_health()
    assert health.is_available("groq")


def test_rate_limit_puts_provider_in_cooldown_until_it_expires():
    health, clock = make_health()
    health.mark_failure("groq", FailureKind.RATE_LIMIT)
    assert not health.is_available("groq")
    clock.now += 59
    assert not health.is_available("groq")
    clock.now += 2
    assert health.is_available("groq")


def test_retry_after_overrides_default_cooldown():
    health, clock = make_health()
    health.mark_failure("groq", FailureKind.RATE_LIMIT, retry_after=5.0)
    clock.now += 6
    assert health.is_available("groq")


def test_auth_failure_has_long_cooldown():
    health, clock = make_health()
    health.mark_failure("gemini", FailureKind.AUTH)
    clock.now += 3599
    assert not health.is_available("gemini")


def test_bad_request_does_not_cool_down():
    health, _ = make_health()
    health.mark_failure("groq", FailureKind.BAD_REQUEST)
    assert health.is_available("groq")


def test_success_clears_cooldown():
    health, _ = make_health()
    health.mark_failure("groq", FailureKind.SERVER)
    health.mark_success("groq")
    assert health.is_available("groq")


def test_snapshot_reports_seconds_left():
    health, clock = make_health()
    health.mark_failure("groq", FailureKind.RATE_LIMIT)
    clock.now += 10
    snap = health.snapshot(["groq", "gemini"])
    assert snap["groq"]["available"] is False
    assert snap["groq"]["cooldown_seconds_left"] == 50
    assert snap["groq"]["last_failure"] == "rate_limit"
    assert snap["gemini"]["available"] is True


def test_parse_retry_after_plain_seconds():
    assert parse_retry_after({"retry-after": "7"}) == 7.0


def test_parse_retry_after_groq_reset_format():
    # Groq sends e.g. x-ratelimit-reset-requests: "2m59.56s"
    assert parse_retry_after({"x-ratelimit-reset-requests": "2m59.56s"}) == 179.56


def test_parse_retry_after_prefers_retry_after_header():
    headers = {"retry-after": "3", "x-ratelimit-reset-requests": "1m"}
    assert parse_retry_after(headers) == 3.0


def test_parse_retry_after_missing_or_garbage_returns_none():
    assert parse_retry_after({}) is None
    assert parse_retry_after({"retry-after": "soon"}) is None
