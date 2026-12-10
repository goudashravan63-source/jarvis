"""Three ways to reach a task: the owner's browser, Jarvis's own browser, or the screen."""

import asyncio
import contextlib
from pathlib import Path
from typing import Any

from safety.redact import ROOT
from tools import _screen, desktop
from tools._agent import _TERMINAL, Element, Page
from tools._bridge import Bridge

PAGE_JS = ROOT / "extension" / "page.js"
PROFILE = ROOT / "data" / "browser-profile"


def _page(snapshot: dict) -> Page:
    elements = [Element(**e) for e in snapshot.get("elements", [])]
    return Page(
        snapshot.get("url", ""), snapshot.get("title", ""), snapshot.get("text", ""), elements
    )


class ExtensionDriver:
    """The owner's own browser, already logged in."""

    screen = False

    def __init__(self, bridge: Bridge) -> None:
        self._bridge = bridge

    async def start(self) -> None:
        await asyncio.to_thread(self._bridge.call, "reset", {})

    async def observe(self) -> Page:
        return _page(await asyncio.to_thread(self._bridge.call, "observe", {}))

    async def act(self, action: dict) -> None:
        if action["action"] == "wait":
            await asyncio.sleep(1.5)
            return
        method = "goto" if action["action"] == "goto" else "act"
        await asyncio.to_thread(self._bridge.call, method, action)


class BrowserDriver:
    """Edge with Jarvis's own profile: log in there once and it stays."""

    screen = False

    def __init__(self, profile: Path = PROFILE, headless: bool = False) -> None:
        self._profile = profile
        self._headless = headless
        self._playwright: Any = None
        self._context: Any = None

    async def start(self) -> None:
        if self._context is not None:
            try:
                await self._tab().evaluate("1")
                return
            except Exception:  # the owner closed the window
                await self.close()
        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        try:
            self._context = await self._playwright.chromium.launch_persistent_context(
                str(self._profile),
                channel="msedge",
                headless=self._headless,
                no_viewport=True,
            )
        except Exception:
            await self.close()
            raise
        if not self._context.pages:
            await self._context.new_page()

    def _tab(self) -> Any:
        return self._context.pages[-1]  # a link may have opened a new one

    async def _settle(self) -> None:
        await asyncio.sleep(0.6)
        with contextlib.suppress(Exception):
            await self._tab().wait_for_load_state("load", timeout=8000)

    async def observe(self) -> Page:
        tab = self._tab()
        try:
            await tab.evaluate(PAGE_JS.read_text("utf-8"))
            return _page(await tab.evaluate("() => window.__jarvis.snapshot()"))
        except Exception:  # the page was still changing: wait and look once more
            await self._settle()
            tab = self._tab()
            await tab.evaluate(PAGE_JS.read_text("utf-8"))
            return _page(await tab.evaluate("() => window.__jarvis.snapshot()"))

    async def act(self, action: dict) -> None:
        tab, name = self._tab(), action["action"]
        if name == "goto":
            await tab.goto(action["url"], wait_until="domcontentloaded", timeout=20000)
        elif name in ("click", "type"):
            try:  # the same element, still with the label that was checked
                handle = await tab.evaluate_handle(
                    "id => window.__jarvis.find(id)", action.get("id")
                )
            except Exception as exc:
                raise LookupError(str(exc).splitlines()[0]) from exc
            element = handle.as_element()
            if name == "click":
                await element.click(timeout=5000)
            else:
                await element.fill(action.get("text", ""), timeout=5000)
                if action.get("submit"):
                    await element.press("Enter")
        elif name == "scroll":
            await tab.evaluate("window.scrollBy(0, innerHeight * 0.8)")
        elif name == "back":
            await tab.go_back(timeout=10000)
        await self._settle()

    async def close(self) -> None:
        context, self._context = self._context, None
        playwright, self._playwright = self._playwright, None
        for closing in (context and context.close, playwright and playwright.stop):
            if closing:
                with contextlib.suppress(Exception):
                    await closing()


class ScreenDriver:
    """Any app: look at a picture of the screen, then use the mouse and keyboard."""

    screen = True
    _window = 0  # the window that was last looked at

    async def start(self) -> None:
        await asyncio.to_thread(_screen.uncover)

    async def observe(self) -> Page:
        def look() -> Page:
            _screen.uncover()
            self._window = _screen.foreground()
            picture = desktop.encode_png(*desktop.grab_screen())
            return Page("", _screen.foreground_title(), "", [], picture)

        return await asyncio.to_thread(look)

    async def act(self, action: dict) -> None:
        await asyncio.to_thread(self._act, action)

    def _act(self, action: dict) -> None:
        name = action["action"]
        # saying yes brings Jarvis to the front: go back to where the step was meant for
        if name != "wait" and not _screen.bring(self._window):
            raise OSError("The window I looked at is no longer in front, so I did nothing.")
        # looked at again: the window in front may have changed while the model was thinking
        if name in ("type", "press") and _TERMINAL.search(_screen.foreground_title()):
            raise PermissionError("A terminal is in front, so I will not type there.")
        if name == "click":
            _screen.click(float(action["x"]), float(action["y"]))
        elif name == "type":
            desktop.type_text(str(action.get("text", "")))
        elif name == "press":
            desktop.press(desktop.parse_hotkey(action["key"]))
        elif name == "scroll":
            _screen.scroll()
        _screen.time.sleep(1.0)
