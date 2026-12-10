"""Wiring: config + environment + log file become a ready-to-serve router."""

import json
from pathlib import Path

from router.__main__ import build_router
from router.eventlog import JsonlLog

CONFIG = Path(__file__).parent.parent / "router" / "config.yaml"


def test_build_router_without_keys_leaves_only_ollama_ready(tmp_path):
    router, _ = build_router(CONFIG, {}, tmp_path / "router.log", tmp_path / "usage.json")
    ready = [p["name"] for p in router.status() if p["has_key"]]
    assert ready == ["ollama"]


def test_build_router_with_a_key_marks_that_provider_ready(tmp_path):
    router, _ = build_router(
        CONFIG, {"GROQ_API_KEY": "x"}, tmp_path / "router.log", tmp_path / "usage.json"
    )
    ready = [p["name"] for p in router.status() if p["has_key"]]
    assert ready == ["groq", "groq-small", "ollama"]


def test_jsonl_log_writes_one_json_line_per_event_with_timestamp(tmp_path):
    path = tmp_path / "logs" / "router.log"  # folder does not exist yet
    log = JsonlLog(path)
    log({"provider": "groq", "outcome": "ok"})
    log({"provider": "gemini", "outcome": "failed", "reason": "rate_limit"})
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [e["provider"] for e in lines] == ["groq", "gemini"]
    assert all("time" in e for e in lines)


def test_jsonl_log_never_crashes_the_router_if_disk_write_fails(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    log = JsonlLog(blocker / "router.log")  # parent is a file: cannot create
    log({"provider": "groq", "outcome": "ok"})  # must not raise
