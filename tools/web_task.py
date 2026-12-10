"""The do_task tool: finish a job on a website or in an app, and report what happened."""

import asyncio
import json
from datetime import datetime

from safety.redact import ROOT, contains_secret, redact
from tools import _agent, _screen
from tools._bridge import BRIDGE
from tools._drivers import BrowserDriver, ExtensionDriver, ScreenDriver
from tools.registry import Risk, Tool, schema

LOG = ROOT / "logs" / "actions.log"
_SETUP = "Your browser is not connected. Add the Jarvis extension once: see docs/setup.md."
_busy = asyncio.Lock()
_own = BrowserDriver()  # kept open between tasks, so the owner can see the result


def _connected() -> bool:
    return BRIDGE.connected


def _driver(where: str) -> ExtensionDriver | BrowserDriver | ScreenDriver:
    if where == "my_browser":
        return ExtensionDriver(BRIDGE)
    return _own if where == "jarvis_browser" else ScreenDriver()


def _log(step: int, action: dict) -> None:
    entry = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "tool": "do_task",
        "step": step,
        "action": redact(json.dumps(action))[:300],
    }
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry) + "\n")


async def do_task(task: str, where: str = "auto", url: str = "", *, confirm: _agent.Confirm) -> str:
    if where == "auto":
        where = "my_browser" if _connected() else "jarvis_browser"
    elif where == "my_browser" and not _connected():
        raise ConnectionError(_SETUP)
    async with _busy:  # one pair of hands
        driver = _driver(where)
        await driver.start()
        if url and where != "screen":
            blank = _agent.Page("", "", "")
            try:  # the same checks as any other address the task visits
                first = await _agent._check(
                    {"action": "goto", "url": url}, f"{task} {url}", blank, False, confirm
                )
            except _agent.Stop as stop:
                return str(stop)
            _log(0, first)
            await driver.act(first)
        result = await _agent.run_task(task, driver, _screen.think, confirm, _log)
    if where == "jarvis_browser" and not _connected():
        result += " (Done in Jarvis's own browser; sites there need one login.)"
    return result


def _risk(args: dict) -> Risk:
    task = args.get("task", "")
    if not task.strip() or contains_secret(task) or contains_secret(args.get("url", "")):
        return Risk.BLOCKED
    return Risk.RISKY


TOOLS = [
    Tool(
        name="do_task",
        outward=True,
        untrusted=True,
        asks=True,
        description=(
            "Do a multi-step job on a website or app (more than just opening it) and report "
            "the result. where: screen means desktop apps."
        ),
        parameters=schema(
            {
                "task": {"type": "string"},
                "where": {
                    "type": "string",
                    "enum": ["auto", "my_browser", "jarvis_browser", "screen"],
                },
                "url": {"type": "string"},
            },
            "task",
        ),
        run=do_task,
        risk=_risk,
        summary=lambda a: f"Do this task: {a.get('task', '')}",
    )
]
