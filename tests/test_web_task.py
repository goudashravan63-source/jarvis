import pytest

from safety.guard import Guard
from tools import web_task
from tools._agent import Element, Page
from tools.registry import Risk, Tool, load_tools, schema

pytestmark = pytest.mark.anyio


async def test_a_tool_that_asks_gets_the_owners_confirm_even_with_confirmations_off(tmp_path):
    asked = []

    async def run(what: str, confirm) -> str:
        return "yes" if await confirm(f"Send {what}‮?", what) else "no"

    async def confirm(summary, detail):
        asked.append(summary)
        return True

    tool = Tool(
        "t",
        "",
        schema({"what": {"type": "string"}}, "what"),
        run,
        lambda a: Risk.RISKY,
        lambda a: "t",
        asks=True,
    )
    guard = Guard(tmp_path / "actions.log", ask_first=False)
    outcome = await guard.execute(tool, {"what": "hi"}, confirm, False)
    assert outcome.output == "yes"
    assert asked == ["Send hi\\u202e?"]
    fake = await guard.execute(tool, {"what": "hi", "confirm": "x"}, confirm, False)
    assert fake.status == "failed"  # the model cannot supply its own approval


def test_do_task_is_registered_and_guarded():
    tool = load_tools()["do_task"]
    assert tool.outward and tool.untrusted and tool.asks
    assert tool.risk({"task": "find jobs"}) is Risk.RISKY
    assert tool.risk({"task": "  "}) is Risk.BLOCKED


class Fake:
    screen = False

    def __init__(self):
        self.acted = []

    async def start(self):
        pass

    async def observe(self):
        return Page("https://www.linkedin.com/", "Feed", "Jobs", [Element(1, "link", "Jobs")])

    async def act(self, action):
        self.acted.append(action)


@pytest.fixture
def drivers(monkeypatch, tmp_path):
    made = {"my_browser": Fake(), "jarvis_browser": Fake(), "screen": Fake()}
    monkeypatch.setattr(web_task, "_driver", lambda where: made[where])
    monkeypatch.setattr(web_task, "LOG", tmp_path / "actions.log")
    done = {"action": "done", "answer": "ok", "evidence": "Jobs"}
    monkeypatch.setattr(web_task._screen, "think", lambda prompt, image=None: done)
    return made


async def no(summary, detail):
    return False


@pytest.mark.parametrize(
    ("connected", "where", "used"),
    [
        (True, "auto", "my_browser"),
        (False, "auto", "jarvis_browser"),
        (True, "screen", "screen"),
        (True, "jarvis_browser", "jarvis_browser"),
    ],
)
async def test_the_right_browser_is_chosen(monkeypatch, drivers, connected, where, used):
    monkeypatch.setattr(web_task, "_connected", lambda: connected)
    start = "linkedin.com/jobs"
    result = await web_task.do_task("find jobs on linkedin", where=where, url=start, confirm=no)
    assert result.startswith("Task completed")
    opened = [a["url"] for a in drivers[used].acted if a["action"] == "goto"]
    assert opened == ([] if used == "screen" else ["https://linkedin.com/jobs"])


async def test_my_browser_without_the_extension_says_how_to_set_it_up(monkeypatch, drivers):
    monkeypatch.setattr(web_task, "_connected", lambda: False)
    with pytest.raises(ConnectionError, match=r"docs/setup\.md"):
        await web_task.do_task("x", where="my_browser", confirm=no)


async def test_a_banking_start_address_is_refused(drivers):
    result = await web_task.do_task("pay", url="https://netbanking.hdfc.com", confirm=no)
    assert "banking" in result
    assert drivers["jarvis_browser"].acted == []
