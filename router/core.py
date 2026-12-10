"""The failover loop: try providers in order, bench the ones that fail, return the first answer."""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from router.compat import adapt
from router.config import Provider
from router.health import FailureKind, ProviderHealth, parse_retry_after


@dataclass
class OpenResult:
    """An open (not yet read) response from the provider that answered."""

    provider: str
    response: httpx.Response


class AllProvidersFailed(Exception):
    def __init__(self, attempts: list[dict[str, Any]]) -> None:
        self.attempts = attempts
        super().__init__(
            "all providers failed: " + ", ".join(f"{a['provider']}={a['reason']}" for a in attempts)
        )


def classify_status(status: int) -> FailureKind:
    if status == 429:
        return FailureKind.RATE_LIMIT
    if status in (401, 403):
        return FailureKind.AUTH
    if status == 408 or status >= 500:
        return FailureKind.SERVER
    return FailureKind.BAD_REQUEST


async def _error_detail(response: httpx.Response, key: str | None) -> str:
    """The provider's own explanation, shortened, with the key masked. Closes the response."""
    try:
        text = (await response.aread()).decode("utf-8", errors="replace")
    except httpx.HTTPError:
        return ""
    finally:
        await response.aclose()
    if key:
        text = text.replace(key, "***")
    return " ".join(text.split())[:300]


class Router:
    def __init__(
        self,
        providers: list[Provider],
        health: ProviderHealth,
        client: httpx.AsyncClient,
        env: Mapping[str, str],
        on_event: Callable[[dict[str, Any]], None] = lambda event: None,
    ) -> None:
        self.providers = providers
        self.health = health
        self.client = client
        self.env = env
        self._emit = on_event

    async def open(self, body: dict[str, Any]) -> OpenResult:
        """Send `body` to the first healthy provider. Works for streaming and normal requests."""
        attempts: list[dict[str, Any]] = []
        for provider in self.providers:
            if not provider.is_configured(self.env):
                self._skip(provider, "no_key", attempts)
            elif not self.health.is_available(provider.name):
                self._skip(provider, "cooldown", attempts)
            else:
                result = await self._try(provider, body, attempts)
                if result is not None:
                    return result
        raise AllProvidersFailed(attempts)

    def status(self) -> list[dict[str, Any]]:
        """Provider state for dashboards. Never includes key values."""
        names = [p.name for p in self.providers]
        health = self.health.snapshot(names)
        return [
            {
                "name": p.name,
                "model": p.model,
                "has_key": p.is_configured(self.env),
                **health[p.name],
            }
            for p in self.providers
        ]

    def _skip(self, provider: Provider, reason: str, attempts: list[dict[str, Any]]) -> None:
        attempts.append({"provider": provider.name, "reason": reason})
        self._emit({"provider": provider.name, "outcome": "skipped", "reason": reason})

    async def _try(
        self, provider: Provider, body: dict[str, Any], attempts: list[dict[str, Any]]
    ) -> OpenResult | None:
        started = time.perf_counter()
        headers = {"accept-encoding": "identity"}  # raw bytes are forwarded as-is when streaming
        key = provider.api_key(self.env)
        if key:
            headers["authorization"] = f"Bearer {key}"
        request = self.client.build_request(
            "POST",
            f"{provider.base_url}/chat/completions",
            json={**adapt(provider.name, body), "model": provider.model},
            headers=headers,
        )

        status: int | None = None
        retry_after: float | None = None
        detail = ""
        try:
            response = await self.client.send(request, stream=True)
        except httpx.HTTPError as exc:
            kind = FailureKind.SERVER  # timeout or no connection
            detail = type(exc).__name__
        else:
            status = response.status_code
            if response.is_success:
                self.health.mark_success(provider.name)
                self._emit(
                    {
                        "provider": provider.name,
                        "outcome": "ok",
                        "status": status,
                        "latency_ms": round((time.perf_counter() - started) * 1000),
                    }
                )
                return OpenResult(provider.name, response)
            kind = classify_status(status)
            retry_after = parse_retry_after(response.headers)
            detail = await _error_detail(response, key)

        self.health.mark_failure(provider.name, kind, retry_after)
        attempts.append({"provider": provider.name, "reason": kind.value})
        self._emit(
            {
                "provider": provider.name,
                "outcome": "failed",
                "reason": kind.value,
                "status": status,
                "latency_ms": round((time.perf_counter() - started) * 1000),
                "detail": detail,
            }
        )
        return None
