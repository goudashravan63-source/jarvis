"""Count answered requests per provider per day, so we can warn before a free limit runs out.

Counts only (no prompts, no keys). Stored in data/usage.json, which is never committed.
"""

import json
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any

WARN_AT = 0.8


class UsageTracker:
    def __init__(
        self,
        path: Path,
        limits: Mapping[str, int | None],
        today: Callable[[], date] = date.today,
        on_warning: Callable[[dict[str, Any]], None] = lambda event: None,
    ) -> None:
        self._path = Path(path)
        self._limits = {name: limit for name, limit in limits.items() if limit}
        self._today = today
        self._on_warning = on_warning
        self._day = today()
        self._requests: dict[str, int] = {}
        self._load()

    def __call__(self, event: dict[str, Any]) -> None:
        """Router event hook: count a request when a provider actually answered."""
        if event.get("outcome") != "ok":
            return
        self._roll_over()
        name = str(event["provider"])
        before = self._requests.get(name, 0)
        self._requests[name] = before + 1
        self._save()
        limit = self._limits.get(name)
        if limit and before < limit * WARN_AT <= before + 1:
            self._on_warning({"provider": name, "outcome": "usage_warning", **self._warning(name)})

    def count(self, name: str) -> int:
        self._roll_over()
        return self._requests.get(name, 0)

    def warnings(self) -> list[dict[str, Any]]:
        self._roll_over()
        return [self._warning(n) for n in self._limits if self._is_near(n)]

    def snapshot(self, names: list[str]) -> dict[str, dict[str, Any]]:
        return {n: {"used_today": self.count(n), "daily_limit": self._limits.get(n)} for n in names}

    def _is_near(self, name: str) -> bool:
        return self._requests.get(name, 0) >= self._limits[name] * WARN_AT

    def _warning(self, name: str) -> dict[str, Any]:
        used, limit = self._requests.get(name, 0), self._limits[name]
        return {
            "provider": name,
            "used": used,
            "limit": limit,
            "percent": round(used * 100 / limit),
        }

    def _roll_over(self) -> None:
        if self._today() != self._day:
            self._day = self._today()
            self._requests = {}

    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if data.get("date") == self._day.isoformat():
                self._requests = {str(k): int(v) for k, v in data["requests"].items()}
        except OSError, ValueError, KeyError, AttributeError, TypeError:
            self._requests = {}  # missing or damaged file: start fresh, never crash

    def _save(self) -> None:
        data = {"date": self._day.isoformat(), "requests": self._requests}
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(data), encoding="utf-8")
        except OSError:
            pass  # counting in memory still works
