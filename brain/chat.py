"""One conversation: plain chat streams from the router, memory and task turns go to Hermes."""

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime

import httpx

from brain.route import needs_agent

AGENT_MARK = "[[AGENT]]"
MAX_REPLY_TOKENS = 700  # room for a reasoning model to think and still answer

PERSONA = (
    "You are Jarvis, the user's personal assistant on their Windows laptop. "
    "Answer in one to three short, natural sentences that sound good read aloud; "
    "give more detail only when asked. "
    "You cannot yet open apps, send messages, browse the web or control the computer: "
    "say so plainly instead of pretending. "
    "If answering needs the user's saved memories, personal details, past conversations or "
    f"to-do list, reply with exactly {AGENT_MARK} and nothing else."
)


class BrainError(Exception):
    """A turn failed; the message is fit to show the user."""


class Brain:
    def __init__(
        self,
        client: httpx.AsyncClient,
        agent: Callable[[str], Awaitable[str]],
        now: Callable[[], datetime] = datetime.now,
        max_history_chars: int = 4000,
    ) -> None:
        self._client = client
        self._agent = agent
        self._now = now
        self._max_history_chars = max_history_chars
        self.history: list[dict[str, str]] = []

    async def reply(self, text: str) -> AsyncIterator[str]:
        """Yield the answer in pieces. A failed turn raises BrainError and is not remembered."""
        answer: list[str] = []
        handover = needs_agent(text)
        if not handover:
            held = ""
            holding = True  # until we know the reply is not the hand-over mark
            async for piece in self._stream(text):
                if holding:
                    held += piece
                    start = held.lstrip()
                    if start.startswith(AGENT_MARK):
                        handover = True
                        break
                    if AGENT_MARK.startswith(start):
                        continue
                    holding, piece = False, held
                answer.append(piece)
                yield piece
            if holding and not handover and held.strip():
                answer.append(held)
                yield held
        if handover:
            reply = await self._agent(text)
            answer.append(reply)
            yield reply
        if not answer:
            raise BrainError("The model sent an empty reply.")
        self._remember(text, "".join(answer))

    async def _stream(self, text: str) -> AsyncIterator[str]:
        now = self._now()
        system = f"{PERSONA} Current local time: {now:%H:%M}, {now:%A} {now.day} {now:%B %Y}."
        body = {
            "model": "jarvis",
            "stream": True,
            "max_tokens": MAX_REPLY_TOKENS,
            "messages": [
                {"role": "system", "content": system},
                *self.history,
                {"role": "user", "content": text},
            ],
        }
        try:
            async with self._client.stream("POST", "chat/completions", json=body) as response:
                if response.status_code != 200:
                    raise BrainError(
                        f"No model could answer (router status {response.status_code})."
                    )
                async for line in response.aiter_lines():
                    piece = _content(line)
                    if piece:
                        yield piece
        except httpx.ConnectError as exc:
            raise BrainError(
                "The router is not running. Start it with scripts\\jarvis.ps1."
            ) from exc
        except httpx.HTTPError as exc:
            raise BrainError(f"The connection broke ({type(exc).__name__}).") from exc

    def _remember(self, question: str, answer: str) -> None:
        self.history += [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]
        while sum(len(m["content"]) for m in self.history) > self._max_history_chars:
            del self.history[:2]


def _content(line: str) -> str:
    """Text carried by one server-sent-event line ('' for keep-alives, reasoning, [DONE])."""
    if not line.startswith("data:"):
        return ""
    data = line[5:].strip()
    if data == "[DONE]":
        return ""
    try:
        event = json.loads(data)
        if "error" in event:
            raise BrainError("The provider reported an error mid-reply.")
        choices = event.get("choices") or [{}]
        return choices[0].get("delta", {}).get("content") or ""
    except ValueError, AttributeError, TypeError:
        return ""
