"""Live voice: one Gemini Live connection hears the owner, calls tools and speaks back.

Audio goes in and audio comes out, so there is no separate speech-to-text or voice step.
The tools still run through the same guard as everywhere else.
"""

import asyncio
import base64
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import websockets

from brain.assistant import Assistant, Emit
from safety.guard import Confirm

URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
MODELS = ("gemini-4-live", "gemini-3.1-flash-live-preview")
VOICE = "Charon"
IN_CHUNK = 32000  # one second of 16 kHz speech
WAIT_SECONDS = 30
FIRST_SECONDS = 8  # no answer at all by now: it will not come (often only room noise)
BENCH_SECONDS = 120  # after a failure, use the backup pipeline for a while
SLEEP_TOOL = {
    "name": "go_to_sleep",
    "description": "End the conversation. Only when the user says goodbye or to stop listening, "
    "in any language. Say a short goodbye first.",
}
log = logging.getLogger("jarvis.live")

Play = Callable[[bytes], Awaitable[None]]  # 24 kHz mono 16-bit speech


class LiveError(Exception):
    """Live voice could not answer; nothing was said or done, so the backup may take over."""


@dataclass
class LiveReply:
    heard: str
    said: str
    sleep: bool = False
    untrusted: bool = False


def _declare(assistant: Assistant) -> list[dict[str, Any]]:
    declared = []
    for tool in assistant.tools.values():
        item: dict[str, Any] = {"name": tool.name, "description": tool.description}
        if tool.parameters.get("properties"):
            item["parameters"] = {k: v for k, v in tool.parameters.items() if v != []}
        declared.append(item)
    return [*declared, SLEEP_TOOL]


