import pytest

from tools._agent import Element, Page, run_task

pytestmark = pytest.mark.anyio


def page(*elements, url="https://www.linkedin.com/feed", text="Welcome. Jobs list", title="Feed"):
    return Page(url, title, text, list(elements))


class Fake:
    screen = False

    def __init__(self, *pages):
        self.pages, self.acted = list(pages), []

    async def observe(self):
        return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]

    async def act(self, action):
        self.acted.append(action)


def planner(*steps):
    steps, seen = list(steps), []

    def think(prompt, image):
        seen.append(prompt)
        return steps.pop(0)

    think.seen = seen
    return think


def answers(value):
    asked = []

    async def confirm(summary, detail):
        asked.append(summary)
        return value

    confirm.asked = asked
    return confirm


DONE = {"action": "done", "answer": "Found 3 jobs.", "evidence": "Jobs list"}


async def run(driver, think, goal="find jobs on linkedin", yes=False):
    confirm = answers(yes)
    result = await run_task(goal, driver, think, confirm, lambda *a: None)
    return result, confirm.asked


async def test_steps_then_completed():
    driver = Fake(page(Element(1, "link", "Jobs")))
    result, asked = await run(driver, planner({"action": "click", "id": 1}, DONE))
    assert result == "Task completed: Found 3 jobs."
    assert driver.acted == [{"action": "click", "id": 1}]
    assert asked == []


async def test_done_without_proof_on_the_page_is_not_reported_as_completed():
    lie = {**DONE, "evidence": "Message sent"}
    result, _ = await run(Fake(page()), planner(lie, lie))
    assert result.startswith("Not confirmed")


@pytest.mark.parametrize("label", ["Send", "Post", "Pay now", "Delete", "Easy Apply", "Connect"])
async def test_a_consequential_click_needs_a_yes_even_if_the_model_does_not_say(label):
    driver = Fake(page(Element(1, "button", label)))
    result, asked = await run(driver, planner({"action": "click", "id": 1}))
    assert driver.acted == []
    assert label in asked[0]
    assert result.startswith("Stopped")


async def test_after_a_yes_the_click_happens():
    driver = Fake(page(Element(1, "button", "Send")))
    await run(driver, planner({"action": "click", "id": 1}, DONE), yes=True)
    assert driver.acted == [{"action": "click", "id": 1}]


async def test_submitting_a_search_box_is_free_but_a_message_box_asks():
    search = Element(1, "input", "Search", search=True)
    message = Element(2, "textbox", "Write a message")
    driver = Fake(page(search, message))
    typed = {"action": "type", "text": "hi", "submit": True}
    _, asked = await run(driver, planner({**typed, "id": 1}, {**typed, "id": 2}))
    assert [a["id"] for a in driver.acted] == [1]
    assert len(asked) == 1


async def test_never_types_into_a_password_field():
    driver = Fake(page(Element(1, "input", "Password", type="password", secret=True)))
    think = planner({"action": "type", "id": 1, "text": "x"}, DONE)
    await run(driver, think, yes=True)
    assert driver.acted == []
    assert "never type into password" in think.seen[1]


async def test_banking_and_payment_sites_are_left_alone():
    driver = Fake(page(Element(1, "link", "Next"), url="https://netbanking.hdfcbank.com/x"))
    result, _ = await run(driver, planner({"action": "click", "id": 1}), yes=True)
    assert driver.acted == []
    assert "banking" in result


@pytest.mark.parametrize(
    ("url", "asks"),
    [
        ("https://www.linkedin.com/jobs", False),
        ("https://www.google.com/search?q=jobs", False),
        ("https://evil.example/?d=secrets", True),
    ],
)
async def test_leaving_for_an_unnamed_site_needs_a_yes(url, asks):
    driver = Fake(page())
    _, asked = await run(driver, planner({"action": "goto", "url": url}, DONE))
    assert bool(asked) is asks
    assert bool(driver.acted) is not asks


async def test_only_web_addresses_can_be_visited():
    driver = Fake(page())
    await run(driver, planner({"action": "goto", "url": "file:///C:/x"}, DONE), yes=True)
    assert driver.acted == []


