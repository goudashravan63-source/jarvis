"""Reminders, languages, profile, phone control and mail checks."""

import asyncio
from datetime import datetime, timedelta

import httpx
import pytest

from app.session import Session, spoken_answer, wants_sleep
from app.telegram import Telegram
from brain import instant
from brain.assistant import Assistant
from brain.live import LiveError, LiveReply
from safety.paths import ROOT, read_risk
from tools import briefing, gmail, reminders
from tools.registry import Risk, load_tools


@pytest.fixture(autouse=True)
def _own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "reminders.json")


def test_timer_fires_once():
    assert "call Mom" in reminders.set_reminder("call Mom", minutes=5)
    assert reminders.due() == []
    assert reminders.due(datetime.now() + timedelta(minutes=5, seconds=1)) == ["call Mom"]
    assert reminders.list_reminders() == "No reminders set."


def test_daily_alarm_moves_to_tomorrow_and_says_when_late():
    reminders.set_reminder("wake up", at="07:00", daily=True)
    told = reminders.due(datetime.now() + timedelta(days=3))
    assert told[0].startswith("wake up (was due at 07:00)")
    assert "(daily)" in reminders.list_reminders()


@pytest.mark.parametrize("at", ["25:00", "soon", "2001-01-01 10:00", ""])
def test_bad_times_set_nothing(at):
    reminders.set_reminder("x", at=at)
    assert reminders.list_reminders() == "No reminders set."


def test_cancel():
    reminders.set_reminder("drink water", minutes=10)
    assert reminders.cancel_reminder("") == "No reminder matched that."
    assert "drink water" in reminders.cancel_reminder("water")


def test_instant_timer():
    command = instant.match("set a timer for 30 seconds")
    assert command.tool == "set_reminder" and command.args["minutes"] == 0.5
    assert instant.match("wake me up in 2 hours").args["minutes"] == 120


@pytest.mark.parametrize("said", ["बस करो", "ఇక చాలు.", "okay done Jarvis"])
def test_sleep_words_in_three_languages(said):
    assert wants_sleep(said)


@pytest.mark.parametrize("said", ["క్రోమ్ ఓపెన్ చేయి", "मौसम कैसा है"])
def test_ordinary_indic_sentences_do_not_sleep(said):
    assert not wants_sleep(said)
    assert spoken_answer(said) is None


def test_yes_and_no_in_hindi_and_telugu():
    assert spoken_answer("అవును.") is True
    assert spoken_answer("नहीं") is False


def test_profile_goes_into_the_prompt_without_blank_fields(tmp_path):
    (tmp_path / "about_me.md").write_text("# help\nName: Ravi\nCity:\n", encoding="utf-8")
    prompt = Assistant(None, {}, None, tmp_path / "memory.md").system_prompt()
    assert "Name: Ravi" in prompt
    assert "City:" not in prompt and "# help" not in prompt


def test_city_comes_from_the_profile(tmp_path, monkeypatch):
    about = tmp_path / "about_me.md"
    about.write_text("City: Hyderabad\n", encoding="utf-8")
    monkeypatch.setattr(briefing, "ABOUT", about)
    assert briefing._home() == "Hyderabad"
    about.write_text("City:\nI speak: Telugu\n", encoding="utf-8")
    monkeypatch.delenv("JARVIS_CITY", raising=False)
    assert briefing._home() == ""


@pytest.mark.parametrize("to", ["Ravi", "a@x.com, b@y.com"])
def test_mail_needs_one_real_address(to):
    assert gmail.send_email(to, "hi", "hello").startswith("Not sent")


class Brain:
    def __init__(self):
        self.asked = []

    async def run(self, text, emit, confirm):
        self.asked.append(text)
        assert await confirm("send", "detail") is False
        return "Done."


def telegram(owner, updates):
    sent = []

    def handle(request):
        if request.url.path.endswith("getUpdates"):
            return httpx.Response(200, json={"ok": True, "result": updates})
        sent.append(request.read().decode())
        return httpx.Response(200, json={"ok": True, "result": {}})

    brain = Brain()

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            await Telegram(client, "token", owner, brain).poll()

    asyncio.run(go())
    return brain, sent


