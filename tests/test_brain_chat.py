"""The two paths: a tiny-prompt streaming call to the router, or a Hermes run."""

import json
from datetime import datetime

import httpx
import pytest

from brain.chat import AGENT_MARK, Brain, BrainError

pytestmark = pytest.mark.anyio


class _Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self._chunks = chunks

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk


def sse(*pieces: str) -> list[bytes]:
    events = [{"choices": [{"delta": {"content": p}}]} for p in pieces]
    return [f"data: {json.dumps(e)}\n\n".encode() for e in events] + [b"data: [DONE]\n\n"]


class FakeRouter:
    def __init__(self, *pieces: str, status: int = 200, offline: bool = False) -> None:
        self.pieces, self.status, self.offline = pieces, status, offline
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.offline:
            raise httpx.ConnectError("refused", request=request)
        self.requests.append(json.loads(request.content))
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "all providers failed"}})
        return httpx.Response(200, stream=_Chunks(sse(*self.pieces)))


class FakeAgent:
    def __init__(self, reply: str = "from hermes", fail: bool = False) -> None:
        self.reply, self.fail = reply, fail
        self.asked: list[str] = []

    async def __call__(self, text: str) -> str:
        self.asked.append(text)
        if self.fail:
            raise BrainError("Hermes did not answer")
        return self.reply


def make(router: FakeRouter, agent: FakeAgent | None = None, **kwargs):
    agent = agent or FakeAgent()
    client = httpx.AsyncClient(transport=httpx.MockTransport(router), base_url="http://r/v1/")
    brain = Brain(client, agent, now=lambda: datetime(2026, 12, 10, 14, 5), **kwargs)
    return brain, agent


async def say(brain: Brain, text: str) -> list[str]:
    return [piece async for piece in brain.reply(text)]


async def test_plain_chat_streams_from_the_router_not_hermes():
    router = FakeRouter("Good ", "afternoon.")
    brain, agent = make(router)
    assert "".join(await say(brain, "hello")) == "Good afternoon."
    assert agent.asked == []
    sent = router.requests[0]
    assert sent["stream"] is True
    assert sent["messages"][0]["role"] == "system"
    assert sent["messages"][-1] == {"role": "user", "content": "hello"}


async def test_system_prompt_is_tiny_and_knows_the_time():
    router = FakeRouter("ok")
    brain, _ = make(router)
    await say(brain, "what time is it")
    system = router.requests[0]["messages"][0]["content"]
    assert "14:05" in system and "Thursday" in system and "10 December 2026" in system
    assert len(system) < 1500  # about 300-400 tokens


async def test_pieces_arrive_as_they_stream():
    router = FakeRouter("One ", "two ", "three.")
    brain, _ = make(router)
    assert await say(brain, "count") == ["One ", "two ", "three."]


async def test_memory_request_goes_straight_to_hermes():
    router = FakeRouter("unused")
    brain, agent = make(router)
    assert await say(brain, "remember that I like tea") == ["from hermes"]
    assert agent.asked == ["remember that I like tea"]
    assert router.requests == []


async def test_model_can_hand_over_to_hermes():
    router = FakeRouter(AGENT_MARK[:3], AGENT_MARK[3:])
    brain, agent = make(router)
    assert await say(brain, "who is my sister") == ["from hermes"]
    assert agent.asked == ["who is my sister"]


async def test_reply_that_merely_starts_like_the_mark_is_not_lost():
    router = FakeRouter("[", "1] First point.")
    brain, agent = make(router)
    assert "".join(await say(brain, "list one")) == "[1] First point."
    assert agent.asked == []


async def test_history_is_sent_with_the_next_turn():
    router = FakeRouter("Paris.")
    brain, _ = make(router)
    await say(brain, "capital of France?")
    await say(brain, "and its population?")
    roles = [m["role"] for m in router.requests[1]["messages"]]
    assert roles == ["system", "user", "assistant", "user"]
    assert router.requests[1]["messages"][2]["content"] == "Paris."


async def test_hermes_turns_are_in_history_too():
    router = FakeRouter("ok")
    brain, _ = make(router)
    await say(brain, "remember that I like tea")
    await say(brain, "thanks")
    assert router.requests[0]["messages"][2] == {"role": "assistant", "content": "from hermes"}


async def test_history_is_trimmed_to_keep_the_prompt_small():
    router = FakeRouter("x" * 900)
    brain, _ = make(router, max_history_chars=2000)
    for i in range(8):
        await say(brain, f"question {i}")
    sent = router.requests[-1]["messages"][1:]
    assert sum(len(m["content"]) for m in sent[:-1]) <= 2000
    assert sent[0]["role"] == "user"  # never starts with an orphaned answer
    assert sent[-1]["content"] == "question 7"


@pytest.mark.parametrize("router", [FakeRouter(offline=True), FakeRouter(status=503), FakeRouter()])
async def test_router_problems_raise_a_clear_error_and_leave_no_history(router):
    brain, _ = make(router)
    with pytest.raises(BrainError):
        await say(brain, "hello")
    assert brain.history == []


async def test_hermes_failure_raises_and_leaves_no_history():
    brain, _ = make(FakeRouter("x"), FakeAgent(fail=True))
    with pytest.raises(BrainError):
        await say(brain, "remember this")
    assert brain.history == []