async def test_gives_up_after_too_many_steps():
    think = planner(*[{"action": "scroll"}] * 30)
    result, _ = await run(Fake(page()), think)
    assert result.startswith("Not completed")
    assert len(think.seen) == 15


async def test_a_failed_step_is_told_to_the_model_which_tries_again():
    class Flaky(Fake):
        async def act(self, action):
            raise LookupError("that element is gone")

    think = planner({"action": "scroll"}, DONE)
    result, _ = await run(Flaky(page()), think)
    assert "that element is gone" in think.seen[1]
    assert result.startswith("Task completed")


async def test_screen_mode_asks_before_enter_and_refuses_odd_keys():
    class Screen(Fake):
        screen = True

        async def observe(self):
            return Page("", "Notepad", "", [], image=b"png")

    driver = Screen()
    think = planner({"action": "press", "key": "win+r"}, {"action": "press", "key": "enter"})
    _, asked = await run(driver, think)
    assert driver.acted == []
    assert len(asked) == 1


async def test_screen_mode_will_not_type_into_a_terminal():
    class Screen(Fake):
        screen = True

        async def observe(self):
            return Page("", "Windows PowerShell", "", [], image=b"png")

    driver = Screen()
    result, _ = await run(driver, planner({"action": "type", "text": "dir"}), yes=True)
    assert driver.acted == []
    assert "terminal" in result


async def test_the_model_is_told_when_a_step_changed_nothing():
    think = planner({"action": "scroll"}, DONE)
    await run(Fake(page()), think)
    assert "(nothing changed)" in think.seen[1]


@pytest.mark.parametrize(
    "url",
    [
        "https://script.google.com/macros/s/x/exec?d=secrets",
        "https://docs.google.com/forms/d/e/x/formResponse?d=secrets",
    ],
)
async def test_other_google_hosts_are_not_free_to_visit(url):
    driver = Fake(page(url="https://www.google.com/search?q=a"))
    _, asked = await run(driver, planner({"action": "goto", "url": url}, DONE))
    assert asked and driver.acted == []


@pytest.mark.parametrize("url", ["https://pay.google.com/x", "https://checkout.stripe.com/c/1"])
async def test_checkout_pages_are_left_alone(url):
    result, _ = await run(Fake(page(url=url)), planner(DONE))
    assert "payment" in result


@pytest.mark.parametrize(
    "label", ["Repost", "Retweet", "Move to Trash", "Sign up", "Register", "Unfollow"]
)
async def test_more_consequential_buttons_ask(label):
    driver = Fake(page(Element(1, "button", label)))
    _, asked = await run(driver, planner({"action": "click", "id": 1}))
    assert asked and driver.acted == []


class ScreenFake(Fake):
    screen = True

    def __init__(self, title="Notepad"):
        super().__init__()
        self.title = title

    async def observe(self):
        return Page("", self.title, "", [], image=b"png")


async def test_a_bank_on_screen_is_never_sent_to_the_model():
    think = planner()
    result, _ = await run(ScreenFake("HDFC NetBanking - Microsoft Edge"), think)
    assert "payment" in result
    assert think.seen == []


@pytest.mark.parametrize("text", ["a\rb", "a\tb", "a\x1bb"])
async def test_screen_typing_refuses_control_characters(text):
    driver = ScreenFake()
    await run(driver, planner({"action": "type", "text": text}, {"action": "give_up"}), yes=True)
    assert driver.acted == []


async def test_screen_typing_only_spaces_needs_a_yes_and_tab_is_not_available():
    driver = ScreenFake()
    think = planner({"action": "press", "key": "tab"}, {"action": "type", "text": " "})
    _, asked = await run(driver, think)
    assert driver.acted == []
    assert len(asked) == 1


async def test_a_broken_model_reply_is_retried_then_reported_with_what_was_done():
    replies = [{"action": "scroll"}, ValueError("bad json"), ValueError("bad json")]

    def think(prompt, image):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    result, _ = await run(Fake(page()), think)
    assert result.startswith("Not completed") and "scroll" in result
