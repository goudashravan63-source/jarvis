"""Chat history is adjusted for each provider, so a tool turn survives switching between them."""

import copy

import pytest

from tests.fakes import make_router

pytestmark = pytest.mark.anyio

PLACEHOLDER = {"google": {"thought_signature": "skip_thought_signature_validator"}}
CALL = {"id": "call_1", "type": "function", "function": {"name": "todo", "arguments": "{}"}}


def tool_turn(**assistant_extra) -> dict:
    return {
        "model": "jarvis",
        "messages": [
            {"role": "user", "content": "add milk"},
            {"role": "assistant", "content": "", "tool_calls": [dict(CALL)], **assistant_extra},
            {"role": "tool", "tool_call_id": "call_1", "content": "added"},
        ],
    }


async def sent_to(provider: str, body: dict) -> list[dict]:
    """The messages `provider` receives when everyone ahead of it fails."""
    order = ["groq", "gemini", "ollama"]
    failing = {name: (500, {}) for name in order[: order.index(provider)]}
    router, upstreams, _, _ = make_router(failing)
    result = await router.open(body)
    await result.response.aclose()
    host, sent, _ = upstreams.calls[-1]
    assert host == provider
    return sent["messages"]


@pytest.mark.parametrize("provider", ["groq", "gemini", "ollama"])
async def test_reasoning_content_is_never_sent_upstream(provider):
    messages = await sent_to(provider, tool_turn(reasoning_content="thinking..."))
    assert "reasoning_content" not in messages[1]


async def test_gemini_gets_a_placeholder_for_another_providers_tool_call():
    messages = await sent_to("gemini", tool_turn())
    assert messages[1]["tool_calls"][0]["extra_content"] == PLACEHOLDER


async def test_gemini_keeps_its_own_signature():
    body = tool_turn()
    own = {"google": {"thought_signature": "real-signature"}}
    body["messages"][1]["tool_calls"][0]["extra_content"] = own
    messages = await sent_to("gemini", body)
    assert messages[1]["tool_calls"][0]["extra_content"] == own


async def test_other_providers_get_no_placeholder():
    messages = await sent_to("groq", tool_turn())
    assert "extra_content" not in messages[1]["tool_calls"][0]


async def test_the_original_request_is_not_modified():
    body = tool_turn(reasoning_content="thinking...")
    before = copy.deepcopy(body)
    await sent_to("gemini", body)
    assert body == before