def message(chat_id, text="open chrome", kind="private"):
    return {"update_id": 1, "message": {"chat": {"id": chat_id, "type": kind}, "text": text}}


def test_telegram_obeys_only_the_owner():
    brain, sent = telegram("42", [message(7), message(42, kind="group")])
    assert brain.asked == [] and sent == []
    brain, sent = telegram("42", [message(42)])
    assert brain.asked == ["open chrome"] and "Done." in sent[0]


def test_telegram_without_an_owner_only_tells_the_chat_id():
    brain, sent = telegram("", [message(7)])
    assert brain.asked == [] and "TELEGRAM_CHAT_ID=7" in sent[0]


class Live:
    """A stand-in for LiveBrain."""

    def __init__(self, fail=False, sleep=False):
        self.ready, self.fail, self.sleep = True, fail, sleep
        self.texts = []

    async def warm(self):
        pass

    async def close(self):
        pass

    async def turn(self, emit, confirm, play, pcm=None, text=None, tools=True):
        if self.fail:
            raise LiveError("down")
        self.texts.append(text)
        await play(b"ab")
        return LiveReply("goodbye" if self.sleep else "hi", "hello", self.sleep)


def session_with(live):
    events = []

    async def send(event):
        events.append(event)

    class Voice:
        problem = ""

        async def speak(self, text):
            return None

    class Recorder:
        hearing = False

        def start(self):
            pass

    async def transcribe(pcm):
        return "open chrome"

    class Assistant_:
        async def run(self, text, emit, confirm):
            await emit({"type": "delta", "text": "Opening it."})

    session = Session(send, Assistant_(), Voice(), transcribe, Recorder(), None, live)
    return session, events


def kinds(events):
    return [e["type"] for e in events]


def test_speech_goes_to_the_live_voice_and_goodbye_sleeps():
    async def go():
        session, events = session_with(Live(sleep=True))
        await session.message({"type": "listen"})
        await session._understand(b"\0\0", False)
        await session._turn
        await session.message({"type": "speech_done"})
        return events

    events = asyncio.run(go())
    assert "speak_pcm" in kinds(events) and "speak_end" in kinds(events)
    assert {"type": "awake", "on": False} in events
    assert events[-1] == {"type": "state", "state": "idle"}


def test_backup_pipeline_takes_over_when_live_fails():
    async def go():
        session, events = session_with(Live(fail=True))
        session._hearing = asyncio.create_task(session._understand(b"\0\0", False))
        await session._hearing
        while session._turn is None:  # noqa: ASYNC110
            await asyncio.sleep(0)
        await session._turn
        return events

    events = asyncio.run(go())
    assert {"type": "transcript", "text": "open chrome"} in events
    assert any(e["type"] == "speak" and e["text"] == "Opening it." for e in events)


@pytest.mark.parametrize("live", [Live(), None])
def test_a_reminder_is_shown_and_said(live):
    async def go():
        session, events = session_with(live)
        await session.announce("call Mom")
        await session._turn
        return events

    events = asyncio.run(go())
    assert events[0] == {"type": "reminder", "text": "call Mom"}
    assert ("speak_pcm" if live else "speak") in kinds(events)


@pytest.mark.parametrize(
    "name", ["google_token.json", "google_client.json", "client_secret_1.json"]
)
def test_google_files_are_secret(name):
    path = ROOT / "data" / name
    assert read_risk(str(path)) is Risk.BLOCKED


def test_changing_tools_ask_after_reading_others_text():
    tools = load_tools()
    for name in ("keyboard", "click_on", "open_url", "write_file", "remember", "set_reminder"):
        assert tools[name].outward, name


def test_two_reminders_are_said_one_after_the_other():
    async def go():
        session, events = session_with(Live())
        first = asyncio.create_task(session.announce("one"))
        second = asyncio.create_task(session.announce("two"))
        await asyncio.sleep(0.05)
        await session.message({"type": "speech_done"})
        await asyncio.wait_for(asyncio.gather(first, second), 5)
        return events

    assert kinds(asyncio.run(go())).count("speak_pcm") == 2
