"""Append router events (which provider answered, who failed and why) to a JSON-lines file."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class JsonlLog:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def __call__(self, event: dict[str, Any]) -> None:
        line = json.dumps({"time": datetime.now(UTC).isoformat(timespec="milliseconds"), **event})
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass  # logging must never take the assistant down
