"""HTTP server: Hermes talks to this like one OpenAI-compatible provider."""

from fastapi.testclient import TestClient

from router.server import create_app
from tests.fakes import ENV, PROVIDERS, make_router

BODY = {"model": "jarvis", "messages": [{"role": "user", "content": "hello"}]}


def client_for(behaviour: dict, env: dict | None = None):
    router, up, _clock, _events = make_router(behaviour, env)
    return TestClient(create_app(router)), up


def test_chat_returns_answer_and_names_provider():
    client, _ = client_for({})
    r = client.post("/v1/chat/completions", json=BODY)
    assert r.status_code == 200
    assert r.json()["choices"][0]["message"]["content"] == "hi from groq"
    assert r.headers["x-jarvis-provider"] == "groq"


def test_chat_fails_over_transparently():
    client, _ = client_for({"groq": (429, {})})
    r = client.post("/v1/chat/completions", json=BODY)
    assert r.status_code == 200
    assert r.headers["x-jarvis-provider"] == "gemini"


def test_all_down_returns_503_openai_style_error():
    client, _ = client_for({"groq": "offline", "gemini": "offline", "ollama": "offline"})
    r = client.post("/v1/chat/completions", json=BODY)
    assert r.status_code == 503
    err = r.json()["error"]
    assert err["type"] == "all_providers_failed"
    assert [a["provider"] for a in err["attempts"]] == ["groq", "gemini", "ollama"]


def test_invalid_json_is_400():
    client, up = client_for({})
    r = client.post(
        "/v1/chat/completions", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert r.status_code == 400
    assert up.calls == []


def test_streaming_is_event_stream():
    client, _ = client_for({})
    with client.stream("POST", "/v1/chat/completions", json={**BODY, "stream": True}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["x-jarvis-provider"] == "groq"
        assert b"hi from groq" in r.read()


def test_models_lists_jarvis():
    client, _ = client_for({})
    r = client.get("/v1/models")
    assert r.status_code == 200
    assert [m["id"] for m in r.json()["data"]] == ["jarvis"]


def test_status_shows_each_provider_in_order():
    client, _ = client_for({"groq": (429, {})}, env={"GROQ_KEY": "groq-secret"})
    client.post("/v1/chat/completions", json=BODY)
    status = client.get("/status").json()
    assert [p["name"] for p in status["providers"]] == [p.name for p in PROVIDERS]
    groq, gemini, ollama = status["providers"]
    assert groq["has_key"] is True
    assert groq["available"] is False
    assert gemini["has_key"] is False
    assert ollama["has_key"] is True  # keyless counts as ready
    assert "secret" not in str(status)
    assert ENV["GROQ_KEY"] not in str(status)


def test_status_includes_usage_and_warnings_when_tracking(tmp_path):
    from router.usage import UsageTracker

    router, _, _, events = make_router({})
    usage = UsageTracker(tmp_path / "u.json", {"groq": 1})
    router._emit = lambda e: (events.append(e), usage(e))
    client = TestClient(create_app(router, usage))
    client.post("/v1/chat/completions", json=BODY)
    status = client.get("/status").json()
    assert status["providers"][0]["used_today"] == 1
    assert status["providers"][0]["daily_limit"] == 1
    assert status["warnings"][0]["provider"] == "groq"
