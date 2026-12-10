import pytest

from brain.instant import match
from tools import _screen, whatsapp, wikipedia, youtube


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("Open YouTube and play Believer song", "Believer"),
        ("go to youtube and go and play lofi beats", "lofi beats"),
        ("Jarvis, play Kesariya on YouTube.", "Kesariya"),
    ],
)
def test_youtube_commands_are_instant(text, query):
    command = match(text)
    assert (command.tool, command.args) == ("play_youtube", {"query": query})


def test_sites_open_in_the_browser_and_music_keys_still_work():
    assert match("open youtube").tool == "open_url"
    assert match("play music").tool == "media"


def test_reads_the_first_video_from_a_results_page():
    page = (
        'x"videoRenderer":{"videoId":"abcdefghijk","thumbnail":{},'
        '"title":{"runs":[{"text":"A \\"Song\\""}]}'
    )
    assert youtube.first_video(page) == ("abcdefghijk", 'A "Song"')
    assert youtube.first_video("nothing") is None


@pytest.mark.parametrize(
    ("wanted", "shown", "same"),
    [
        ("Mom", "Mom ❤️", True),
        ("Rahul", "Rahul Sharma", True),
        ("Rahul", "Family of Rahul", False),
        ("Ravi", "Ravindra", False),
        ("Mom", "", False),
    ],
)
def test_only_the_named_chat_gets_the_message(wanted, shown, same):
    assert whatsapp.same_contact(wanted, shown) is same


def test_nothing_is_typed_into_the_wrong_chat(monkeypatch):
    typed = []
    monkeypatch.setattr(whatsapp, "_open", lambda: None)
    monkeypatch.setattr(whatsapp, "_click", lambda *a: None)
    monkeypatch.setattr(whatsapp, "_in_front", lambda: None)
    monkeypatch.setattr(whatsapp.time, "sleep", lambda s: None)
    monkeypatch.setattr(whatsapp.desktop, "press", lambda keys: None)
    monkeypatch.setattr(whatsapp.desktop, "type_text", typed.append)
    monkeypatch.setattr(whatsapp._screen, "ask_json", lambda q: {"name": "Boss"})
    with pytest.raises(LookupError, match="Not sent"):
        whatsapp.send_whatsapp("Mom", "hi")
    assert typed == ["Mom"]


def test_screen_positions():
    assert _screen.to_pixels(0, 0, -1920, 0, 3840, 1080) == (-1920, 0)
    assert _screen.to_pixels(1000, 1000, 0, 0, 1920, 1080) == (1919, 1079)
    with pytest.raises(LookupError):
        _screen.to_pixels(1200, 5, 0, 0, 10, 10)


def test_new_tools_are_loaded():
    from tools.registry import load_tools

    names = set(load_tools())
    assert {"look_at_screen", "click_on", "play_youtube", "send_whatsapp", "wikipedia"} <= names
    assert wikipedia.API.startswith("https://en.wikipedia.org/")