class LiveBrain:
    def __init__(
        self,
        assistant: Assistant,
        key: str,
        models: tuple[str, ...] = MODELS,
        voice: str = VOICE,
        connect: Callable[..., Any] = websockets.connect,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._assistant = assistant
        self._key = key
        self._models = models
        self._voice = voice
        self._connect = connect
        self._clock = clock
        self._link: Any = None
        self._lock = asyncio.Lock()
        self._benched_until = 0.0
        self._holds_untrusted = False  # the open link has read other people's text
        self._answers_apart = False  # the model's answer to a tool call is a turn of its own

    @property
    def ready(self) -> bool:
        return bool(self._key) and self._clock() >= self._benched_until

    async def warm(self) -> None:
        """Connect while the owner is still speaking."""
        if self.ready:
            with contextlib.suppress(LiveError):
                await self._open()

    async def close(self) -> None:
        link, self._link = self._link, None
        self._holds_untrusted = False
        if link is not None:
            with contextlib.suppress(Exception):
                await link.close()

    async def _open(self) -> Any:
        async with self._lock:
            if self._link is None:
                self._link = await self._dial()
            return self._link

    async def _dial(self) -> Any:
        problem: Exception | None = None
        for model in self._models:
            link = None
            try:
                link = await asyncio.wait_for(
                    self._connect(f"{URL}?key={self._key}", max_size=None), 8
                )
                await link.send(json.dumps(self._setup(model)))
                first = json.loads(await asyncio.wait_for(link.recv(), 8))
                if "setupComplete" not in first:
                    raise ValueError("setup refused")
                # gemini-3.x carries on in the same turn; gemini-4 ends it and starts another
                self._answers_apart = not model.startswith("gemini-3")
                return link
            except Exception as exc:  # any failure: try the next model
                problem = exc
                # the type only: the address in the message holds the key
                log.warning("%s unavailable (%s)", model, type(exc).__name__)
                if link is not None:
                    with contextlib.suppress(Exception):
                        await link.close()
        self._benched_until = self._clock() + BENCH_SECONDS
        raise LiveError("no live model answered") from problem

    def _setup(self, model: str) -> dict[str, Any]:
        system = self._assistant.system_prompt()
        if recent := self._assistant.recent():
            system += f"\nThe conversation so far:\n{recent}"
        # last, so it is freshest: long answers otherwise drift into an American accent
        system += (
            "\nVoice: say every sentence, from first to last, in an Indian English accent with "
            "Indian wording. Never slip into an American or British accent."
        )
        return {
            "setup": {
                "model": f"models/{model}",
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self._voice}}
                    },
                },
                "systemInstruction": {"parts": [{"text": system}]},
                "tools": [{"functionDeclarations": _declare(self._assistant)}],
                "inputAudioTranscription": {},
                "outputAudioTranscription": {},
                # we mark the start and end of speech ourselves
                "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
            }
        }

    async def turn(
        self,
        emit: Emit,
        confirm: Confirm,
        play: Play,
        pcm: bytes | None = None,
        text: str | None = None,
        tools: bool = True,
    ) -> LiveReply:
        """One exchange, from `pcm` or `text`. Raises LiveError if nothing was said or done."""
        if not tools:
            return await self._aside(emit, confirm, play, text or "")
        older = self._holds_untrusted
        for attempt in (1, 2):  # a link left idle may have been closed by Google
            link = await self._open()
            progress: list[bool] = []  # non-empty once something was said or done
            try:
                await self._send_input(link, pcm, text)
                reply = await self._collect(link, emit, confirm, play, tools, text, progress)
                if reply.sleep or (older and not reply.untrusted):
                    # goodbye, or the follow-up to other people's text is over: start clean
                    await self.close()
                else:
                    self._holds_untrusted = reply.untrusted
                return reply
            except asyncio.CancelledError:
                await self.close()  # drop the half-finished reply
                raise
            except Exception as exc:
                await self.close()
                log.warning("live turn failed (%s)", type(exc).__name__)
                if progress:
                    await emit({"type": "error", "message": "The voice link broke mid-reply."})
                    return LiveReply("", "")
                if isinstance(exc, TimeoutError):  # waiting again would only double the delay
                    raise LiveError("the live voice stayed silent") from exc
                if attempt == 2:
                    self._benched_until = self._clock() + BENCH_SECONDS
                    raise LiveError("the live link keeps failing") from exc
        raise AssertionError("unreachable")

    async def _aside(self, emit: Emit, confirm: Confirm, play: Play, text: str) -> LiveReply:
        """Say something outside the conversation: own link, no tools, nothing remembered."""
        link = await self._dial()
        try:
            await self._send_input(link, None, text)
            return await self._collect(link, emit, confirm, play, False, text, [])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise LiveError("could not speak") from exc
        finally:
            with contextlib.suppress(Exception):
                await link.close()

    @staticmethod
    async def _send_input(link: Any, pcm: bytes | None, text: str | None) -> None:
        async def send(value: dict[str, Any]) -> None:
            await link.send(json.dumps({"realtimeInput": value}))

        if pcm is None:
            await send({"text": text or ""})
            return
        await send({"activityStart": {}})
        for start in range(0, len(pcm), IN_CHUNK):
            chunk = base64.b64encode(pcm[start : start + IN_CHUNK]).decode()
            await send({"audio": {"data": chunk, "mimeType": "audio/pcm;rate=16000"}})
        await send({"activityEnd": {}})

    async def _collect(
        self,
        link: Any,
        emit: Emit,
        confirm: Confirm,
        play: Play,
        tools: bool,
        text: str | None,
        progress: list[bool],
    ) -> LiveReply:
        heard: list[str] = []
        said: list[str] = []
        sleep = shown = called = spoke = untrusted = owed = False
        tainted = self._assistant.tainted

        async def show_heard() -> None:
            nonlocal shown
            words = "".join(heard).strip()
            if not shown and words and text is None:
                shown = True
                await emit({"type": "transcript", "text": words})

        while True:
            wait = WAIT_SECONDS if progress else FIRST_SECONDS
            message = json.loads(await asyncio.wait_for(link.recv(), wait))
            if "goAway" in message:
                log.info("live link will close soon")
            if request := message.get("toolCall"):
                await show_heard()
                called, spoke, owed = True, False, self._answers_apart
                responses = []
                for call in request.get("functionCalls", []):
                    progress.append(True)
                    name = call["name"]
                    if name == SLEEP_TOOL["name"]:
                        sleep, output = True, "done"
                    elif not tools:
                        output = "refused: no tools now, just speak."
                    else:
                        wrapped = {
                            "id": call.get("id") or name,
                            "function": {
                                "name": name,
                                "arguments": json.dumps(call.get("args") or {}),
                            },
                        }
                        tool, output = await self._assistant.call(
                            wrapped, emit, confirm, tainted or untrusted
                        )
                        untrusted = untrusted or bool(tool and tool.untrusted)
                    responses.append(
                        {"id": call.get("id"), "name": name, "response": {"result": output}}
                    )
                await link.send(json.dumps({"toolResponse": {"functionResponses": responses}}))
                continue
            content = message.get("serverContent") or {}
            heard.append((content.get("inputTranscription") or {}).get("text", ""))
            for part in (content.get("modelTurn") or {}).get("parts", []):
                if data := (part.get("inlineData") or {}).get("data"):
                    await show_heard()
                    progress.append(True)
                    spoke = True
                    await play(base64.b64decode(data))
            if piece := (content.get("outputTranscription") or {}).get("text", ""):
                await show_heard()
                said.append(piece)
                spoke = True
                progress.append(True)
                await emit({"type": "delta", "text": piece})
            if not content.get("turnComplete"):
                continue
            if sleep and spoke:
                break  # goodbye is said; the link is closed, so a second one is never heard
            if owed:
                owed = False  # only the turn that made the call has ended; the answer follows
                continue
            # after a tool call, an empty "turn complete" only means the answer is still coming
            if spoke or not called or sleep or self._answers_apart:
                break

        await show_heard()
        question = text if text is not None else "".join(heard).strip()
        answer = "".join(said).strip()
        if question and answer and tools:
            self._assistant.remember(question, answer, untrusted)
        return LiveReply(question or "", answer, sleep, untrusted)
