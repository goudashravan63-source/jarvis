import pytest

from brain.instant import match


@pytest.mark.parametrize(
    ("text", "tool", "args"),
    [
        ("Open Chrome.", "open_app", {"name": "Chrome"}),
        ("Jarvis, please open visual studio code", "open_app", {"name": "visual studio code"}),
        ("close notepad for me", "close_app", {"name": "notepad"}),
        ("Volume up", "media", {"action": "volume_up", "times": 5}),
        ("lock my laptop", "power", {"action": "lock"}),
        ("pause the music", "media", {"action": "play_pause"}),
    ],
)
def test_everyday_commands(text, tool, args):
    command = match(text)
    assert (command.tool, command.args) == (tool, args)


@pytest.mark.parametrize(
    "text",
    [
        "open the file on my desktop",
        "open chrome and delete my downloads",
        "how do I open a bank account",
        "don't lock my laptop",
        "close all",
        "start explaining quantum physics to me",
        "what is the volume of a sphere",
    ],
)
def test_everything_else_goes_to_the_model(text):
    assert match(text) is None
