"""Full screen is checked, not assumed, and ads are skipped with the player's own button."""

import pytest

from brain import instant
from tools import _screen, desktop, youtube


class Player:
    """A fake browser window: F toggles full screen once the video has loaded."""

    def __init__(self, monkeypatch, title="Marfa - YouTube", ignores=0, full=False):
        self.title, self.ignores, self.full, self.pressed = title, ignores, full, 0
        self.menu = False  # the browser's menu has the keyboard, so F never reaches the video
        monkeypatch.setattr(youtube.time, "sleep", lambda s: None)
        monkeypatch.setattr(_screen, "foreground", lambda: 7)
        monkeypatch.setattr(_screen, "foreground_title", lambda: self.title)
        monkeypatch.setattr(desktop, "is_full_screen", lambda handle: self.full)
        monkeypatch.setattr(desktop, "press", self.press)
        monkeypatch.setattr(desktop, "focus_window", lambda title: "ok")

    def press(self, codes):
        if codes == desktop.parse_hotkey("esc"):
            self.menu = False
            return
        self.pressed += 1
        if self.pressed > self.ignores and not self.menu:
            self.full = not self.full


def test_full_screen_tries_again_until_the_player_listens(monkeypatch):
    player = Player(monkeypatch, ignores=2)
    assert youtube.player("full_screen") == "The video is full screen."
    assert (player.full, player.pressed) == (True, 3)


def test_keys_stuck_in_the_browser_menu_are_freed(monkeypatch):
    player = Player(monkeypatch)
    player.menu = True
    youtube.player("full_screen")
    assert player.full


def test_a_window_already_in_front_is_not_given_an_alt_tap(monkeypatch):
    pressed = []
    monkeypatch.setattr(
        desktop, "list_windows", lambda: [desktop.Window(7, "x - YouTube", "msedge.exe", 1)]
    )
    monkeypatch.setattr(desktop, "_user", lambda name, *types: lambda *args: 7)
    monkeypatch.setattr(desktop, "press", pressed.append)
    desktop.focus_window("- youtube")
    assert pressed == []  # Alt alone moves the keyboard to the menu


def test_a_full_video_is_not_toggled_back(monkeypatch):
    player = Player(monkeypatch, full=True)
    youtube.player("full_screen")
    assert player.pressed == 0


def test_no_key_is_pressed_in_another_program(monkeypatch):
    player = Player(monkeypatch, title="notes.txt - Notepad")
    with pytest.raises(LookupError):
        youtube.player("full_screen")
    assert player.pressed == 0


def test_a_video_that_will_not_enlarge_is_reported(monkeypatch):
    Player(monkeypatch, ignores=99)
    with pytest.raises(LookupError):
        youtube.player("full_screen")


def test_leaving_full_screen(monkeypatch):
    player = Player(monkeypatch, full=True)
    assert youtube.player("exit_full_screen") == "I left full screen."
    assert not player.full


def test_skip_ad_says_what_happened(monkeypatch):
    Player(monkeypatch)
    monkeypatch.setattr(youtube, "_skip_button", lambda handle, seconds: True)
    assert youtube.player("skip_ad") == "I skipped the ad."
    monkeypatch.setattr(youtube, "_skip_button", lambda handle, seconds: False)
    with pytest.raises(LookupError, match="no Skip button"):
        youtube.player("skip_ad")


def test_playing_does_not_claim_a_full_screen_it_did_not_get(monkeypatch):
    page = '"videoRenderer":{"videoId":"abcdefghijk","title":{"runs":[{"text":"Marfa"}]}}'
    monkeypatch.setattr(youtube.httpx, "get", lambda *a, **k: type("R", (), {"text": page})())
    monkeypatch.setattr(youtube.web, "browse", lambda url: None)
    monkeypatch.setattr(youtube, "_watch_for_ads", lambda: None)
    monkeypatch.setattr(_screen, "uncover", lambda: None)
    monkeypatch.setattr(youtube, "_open_full", lambda title: False)
    assert "could not" in youtube.play_youtube("marfa")


@pytest.mark.parametrize(
    ("said", "action"),
    [
        ("Skip ad.", "skip_ad"),
        ("skip the ads please", "skip_ad"),
        ("Jarvis, skip this ad", "skip_ad"),
        ("Keep it full screen.", "full_screen"),
        ("make the video full screen", "full_screen"),
        ("full screen", "full_screen"),
        ("exit full screen", "exit_full_screen"),
    ],
)
def test_player_commands_are_instant(said, action):
    command = instant.match(said)
    assert (command.tool, command.args) == ("media", {"action": action})
