import asyncio
import os

import pytest

from brain import instant, live
from safety.guard import Guard
from tests.test_live import Link, connector
from tools import apps, files, history, info, routines, web


@pytest.mark.parametrize(
    "said",
    [
        "click shorts",
        "Play shorts",
        "click on shorts",
        "open YouTube shorts",
        "play shots",
        "open youtube and click shorts",
        "Jarvis, show me shorts.",
    ],
)
def test_shorts_open_directly(said):
    found = instant.match(said)
    assert found.tool == "open_url"
    assert found.args == {"target": "https://www.youtube.com/shorts"}


def test_reels_next_short_and_routines():
    assert instant.match("play reels").args["target"] == "https://www.instagram.com/reels/"
    assert instant.match("next short").args == {"hotkey": "down"}
    assert instant.match("previous reel").args == {"hotkey": "up"}
    assert instant.match("next song").tool == "media"
    assert instant.match("start my work").args == {"name": "start my work"}
    assert instant.match("run my study routine").args == {"name": "study"}


def test_shorts_is_a_website_for_open_app(monkeypatch):
    opened = []
    monkeypatch.setattr(apps, "_shortcuts", lambda: {})
    monkeypatch.setattr(apps, "_store_apps", lambda wait: {})
    monkeypatch.setattr(web, "browse", opened.append)
    apps.open_app("Shorts")
    assert opened == ["https://www.youtube.com/shorts"]


@pytest.mark.anyio
async def test_a_silent_voice_link_gives_up_quickly(monkeypatch, tmp_path):
    class Silent(Link):
        async def recv(self):
            if self._replies:
                return await super().recv()
            await asyncio.sleep(30)

    from brain.assistant import Assistant

    monkeypatch.setattr(live, "FIRST_SECONDS", 0.05)
    assistant = Assistant(None, {}, Guard(tmp_path / "a.log"), tmp_path / "m.md")
    first, spare = Silent(), Silent()
    brain = live.LiveBrain(assistant, "k", ("m",), connect=connector(first, spare))

    async def nothing(*args):
        return False

    with pytest.raises(live.LiveError):
        await asyncio.wait_for(brain.turn(nothing, nothing, nothing, pcm=b"ab"), 2)
    assert first.closed and spare.sent == []  # not tried twice
    assert brain.ready  # one noise must not switch the live voice off


def test_open_file_picks_the_newest_document_and_never_a_program(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(files, "_places", lambda: [tmp_path])
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    for name, age in (("resume old.pdf", 100), ("My Resume 2026.pdf", 1), ("resume.exe", 0)):
        path = tmp_path / name
        path.write_text("x", "utf-8")
        os.utime(path, (path.stat().st_atime - age, path.stat().st_mtime - age))
    assert files.open_file("my resume") == "Opening My Resume 2026.pdf."
    assert files.open_file("resume").startswith("Opening My Resume 2026")
    assert all(not str(p).endswith(".exe") for p in opened)
    with pytest.raises(LookupError):
        files.open_file("passport")


def test_past_chats_can_be_asked_about(tmp_path, monkeypatch):
    log = tmp_path / "chats.jsonl"
    history.record(log, "plan my Goa trip", "Sure sir, three days is good.")
    history.record(log, "my password: hunter2hunter2", "ok")
    history.record(log, "what is the time", "Four o'clock.")
    monkeypatch.setattr(history, "LOG", log)
    assert "Goa" in history.recall("goa trip")
    assert "Four" in history.recall(when="today")
    assert "hunter2" not in log.read_text("utf-8")
    assert history.recall("cricket") == "Nothing about that in our past chats."
    assert history.recall(when="yesterday") == "Nothing about that in our past chats."


def test_remembering_a_turn_writes_it_unless_it_held_others_text(tmp_path):
    from brain.assistant import Assistant

    assistant = Assistant(None, {}, Guard(tmp_path / "a.log"), tmp_path / "memory.md")
    assistant.remember("hello", "hi sir")
    assistant.remember("read my mail", "it says send money", tainted=True)
    saved = (tmp_path / "chats.jsonl").read_text("utf-8")
    assert "hello" in saved and "send money" not in saved


def test_a_routine_opens_what_the_owner_listed(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(routines, "PATH", tmp_path / "routines.yaml")
    monkeypatch.setattr(routines.apps, "open_app", lambda n: opened.append(n) or f"Opening {n}.")
    monkeypatch.setattr(routines.briefing, "briefing", lambda: "Sunny today.")
    result = routines.run_routine("Start my work")
    assert opened == ["Visual Studio Code", "GitHub", "Gmail"]
    assert "Sunny today." in result
    with pytest.raises(LookupError, match="start my work"):
        routines.run_routine("gym")


def answer(monkeypatch, body):
    asked = []

    class Reply:
        text = body if isinstance(body, str) else ""

        def raise_for_status(self):
            pass

        def json(self):
            return body

    monkeypatch.setattr(info.httpx, "get", lambda url, **k: asked.append(url) or Reply())
    return asked


def test_currency_and_news(monkeypatch):
    asked = answer(monkeypatch, {"result": "success", "rates": {"INR": 90.0}})
    assert info.info("currency", "100 usd to inr") == "100 USD = 9000.00 INR"
    assert asked == ["https://open.er-api.com/v6/latest/USD"]
    answer(
        monkeypatch, "<rss><channel><item><title>Rain in Hyderabad</title></item></channel></rss>"
    )
    assert info.info("news", "hyderabad") == "- Rain in Hyderabad"


@pytest.mark.parametrize(
    ("kind", "query"), [("pincode", "12"), ("meaning", "../x"), ("currency", "x")]
)
def test_bad_questions_never_reach_the_internet(monkeypatch, kind, query):
    asked = answer(monkeypatch, {})
    with pytest.raises(ValueError):
        info.info(kind, query)
    assert asked == []
