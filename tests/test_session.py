import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.server import create_app
from app.session import Session, spoken_answer, wants_sleep
from brain.assistant import Assistant
from brain.chat import BrainError
from safety.guard import Outcome
from tools.registry import Risk, Tool


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeGuard:
    async def execute(self, tool, args, confirm, tainted):
        self.tainted = tainted
        if tool.risk(args) == Risk.RISKY and not await confirm(tool.summary(args), "x"):
            return Outcome("refused", "owner said no")
        return Outcome("done", tool.run(**args))


def make_tool(ran, risk=Risk.RISKY):
    return Tool(
        name="wipe",
        description="d",
        parameters={"type": "object", "properties": {}},
        run=lambda: ran.append(True) or "ok",
        risk=lambda args: risk,
        summary=lambda args: "Wipe it",
    )


def sse(*deltas):
    lines = [f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n" for d in deltas]
    return httpx.Response(200, content="".join(lines) + "data: [DONE]\n\n")


def llm(*replies):
    queue = list(replies)
    return httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: queue.pop(0)), base_url="http://x/v1/"
    )


CALL = {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "wipe", "arguments": "{}"}}]}


class SilentVoice:
    problem = ""

    async def speak(self, text):
        return None


def session(assistant, events):
    async def send(event):
        events.append(event)

    async def transcribe(pcm):
        raise BrainError("no mic in tests")

    return Session(send, assistant, SilentVoice(), transcribe, None, None)


async def until(events, kind):
    for _ in range(200):
        if found := [e for e in events if e["type"] == kind]:
            return found[0]
        await asyncio.sleep(0.01)
    raise AssertionError(f"no {kind} event in {events}")


def test_only_a_plain_yes_or_no_counts():
    assert spoken_answer("Yes, sir.") is True
    assert spoken_answer("Go ahead") is True
    assert spoken_answer("No thanks") is False
    assert spoken_answer("yes delete everything else too") is None
    assert spoken_answer("what?") is None


@pytest.mark.anyio
@pytest.mark.parametrize(("ok", "status", "runs"), [(True, "done", 1), (False, "refused", 0)])
async def test_risky_tool_waits_for_the_owner(tmp_path, ok, status, runs):
    ran, events = [], []
    client = llm(sse(CALL), sse({"content": "All "}, {"content": "finished."}))
    assistant = Assistant(client, {"wipe": make_tool(ran)}, FakeGuard(), tmp_path / "m.md")
    s = session(assistant, events)
    await s.message({"type": "text", "text": "wipe it"})
    ask = await until(events, "confirm")
    assert not ran
    await s.message({"type": "confirm", "id": "wrong", "ok": True})
    assert not ran
    await s.message({"type": "confirm", "id": ask["id"], "ok": ok})
    await until(events, "done")
    assert len(ran) == runs
    assert [e["status"] for e in events if e["type"] == "tool"] == ["running", status]
    assert "".join(e["text"] for e in events if e["type"] == "delta") == "All finished."
    assert [e["text"] for e in events if e["type"] == "speak"][-1] == "All finished."


@pytest.mark.anyio
async def test_stop_while_waiting_refuses(tmp_path):
    ran, events = [], []
    assistant = Assistant(llm(sse(CALL)), {"wipe": make_tool(ran)}, FakeGuard(), tmp_path / "m")
    s = session(assistant, events)
    await s.message({"type": "text", "text": "wipe it"})
    await until(events, "confirm")
    await s.message({"type": "stop"})
    assert not ran
    assert events[-1] == {"type": "state", "state": "idle"}


@pytest.mark.anyio
async def test_gemini_style_tool_call_without_index_runs(tmp_path):
    ran, events = [], []
    call = {"tool_calls": [{"id": "g", "function": {"name": "wipe", "arguments": "{}"}}]}
    assistant = Assistant(
        llm(sse(call), sse({"content": "Done."})),
        {"wipe": make_tool(ran, Risk.SAFE)},
        FakeGuard(),
        tmp_path / "m",
    )
    s = session(assistant, events)
    await s.message({"type": "text", "text": "go"})
    await until(events, "done")
    assert ran


@pytest.mark.anyio
async def test_a_failed_model_reports_an_error(tmp_path):
    events = []
    assistant = Assistant(llm(httpx.Response(503)), {}, FakeGuard(), tmp_path / "m")
    s = session(assistant, events)
    await s.message({"type": "text", "text": "hi"})
    assert "providers failed" in (await until(events, "error"))["message"]
    await asyncio.sleep(0.05)
    assert events[-1]["state"] == "idle"


@pytest.mark.parametrize(
    ("token", "origin"),
    [("wrong", "http://127.0.0.1:8766"), ("t", "http://evil.example"), ("t", None)],
)
def test_socket_rejects_strangers(tmp_path, token, origin):
    app = create_app(lambda send: None, {"type": "hello"}, "t", 8766, tmp_path)
    headers = {"origin": origin} if origin else {}
    with (
        pytest.raises(WebSocketDisconnect),
        TestClient(app).websocket_connect(f"/ws?token={token}", headers=headers),
    ):
        pass


@pytest.mark.anyio
async def test_a_declined_action_is_not_asked_twice(tmp_path):
    ran, events = [], []
    client = llm(sse(CALL), sse(CALL), sse({"content": "Fine."}))
    assistant = Assistant(client, {"wipe": make_tool(ran)}, FakeGuard(), tmp_path / "m")
    s = session(assistant, events)
    await s.message({"type": "text", "text": "wipe it"})
    ask = await until(events, "confirm")
    await s.message({"type": "confirm", "id": ask["id"], "ok": False})
    await until(events, "done")
    assert len([e for e in events if e["type"] == "confirm"]) == 1
    assert not ran


@pytest.mark.anyio
async def test_stays_awake_until_told_to_stop(tmp_path):
    events = []
    client = llm(sse({"content": "Hello."}), sse({"content": "Again."}))
    s = session(Assistant(client, {}, FakeGuard(), tmp_path / "m"), events)
    s._recorder = type("R", (), {"start": lambda self: None})()
    await s.message({"type": "listen"})
    for text in ("hi", "and again"):
        events.clear()
        await s.message({"type": "text", "text": text})
        await until(events, "done")
        await s.message({"type": "speech_done"})
        await asyncio.sleep(0.05)
        assert s._state == "listening"
    events.clear()
    await s.message({"type": "text", "text": "Okay, done Jarvis."})
    assert {"type": "awake", "on": False} in events
    assert s._state == "idle"


@pytest.mark.parametrize("text", ["exit", "Okay done Jarvis", "close", "Jarvis, go to sleep."])
def test_sleep_phrases(text):
    assert wants_sleep(text)


@pytest.mark.parametrize("text", ["close chrome", "are you done", "exit the game", "done with it?"])
def test_commands_do_not_put_it_to_sleep(text):
    assert not wants_sleep(text)
