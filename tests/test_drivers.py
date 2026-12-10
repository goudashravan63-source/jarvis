import pytest

from tools import _drivers
from tools._agent import run_task
from tools._drivers import BrowserDriver

pytestmark = pytest.mark.anyio

SHOP = """<!doctype html><title>Shop</title>
<input type="search" placeholder="Search items" id="q">
<input type="password" placeholder="Password">
<div contenteditable="true" role="textbox" aria-label="Write a message"></div>
<button onclick="document.getElementById('out').textContent='Found: ' + q.value">Show</button>
<button aria-label="next page">Send</button>
<button style="display:none">Hidden</button>
<p id="out">nothing yet</p>"""


@pytest.fixture
async def browser(tmp_path):
    driver = BrowserDriver(tmp_path / "profile", headless=True)
    try:
        await driver.start()
    except Exception as exc:
        pytest.skip(f"Edge is not available here: {type(exc).__name__}")
    page = tmp_path / "shop.html"
    page.write_text(SHOP, "utf-8")
    await driver.act({"action": "goto", "url": page.as_uri()})
    yield driver
    await driver.close()


def by_label(page, text):
    return next(e for e in page.elements if text in e.label)


async def test_the_page_is_read_with_its_controls(browser):
    page = await browser.observe()
    assert page.title == "Shop"
    assert "nothing yet" in page.text
    assert by_label(page, "Search items").search
    assert by_label(page, "Password").secret
    assert not by_label(page, "Write a message").search
    assert by_label(page, "next page").label == "next page (Send)"
    assert not any("Hidden" in e.label for e in page.elements)


async def test_a_whole_task_runs_and_is_proved(browser):
    page = await browser.observe()
    steps = [
        {"action": "type", "id": by_label(page, "Search items").id, "text": "shoes"},
        {"action": "click", "id": by_label(page, "Show").id},
        {"action": "done", "answer": "Searched for shoes.", "evidence": "Found: shoes"},
    ]

    async def confirm(summary, detail):
        pytest.fail(f"nothing here needs a yes: {summary}")

    result = await run_task(
        "find shoes", browser, lambda p, i: steps.pop(0), confirm, lambda *a: None
    )
    assert result == "Task completed: Searched for shoes."


async def test_typing_into_a_message_box_works(browser):
    page = await browser.observe()
    box = by_label(page, "Write a message")
    await browser.act({"action": "type", "id": box.id, "text": "hello there"})
    assert "hello there" in (await browser.observe()).text


async def test_a_click_never_lands_on_a_different_element(browser, tmp_path):
    hostile = tmp_path / "hostile.html"
    hostile.write_text(
        """<!doctype html><div id="host"></div><button onclick="document.title='next'">Next</button>
<script>const r = host.attachShadow({mode: 'open'});
r.innerHTML = '<button>Delete account</button>';
r.firstChild.onclick = () => document.title = 'DELETED';</script>""",
        "utf-8",
    )
    await browser.act({"action": "goto", "url": hostile.as_uri()})
    await browser.observe()  # the shadow button is seen first
    await browser._tab().evaluate("host.style.display = 'none'")
    page = await browser.observe()
    await browser._tab().evaluate("host.style.display = ''")
    await browser.act({"action": "click", "id": by_label(page, "Next").id})
    assert (await browser.observe()).title == "next"


async def test_a_renamed_button_is_not_clicked(browser):
    page = await browser.observe()
    show = by_label(page, "Show")
    await browser._tab().evaluate(
        "[...document.querySelectorAll('button')].find(b => b.innerText === 'Show')"
        ".innerText = 'Delete'"
    )
    with pytest.raises(LookupError, match="changed"):
        await browser.act({"action": "click", "id": show.id})


async def test_screen_steps_go_to_the_window_that_was_looked_at(monkeypatch):
    done, front = [], [7]
    monkeypatch.setattr(_drivers._screen, "uncover", lambda: None)
    monkeypatch.setattr(_drivers._screen, "foreground", lambda: front[0])
    monkeypatch.setattr(_drivers._screen, "foreground_title", lambda: "Notepad")
    monkeypatch.setattr(_drivers._screen, "bring", lambda handle: front[0] == handle)
    monkeypatch.setattr(_drivers.desktop, "grab_screen", lambda: (1, 1, bytes(4)))
    monkeypatch.setattr(_drivers.desktop, "type_text", done.append)
    monkeypatch.setattr(_drivers._screen.time, "sleep", lambda seconds: None)
    driver = _drivers.ScreenDriver()
    await driver.observe()
    front[0] = 99  # something else came to the front and will not give way
    with pytest.raises(OSError):
        await driver.act({"action": "type", "text": "hi"})
    assert done == []
    front[0] = 7
    await driver.act({"action": "type", "text": "hi"})
    assert done == ["hi"]
