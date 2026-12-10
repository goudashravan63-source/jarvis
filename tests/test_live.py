import asyncio
import base64
import json

import pytest

from brain.assistant import Assistant
from brain.live import LiveBrain, LiveError
from safety.guard import Guard
from tools.registry import Risk, Tool, schema


class Link:
    """A fake socket that plays back a script of server messages."""

    def __init__(self, *replies):
        self.sent = []
        self.closed = False
        self._replies = [{"setupComplete": {}}, *replies]

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
        if not self._replies:
            raise ConnectionError("closed")
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply)

    async def close(self):
        self.closed = True


def connector(*links):
    queue = list(links)

    async def connect(url, **kwargs):
        if not queue:
            raise OSError("offline")
        return queue.pop(0)

    return connect


def content(**kwargs):
    return {"serverContent": kwargs}


AUDIO = content(modelTurn={"parts": [{"inlineData": {"data": base64.b64encode(b"ab").decode()}}]})
DONE = content(turnComplete=True)


def call(name, args=None):
    return {"toolCall": {"functionCalls": [{"id": "c1", "name": name, "args": args or {}}]}}


def tool(name, ran, risk=Risk.SAFE, **extra):
    def run(text: str = "") -> str:
        ran.append((name, text))
        return "ok"

    return Tool(
        name=name,
        description=name,
        parameters=schema({"text": {"type": "string"}}),
        run=run,
        risk=lambda a: risk,
        summary=lambda a: name,
        **extra,
    )


@pytest.fixture
def make(tmp_path):
    def build(*links, tools=None, **kwargs):
        guard = Guard(log_path=tmp_path / "actions.log", ask_first=False)
        assistant = Assistant(None, tools or {}, guard, tmp_path / "memory.md")
        return LiveBrain(assistant, "key", connect=connector(*links), **kwargs), assistant

    return build


def run_turn(brain, confirm_answer=False, **kwargs):
    events, audio, asked = [], [], []

    async def emit(event):
        events.append(event)

    async def play(chunk):
        audio.append(chunk)

    async def confirm(summary, detail):
        asked.append(summary)
        return confirm_answer

    async def go():
        return await brain.turn(emit, confirm, play, **kwargs)

    return asyncio.run(go()), events, audio, asked


def test_speech_in_transcript_before_reply(make):
    link = Link(
        content(inputTranscription={"text": "నమస్తే"}),
        content(outputTranscription={"text": "హాయ్!"}),
        AUDIO,
        DONE,
    )
    brain, assistant = make(link)
    reply, events, audio, _ = run_turn(brain, pcm=b"\0" * 64000)
    assert (reply.heard, reply.said, reply.sleep) == ("నమస్తే", "హాయ్!", False)
    assert [e["type"] for e in events] == ["transcript", "delta"]
    assert audio == [b"ab"]
    sent = [next(iter(m["realtimeInput"])) for m in link.sent[1:]]
    assert sent == ["activityStart", "audio", "audio", "activityEnd"]
    assert "నమస్తే" in assistant.recent()


def test_tool_call_runs_and_answers(make):
    ran = []
    link = Link(call("open_app", {"text": "chrome"}), DONE, AUDIO, DONE)
    brain, _ = make(link, tools={"open_app": tool("open_app", ran)})
    _, events, audio, _ = run_turn(brain, text="open chrome")
    assert ran == [("open_app", "chrome")]
    assert audio == [b"ab"]  # the empty turnComplete after the call did not end the turn
    assert "error" not in [e["type"] for e in events]
    response = link.sent[-1]["toolResponse"]["functionResponses"][0]
    assert response["response"]["result"] == "done: ok"
    assert [e["status"] for e in events if e["type"] == "tool"] == ["running", "done"]


def test_sending_after_reading_others_text_still_asks(make):
    ran = []
    tools = {
        "read": tool("read", ran, untrusted=True, read_only=lambda a: True),
        "send": tool("send", ran, risk=Risk.RISKY, outward=True),
    }
    link = Link(call("read"), call("send"), DONE, AUDIO, DONE)
    brain, _ = make(link, tools=tools)
    _, _, _, asked = run_turn(brain, text="read my mail")
    assert asked == ["send"]
    assert [name for name, _ in ran] == ["read"]


def test_a_direct_send_does_not_ask(make):
    ran = []
    link = Link(call("send"), DONE, AUDIO, DONE)
    brain, _ = make(link, tools={"send": tool("send", ran, risk=Risk.RISKY, outward=True)})
    _, _, _, asked = run_turn(brain, text="send it")
    assert asked == [] and ran == [("send", "")]


def test_go_to_sleep(make):
    brain, _ = make(Link(call("go_to_sleep"), AUDIO, DONE))
    reply, *_ = run_turn(brain, text="bye")
    assert reply.sleep


