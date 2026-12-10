"""Usage tracking: count answered requests per provider per day and warn before a limit."""

import json
from datetime import date

from router.usage import UsageTracker


class FakeDay:
    def __init__(self) -> None:
        self.today = date(2026, 12, 9)

    def __call__(self) -> date:
        return self.today


def make(tmp_path, limits=None):
    day = FakeDay()
    tracker = UsageTracker(tmp_path / "usage.json", limits or {}, today=day)
    return tracker, day


def ok(provider: str) -> dict:
    return {"provider": provider, "outcome": "ok", "status": 200}


def test_counts_only_successful_requests(tmp_path):
    t, _ = make(tmp_path)
    t(ok("groq"))
    t(ok("groq"))
    t({"provider": "groq", "outcome": "failed", "reason": "rate_limit", "status": 429})
    t({"provider": "gemini", "outcome": "skipped", "reason": "no_key"})
    assert t.count("groq") == 2
    assert t.count("gemini") == 0


def test_counts_reset_on_a_new_day(tmp_path):
    t, day = make(tmp_path)
    t(ok("groq"))
    day.today = date(2026, 12, 10)
    assert t.count("groq") == 0
    t(ok("groq"))
    assert t.count("groq") == 1


def test_counts_survive_a_restart(tmp_path):
    t, day = make(tmp_path)
    t(ok("groq"))
    t(ok("groq"))
    again = UsageTracker(tmp_path / "usage.json", {}, today=day)
    assert again.count("groq") == 2


def test_new_day_after_restart_starts_from_zero(tmp_path):
    t, day = make(tmp_path)
    t(ok("groq"))
    day.today = date(2026, 12, 11)
    again = UsageTracker(tmp_path / "usage.json", {}, today=day)
    assert again.count("groq") == 0


def test_corrupt_usage_file_is_ignored_not_fatal(tmp_path):
    (tmp_path / "usage.json").write_text("{not json", encoding="utf-8")
    t, _ = make(tmp_path)
    assert t.count("groq") == 0
    t(ok("groq"))
    assert t.count("groq") == 1


def test_unwritable_location_never_crashes(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    t = UsageTracker(blocker / "usage.json", {}, today=FakeDay())
    t(ok("groq"))  # must not raise
    assert t.count("groq") == 1


def test_warns_at_80_percent_of_daily_limit(tmp_path):
    t, _ = make(tmp_path, {"openrouter": 10})
    for _ in range(7):
        t(ok("openrouter"))
    assert t.warnings() == []
    t(ok("openrouter"))  # 8 of 10
    assert t.warnings() == [{"provider": "openrouter", "used": 8, "limit": 10, "percent": 80}]


def test_provider_without_limit_never_warns(tmp_path):
    t, _ = make(tmp_path, {"openrouter": 10})
    for _ in range(500):
        t(ok("groq"))
    assert t.warnings() == []


def test_snapshot_lists_used_and_limit(tmp_path):
    t, _ = make(tmp_path, {"openrouter": 50})
    t(ok("openrouter"))
    snap = t.snapshot(["groq", "openrouter"])
    assert snap["openrouter"] == {"used_today": 1, "daily_limit": 50}
    assert snap["groq"] == {"used_today": 0, "daily_limit": None}


def test_file_contains_no_secrets_just_counts(tmp_path):
    t, _ = make(tmp_path)
    t(ok("groq"))
    data = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    assert data == {"date": "2026-12-09", "requests": {"groq": 1}}


def test_crossing_80_percent_warns_once(tmp_path):
    warned: list[dict] = []
    day = FakeDay()
    t = UsageTracker(tmp_path / "u.json", {"openrouter": 10}, today=day, on_warning=warned.append)
    for _ in range(10):
        t(ok("openrouter"))
    assert [w["used"] for w in warned] == [8]
    assert warned[0]["outcome"] == "usage_warning"
