"""Jarvis keeps working with no internet, or when every free key has run out."""

import httpx
import pytest

from brain.chat import BrainError
from router.__main__ import DEFAULT_CONFIG, build_router
from router.compat import adapt
from voice import offline
from voice.speech import transcribe

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def local(pcm: bytes) -> str:
    return "open notepad"


def broken(status: int) -> httpx.AsyncClient:
    def handle(request):
        if status == 0:
            raise httpx.ConnectError("offline")
        return httpx.Response(status)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.mark.parametrize("key,status", [("", 200), ("k", 0), ("k", 429), ("k", 401)])
async def test_speech_is_understood_locally_when_groq_cannot(key, status):
    async with broken(status) as client:
        assert await transcribe(client, key, b"\0\0", local) == "open notepad"


async def test_a_failing_local_model_gives_a_plain_message(monkeypatch):
    def load():
        raise OSError("model not downloaded")

    monkeypatch.setattr(offline, "_model", load)
    with pytest.raises(BrainError, match="offline"):
        await offline.transcribe(b"\0\0")


def test_local_model_is_told_not_to_think_aloud():
    body = {"messages": [{"role": "user", "content": "hi"}]}
    assert adapt("ollama", body)["reasoning_effort"] == "none"
    assert "reasoning_effort" not in adapt("gemini", body)


@pytest.mark.parametrize(
    "env,url",
    [
        ({}, "http://localhost:11434/v1"),
        (
            {"OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1/"},
            "http://host.docker.internal:11434/v1",
        ),
    ],
)
def test_ollama_address_can_be_changed_for_docker(tmp_path, env, url):
    router, _ = build_router(DEFAULT_CONFIG, env, tmp_path / "log", tmp_path / "usage.json")
    assert router.providers[-1].name == "ollama"
    assert router.providers[-1].base_url == url


@pytest.mark.parametrize(
    "running,installed,starts", [(True, True, 0), (False, True, 1), (False, False, 0)]
)
def test_ollama_is_started_only_when_installed_and_not_running(running, installed, starts):
    started = []
    offline.start_ollama(
        is_running=lambda: running,
        find=lambda name: "ollama.exe" if installed else None,
        spawn=lambda command, **kwargs: started.append(command),
    )
    assert started == [["ollama.exe", "serve"]] * starts


def test_local_model_gets_only_the_tools_that_work_without_the_internet():
    # its memory is small (4096 tokens), and these cannot work offline anyway
    names = ["open_app", "do_task", "wikipedia"]
    body = {"messages": [], "tools": [{"type": "function", "function": {"name": n}} for n in names]}
    assert [t["function"]["name"] for t in adapt("ollama", body)["tools"]] == ["open_app"]
    assert len(adapt("groq", body)["tools"]) == 3
    assert len(body["tools"]) == 3