def test_no_tools_while_announcing(make):
    ran = []
    link = Link(call("open_app"), DONE, AUDIO, DONE)
    brain, _ = make(link, tools={"open_app": tool("open_app", ran)})
    run_turn(brain, text="reminder", tools=False)
    assert ran == []


def test_an_idle_link_is_replaced(make):
    dead, fresh = Link(), Link(AUDIO, DONE)
    brain, _ = make(dead, fresh)
    _, _, audio, _ = run_turn(brain, text="hi")
    assert dead.closed and audio == [b"ab"]


def test_failure_before_anything_happens_benches_live(make):
    brain, _ = make(Link(), Link())
    with pytest.raises(LiveError):
        run_turn(brain, text="hi")
    assert not brain.ready


def test_offline_raises_live_error(make):
    brain, _ = make()
    with pytest.raises(LiveError):
        run_turn(brain, text="hi")


def test_a_break_after_acting_is_not_repeated(make):
    ran = []
    link = Link(call("open_app"), ConnectionError())
    brain, _ = make(link, Link(AUDIO, DONE), tools={"open_app": tool("open_app", ran)})
    _, events, _, _ = run_turn(brain, text="open")
    assert len(ran) == 1
    assert events[-1]["type"] == "error"


def test_empty_properties_are_left_out_of_the_setup(make):
    bare = Tool("ping", "ping", schema({}), lambda: "", lambda a: Risk.SAFE, lambda a: "ping")
    link = Link(AUDIO, DONE)
    brain, _ = make(link, tools={"ping": bare})
    run_turn(brain, text="hi")
    declared = link.sent[0]["setup"]["tools"][0]["functionDeclarations"]
    assert "parameters" not in declared[0]
    assert declared[-1]["name"] == "go_to_sleep"


def test_untrusted_text_leaves_the_link_after_the_follow_up(make):
    ran = []
    tools = {"read": tool("read", ran, untrusted=True, read_only=lambda a: True)}
    link = Link(call("read"), DONE, AUDIO, DONE, AUDIO, DONE)
    brain, assistant = make(link, tools=tools)

    async def nothing(*args):
        return False

    async def go():
        await brain.turn(nothing, nothing, nothing, text="read it")
        assert not link.closed
        await brain.turn(nothing, nothing, nothing, text="thanks")

    asyncio.run(go())
    assert link.closed
    assert "read it" not in assistant.recent()


def test_a_reminder_does_not_touch_the_conversation(make):
    main, side = Link(AUDIO, DONE), Link(content(outputTranscription={"text": "Drink"}), DONE)
    brain, assistant = make(main, side)
    run_turn(brain, text="hi")
    run_turn(brain, text="reminder: drink water", tools=False)
    assert side.closed and not main.closed
    assert "drink" not in assistant.recent()


def words(text):
    return content(outputTranscription={"text": text})


def test_speech_before_a_command_does_not_hide_the_answer(make):
    # gemini-4-live: the turn that made the call ends first, the answer is a turn of its own
    link = Link(words("Sure sir. "), call("joke"), words("One moment."), DONE, words("Ha!"), DONE)
    brain, _ = make(link, tools={"joke": tool("joke", [])})
    reply, *_ = run_turn(brain, text="tell me a joke")
    assert reply.said == "Sure sir. One moment.Ha!"
    assert not link._replies  # nothing waiting to be read out as the next answer


def test_the_backup_model_answers_in_the_same_turn(make):
    link = Link(words("Sure sir. "), call("joke"), words("Ha!"), DONE)
    brain, _ = make(
        link, tools={"joke": tool("joke", [])}, models=("gemini-3.1-flash-live-preview",)
    )
    reply, events, *_ = run_turn(brain, text="tell me a joke")
    assert reply.said == "Sure sir. Ha!"
    assert "error" not in [e["type"] for e in events]


def test_a_goodbye_still_on_its_way_is_waited_for(make):
    link = Link(call("go_to_sleep"), DONE, words("Bye sir."), DONE)
    brain, _ = make(link)
    reply, *_ = run_turn(brain, text="exit")
    assert (reply.sleep, reply.said) == (True, "Bye sir.")


def test_after_goodbye_the_next_question_gets_a_fresh_link(make):
    old = Link(call("go_to_sleep"), words("Bye."), DONE, words("I am already stopping."), DONE)
    fresh = Link(words("I am fine."), DONE)
    brain, _ = make(old, fresh)

    first, *_ = run_turn(brain, text="exit")
    second, *_ = run_turn(brain, text="how are you")

    assert old.closed
    assert (first.said, second.said, second.sleep) == ("Bye.", "I am fine.", False)
