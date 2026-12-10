"""Adjust chat history for the provider about to receive it.

"OpenAI-compatible" providers add their own fields to a reply, and the agent sends them back in
the next request. After a tool call that request can reach any provider in the chain.
"""

from typing import Any

# these need online services; leaving them out also fits the local model's small memory
_NEEDS_INTERNET = {
    "briefing",
    "click_on",
    "do_task",
    "info",
    "look_at_screen",
    "play_youtube",
    "send_whatsapp",
    "wikipedia",
}

# Gemini refuses a tool call without its own signature. Google documents this value for calls
# that another model made.
_GEMINI_PLACEHOLDER = {"google": {"thought_signature": "skip_thought_signature_validator"}}


def adapt(provider: str, body: dict[str, Any]) -> dict[str, Any]:
    """A copy of `body` that `provider` will accept. `body` itself is left untouched."""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return body
    adapted = {**body, "messages": [_adapt_message(provider, m) for m in messages]}
    if provider == "groq":  # the gpt-oss models think less and answer sooner
        adapted.setdefault("reasoning_effort", "low")
    if provider == "ollama":  # thinking aloud costs many seconds on a small GPU
        adapted["reasoning_effort"] = "none"
        if tools := adapted.get("tools"):
            adapted["tools"] = [
                t for t in tools if t.get("function", {}).get("name") not in _NEEDS_INTERNET
            ]
    return adapted


def _adapt_message(provider: str, message: Any) -> Any:
    if not isinstance(message, dict) or message.get("role") != "assistant":
        return message
    # Groq rejects this field outright; no provider in the chain needs it.
    adapted = {k: v for k, v in message.items() if k != "reasoning_content"}
    if provider == "gemini" and adapted.get("tool_calls"):
        adapted["tool_calls"] = [
            call if "extra_content" in call else {**call, "extra_content": _GEMINI_PLACEHOLDER}
            for call in adapted["tool_calls"]
        ]
    elif adapted.get("tool_calls"):  # Gemini's field, which others reject
        adapted["tool_calls"] = [
            {k: v for k, v in call.items() if k != "extra_content"}
            for call in adapted["tool_calls"]
        ]
    return adapted
