"""Check every configured provider with one tiny real request: key valid? model ID real? how fast?

    uv run python scripts/check_providers.py            # free providers only
    uv run python scripts/check_providers.py --paid     # also call xAI (may cost money)

Keys are read from .env and never printed.
"""

import os
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from router.config import load_config  # noqa: E402

PAID = {"xai"}


def main() -> int:
    load_dotenv(ROOT / ".env")
    include_paid = "--paid" in sys.argv
    config = load_config(ROOT / "router" / "config.yaml")
    bad = 0
    for p in config.providers:
        if p.name in PAID and not include_paid:
            print(f"{p.name:11} skipped (paid service; use --paid to test)")
            continue
        if not p.is_configured(os.environ):
            print(f"{p.name:11} no key in .env")
            continue
        key = p.api_key(os.environ)
        headers = {"authorization": f"Bearer {key}"} if key else {}
        body = {
            "model": p.model,
            "max_tokens": 60,
            "messages": [{"role": "user", "content": "Say hello as Jarvis in one short sentence."}],
        }
        started = time.perf_counter()
        try:
            r = httpx.post(f"{p.base_url}/chat/completions", headers=headers, json=body, timeout=45)
        except httpx.HTTPError as exc:
            print(
                f"{p.name:11} FAIL {type(exc).__name__} after {time.perf_counter() - started:.1f}s"
            )
            bad += 1
            continue
        took = time.perf_counter() - started
        if r.status_code == 200:
            print(f"{p.name:11} OK   {took:5.1f}s  model={p.model}")
        else:
            detail = r.text[:120].replace("\n", " ")
            if key:
                detail = detail.replace(key, "***")
            print(f"{p.name:11} FAIL status={r.status_code} {took:.1f}s  model={p.model}  {detail}")
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
