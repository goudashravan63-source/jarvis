"""Fake provider servers and a router wired to them, shared by tests."""

import json

import httpx

from router.config import Provider
from router.core import Router
from router.health import FailureKind, ProviderHealth

PROVIDERS = [
    Provider(name="groq", base_url="https://groq.test/v1", model="g-model", key_env="GROQ_KEY"),
    Provider(name="gemini", base_url="https://gemini.test/v1", model="m-model", key_env="GEM_KEY"),
    Provider(name="ollama", base_url="http://ollama.test/v1", model="qwen3:4b", key_env=None),
]
ENV = {"GROQ_KEY": "groq-secret", "GEM_KEY": "gem-secret"}


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class _Chunks(httpx.AsyncByteStream):
    """A body delivered like a real network response: unread until someone reads it."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    async def __aiter__(self):
        yield self._data


def ok(provider: str) -> httpx.Response:
    body = json.dumps({"choices": [{"message": {"content": f"hi from {provider}"}}]}).encode()
    return httpx.Response(200, headers={"content-type": "application/json"}, stream=_Chunks(body))


class Upstreams:
    """Fake provider servers. `behaviour[host]` decides what each one does."""

    def __init__(self, behaviour: dict) -> None:
        self.behaviour = behaviour
        self.calls: list[tuple[str, dict, httpx.Headers]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host.split(".")[0]
        self.calls.append((host, json.loads(request.content), request.headers))
        action = self.behaviour.get(host, "ok")
        if action == "ok":
            return ok(host)
        if action == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if action == "offline":
            raise httpx.ConnectError("no route", request=request)
        status, headers = action
        return httpx.Response(status, headers=headers, json={"error": {"message": "nope"}})

    def hosts(self) -> list[str]:
        return [c[0] for c in self.calls]


def make_router(behaviour: dict, env: dict | None = None):
    upstreams = Upstreams(behaviour)
    clock = FakeClock()
    health = ProviderHealth(
        cooldowns={
            FailureKind.RATE_LIMIT: 60.0,
            FailureKind.SERVER: 30.0,
            FailureKind.AUTH: 3600.0,
        },
        clock=clock,
    )
    events: list[dict] = []
    client = httpx.AsyncClient(transport=httpx.MockTransport(upstreams))
    router = Router(
        providers=PROVIDERS,
        health=health,
        client=client,
        env=ENV if env is None else env,
        on_event=events.append,
    )
    return router, upstreams, clock, events
