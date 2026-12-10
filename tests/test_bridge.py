import json
import threading

import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from tools._bridge import Bridge

EXTENSION = "chrome-extension://abcdefghij"


@pytest.fixture
def bridge(tmp_path):
    bridge = Bridge(port=0, token_file=tmp_path / "token.json")
    bridge.start()
    yield bridge
    bridge.stop()


def dial(bridge, token=None, origin=EXTENSION):
    token = token or json.loads(bridge.token_file.read_text("utf-8"))["token"]
    return connect(f"ws://127.0.0.1:{bridge.port}/?token={token}", origin=origin)


def test_a_call_reaches_the_extension_and_returns_its_answer(bridge):
    assert not bridge.connected
    with dial(bridge) as ws:

        def answer():
            ws.send("{}")  # the keep-alive must be ignored
            asked = json.loads(ws.recv(timeout=5))
            ws.send(json.dumps({"id": asked["id"], "result": {"title": asked["method"]}}))

        thread = threading.Thread(target=answer)
        thread.start()
        assert bridge.wait_connected(5)
        assert bridge.call("observe", {}) == {"title": "observe"}
        thread.join()


def test_an_error_from_the_extension_is_raised(bridge):
    with dial(bridge) as ws:

        def answer():
            asked = json.loads(ws.recv(timeout=5))
            ws.send(json.dumps({"id": asked["id"], "error": "that element is gone"}))

        threading.Thread(target=answer, daemon=True).start()
        assert bridge.wait_connected(5)
        with pytest.raises(RuntimeError, match="gone"):
            bridge.call("act", {})


@pytest.mark.parametrize(
    ("token", "origin"),
    [("wrong", EXTENSION), (None, "https://evil.example"), (None, None)],
)
def test_web_pages_and_wrong_tokens_are_turned_away(bridge, token, origin):
    with pytest.raises(InvalidStatus):
        dial(bridge, token, origin)
    assert not bridge.connected


def test_calling_without_a_browser_says_so(bridge):
    with pytest.raises(ConnectionError):
        bridge.call("observe", {})
