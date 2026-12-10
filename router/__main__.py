"""Run the router:  uv run python -m router"""

import dataclasses
import os
from collections.abc import Mapping
from pathlib import Path

import httpx
import uvicorn
from dotenv import load_dotenv

from router.config import load_config
from router.core import Router
from router.eventlog import JsonlLog
from router.health import ProviderHealth
from router.server import create_app
from router.usage import UsageTracker

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "router" / "config.yaml"
DEFAULT_LOG = ROOT / "logs" / "router.log"
DEFAULT_USAGE = ROOT / "data" / "usage.json"


def build_router(
    config_path: Path, env: Mapping[str, str], log_path: Path, usage_path: Path | None = None
) -> tuple[Router, UsageTracker]:
    config = load_config(config_path)
    providers = config.providers
    # inside Docker, Ollama is on the host computer, not on "localhost"
    if address := env.get("OLLAMA_BASE_URL", "").strip().rstrip("/"):
        providers = [
            dataclasses.replace(p, base_url=address) if p.name == "ollama" else p for p in providers
        ]
    log = JsonlLog(log_path)
    usage = UsageTracker(
        usage_path or DEFAULT_USAGE,
        {p.name: p.daily_request_limit for p in providers},
        on_warning=log,
    )

    def on_event(event: dict) -> None:
        log(event)
        usage(event)

    # connect fast so a dead provider is skipped quickly; read is generous for slow first tokens
    timeout = httpx.Timeout(config.timeout_seconds, connect=5.0)
    router = Router(
        providers=providers,
        health=ProviderHealth(config.cooldowns),
        client=httpx.AsyncClient(timeout=timeout),
        env=env,
        on_event=on_event,
    )
    return router, usage


def main() -> None:
    load_dotenv(ROOT / ".env")
    router, usage = build_router(DEFAULT_CONFIG, os.environ, DEFAULT_LOG)
    port = int(os.environ.get("JARVIS_ROUTER_PORT", "8765"))
    # 127.0.0.1 only: nobody else on the network can use your keys
    uvicorn.run(create_app(router, usage), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
