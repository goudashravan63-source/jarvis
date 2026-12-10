"""Router core: tries providers in order, fails over, cools down, and comes back to #1."""

import json

import httpx
import pytest

from router.core import AllProvidersFailed, Router
from tests.fakes import make_router, ok

pytestmark = pytest.mark.anyio

BODY = {"model": "jarvis", "messages": [{"role": "user", "content": "hello"}]}


async def answer(router: Router) -> tuple[str, dict]:
    result = await router.open(BODY)
    data = json.loads(await result.response.aread())
    await result.response.aclose()
    return result.provider, data


async def test_first_provider_answers_with_its_own_model_and_key():
    router, up, _, _ = make_router({})
    provider, data = await answer(router)
    assert provider == "groq"
    assert data["choices"][0]["message"]["content"] == "hi from groq"
    _, sent, headers = up.calls[0]
    assert sent["model"] == "g-model"
    assert sent["messages"] == BODY["messages"]
    assert headers["authorization"] == "Bearer groq-secret"


async def test_rate_limited_provider_falls_through_to_next():
    router, up, _, _ = make_router({"groq": (429, {"retry-after": "20"})})
    provider, _ = await answer(router)
    assert provider == "gemini"
    assert up.hosts() == ["groq", "gemini"]


async def test_cooled_down_provider_is_skipped_then_returns_after_reset():
    router, up, clock, _ = make_router({"groq": (429, {"retry-after": "20"})})
    await answer(router)
    up.behaviour["groq"] = "ok"
    up.calls.clear()

    await answer(router)
    assert up.hosts() == ["gemini"]  # groq still cooling down: not even tried

    clock.now += 21
    up.calls.clear()
    provider, _ = await answer(router)
    assert provider == "groq"  # limit reset: back to #1
    assert up.hosts() == ["groq"]


async def test_missing_key_skips_provider_without_calling_it():
    router, up, _, events = make_router({}, env={"GEM_KEY": "gem-secret"})
    provider, _ = await answer(router)
    assert provider == "gemini"
    assert up.hosts() == ["gemini"]
    assert events[0] == {"provider": "groq", "outcome": "skipped", "reason": "no_key"}


@pytest.mark.parametrize(
    "failure",
    ["timeout", "offline", (500, {}), (503, {}), (401, {}), (403, {}), (400, {}), (404, {})],
)
async def test_any_upstream_failure_falls_through(failure):
    router, _, _, _ = make_router({"groq": failure})
    provider, _ = await answer(router)
    assert provider == "gemini"


async def test_bad_request_does_not_bench_provider():
    router, up, _, _ = make_router({"groq": (400, {})})
    await answer(router)
    up.behaviour["groq"] = "ok"
    provider, _ = await answer(router)
    assert provider == "groq"


async def test_all_cloud_down_falls_back_to_local_ollama_without_a_key():
    router, up, _, _ = make_router({"groq": "offline", "gemini": "offline"})
    provider, _ = await answer(router)
    assert provider == "ollama"
    _, sent, headers = up.calls[-1]
    assert sent["model"] == "qwen3:4b"
    assert "secret" not in headers.get("authorization", "")


async def test_everything_down_raises_with_every_reason():
    router, _, _, _ = make_router({"groq": (429, {}), "gemini": (500, {}), "ollama": "offline"})
    with pytest.raises(AllProvidersFailed) as exc:
        await router.open(BODY)
    reasons = {a["provider"]: a["reason"] for a in exc.value.attempts}
    assert reasons == {"groq": "rate_limit", "gemini": "server", "ollama": "server"}


async def test_success_is_logged_with_provider_and_latency():
    router, _, _, events = make_router({"groq": (429, {})})
    await answer(router)
    assert events[0]["provider"] == "groq"
    assert events[0]["outcome"] == "failed"
    assert events[0]["reason"] == "rate_limit"
    assert events[0]["status"] == 429
    last = events[-1]
    assert last["provider"] == "gemini"
    assert last["outcome"] == "ok"
    assert isinstance(last["latency_ms"], int)


async def test_events_never_contain_api_keys():
    router, _, _, events = make_router({"groq": (401, {})})
    await answer(router)
    assert "secret" not in json.dumps(events)


async def test_streaming_request_is_passed_through():
    router, up, _, _ = make_router({})
    result = await router.open({**BODY, "stream": True})
    chunks = [c async for c in result.response.aiter_raw()]
    await result.response.aclose()
    assert b"hi from groq" in b"".join(chunks)
    assert up.calls[0][1]["stream"] is True


async def test_failure_log_says_why_the_provider_refused():
    router, _, _, events = make_router({"groq": (400, {})})
    await answer(router)
    assert "nope" in events[0]["detail"]


async def test_failure_detail_is_short_and_never_contains_the_key():
    router, _, _, events = make_router({})
    long_error = "bad key groq-secret " + "x" * 2000

    def refuse(request):
        if request.url.host.startswith("groq"):
            return httpx.Response(401, text=long_error)
        return ok("gemini")

    router.client = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    await answer(router)
    assert "groq-secret" not in events[0]["detail"]
    assert len(events[0]["detail"]) <= 300
