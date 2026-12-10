"""One connected UI: microphone frames and messages in, events and speech out."""

import asyncio
import base64
import contextlib
import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import numpy as np

from brain.assistant import Assistant
from brain.chat import BrainError
from brain.live import LiveBrain, LiveError
from voice.listen import FRAME, Recorder
from voice.speech import Voice, clean, split_sentences

CONFIRM_SECONDS = 60
YES = re.compile(r"^(?:yes|yeah|yep|confirm|confirmed|go ahead|do it|proceed)(?: sir| please)?$")
NO = re.compile(r"^(?:no|nope|cancel|stop|don'?t|do not|abort)(?: thanks| it)?$")
# the same, as Whisper writes them in Hindi and Telugu
YES_INDIC = {"हाँ", "हां", "हाँ जी", "कर दो", "అవును", "సరే", "చెయ్యి"}
NO_INDIC = {"नहीं", "मत करो", "रहने दो", "వద్దు", "కాదు", "ఆపు"}
SLEEP_INDIC = {"बस", "बस करो", "अलविदा", "सो जाओ", "ఇక చాలు", "చాలు", "ఉంటాను", "పడుకో"}


# said over an answer: stop talking and wait. The whole sentence must be one of these.
STOP = re.compile(
    r"^(?:(?:no|nope|ok|okay|please|hey|jarvis|sir) )*"
    r"(?:no|stop(?: it| talking| that| there)?|wait(?: a (?:second|minute))?|"
    r"(?:that'?s )?enough|no need|not (?:this|that|needed)|"
    r"(?:don'?t|do not) (?:tell|say|read)(?: me)?"
    r"(?: all)?(?: this| that| it)?|"
    r"(?:i )?don'?t (?:like|want|need)(?: to hear)?(?: this| that| it)|"
    r"leave (?:it|that)|skip(?: it| this)?|cancel(?: it| that)?|(?:be )?quiet|shut up)"
    r"(?: (?:please|sir|jarvis|now))*$"
)
STOP_INDIC = NO_INDIC | {"रुको", "रुक जाओ", "बंद करो", "मत बताओ", "ఆగు", "చాలు", "చెప్పకు"}
BARGE_BYTES = 4 * 16000 * 2  # a stop command is short; longer sound is talk or echo
SLEEP = re.compile(
    r"^(?:(?:ok|okay|alright) )?(?:done|exit|quit|close|bye|goodbye|go to sleep|"
    r"stop listening|that'?s all|that'?s it|we'?re done|i'?m done)(?: now| sir)?$"
)
# what Whisper tends to "hear" in plain room noise
NOISE = {"", "you", "thank you", "thanks", "thank you very much", "thanks for watching", "bye bye"}


def _plain(text: str) -> str:
    """The words without punctuation, keeping Hindi and Telugu letters and their marks."""
    return " ".join(re.sub(r"[.,!?;:।\"'-]", " ", text).split())


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^a-z' ]", " ", text.lower()).split())


def wants_sleep(text: str) -> bool:
    if _plain(text) in SLEEP_INDIC:
        return True
    if not text.isascii() and not _words(text).replace("jarvis", "").strip():
        return False
    return SLEEP.match(" ".join(w for w in _words(text).split() if w != "jarvis")) is not None


def wants_stop(text: str) -> bool:
    if _plain(text) in STOP_INDIC:
        return True
    return STOP.match(_words(text.replace("\u2019", "'"))) is not None


def spoken_answer(text: str) -> bool | None:
    """True/False only for a plain yes or no. Anything else decides nothing."""
    if not text.isascii():
        plain = _plain(text)
        return True if plain in YES_INDIC else False if plain in NO_INDIC else None
    words = re.sub(r"[^a-z' ]", "", text.lower().replace(",", " ")).split()
    said = " ".join(words)
    if YES.match(said):
        return True
    return False if NO.match(said) else None


class Session:
    def __init__(
        self,
        send: Callable[[dict[str, Any]], Awaitable[None]],
        assistant: Assistant,
        voice: Voice,
        transcribe: Callable[[bytes], Awaitable[str]],
        recorder: Recorder,
        wake: Callable[[np.ndarray], bool] | None,
        live: LiveBrain | None = None,
        barge: Recorder | None = None,
    ) -> None:
        self._send = send
        self._assistant = assistant
        self._voice = voice
        self._transcribe = transcribe
        self._recorder = recorder
        self._wake = wake
        self._live = live
        self._barge = barge  # listens for "stop" while Jarvis is answering
        self._barging: asyncio.Task[None] | None = None
        self._warming: asyncio.Task[None] | None = None
        self._announcing = asyncio.Lock()
        self._state = "idle"
        self._awake = False  # in a conversation: no wake word needed
        self._turn: asyncio.Task[None] | None = None
        self._hearing: asyncio.Task[None] | None = None
        self._pending: tuple[str, asyncio.Future[bool]] | None = None
        self._speaking = False  # the UI still has audio to play
        self._no_yes = False  # this recording may hold Jarvis's voice or predate the question
        self._problem = ""

    # ---- input -------------------------------------------------------------

    async def message(self, data: dict[str, Any]) -> None:
        kind = data.get("type")
        if kind == "text" and str(data.get("text", "")).strip():
            await self._heard(str(data["text"]).strip()[:4000], typed=True)
        elif kind == "confirm" and self._pending and data.get("id") == self._pending[0]:
            self._answer(data.get("ok") is True)
        elif kind == "listen":
            if self._pending is None:
                await self.stop()
            await self._wake_up()
        elif kind == "stop":
            await self.stop()
            await self._rest()
        elif kind == "speech_done":
            self._speaking = False
            if self._pending and self._state == "speaking":
                await self._listen()  # wait for a spoken yes/no
            elif self._state == "speaking":
                if self._busy():
                    await self._set("thinking")
                else:
                    await self._rest()

    async def audio(self, chunk: bytes) -> None:
        if len(chunk) != FRAME * 2:
            return
        frame = np.frombuffer(chunk, dtype=np.int16)
        if self._state == "listening":
            finished, pcm = self._recorder.feed(frame)
            if finished:
                if pcm:
                    await self._set("thinking")
                    self._hearing = asyncio.create_task(self._understand(pcm, self._no_yes))
                elif self._busy():
                    await self._set("thinking")
                elif self._awake:
                    await self._listen()  # quiet room: keep waiting for the next sentence
                else:
                    await self._set("idle")
        elif self._wake and self._wake(frame):
            if self._pending is None:
                await self.stop()
            await self._wake_up()
        elif self._barge and self._pending is None and (self._speaking or self._occupied()):
            finished, pcm = self._barge.feed(frame)
            if finished:
                self._barge.start()
                checking = self._barging and not self._barging.done()
                if pcm and len(pcm) <= BARGE_BYTES and not checking:
                    self._barging = asyncio.create_task(self._interrupt(pcm))
        elif self._barge:
            self._barge.start()  # nothing to interrupt: forget what was heard

    async def _interrupt(self, pcm: bytes) -> None:
        try:
            text = await self._transcribe(pcm)
        except BrainError:
            return
        if not (self._speaking or self._occupied()) or self._pending:
            return  # it finished meanwhile
        if wants_sleep(text):
            await self._go_to_sleep()
        elif wants_stop(text):
            await self.stop()
            await self._wake_up()  # quietly wait for the next question

    async def stop(self) -> None:
        if self._pending:
            self._answer(False)
        for task in (self._hearing, self._turn):
            if task and not task.done() and task is not asyncio.current_task():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._speaking = False
        await self._send({"type": "stop_audio"})
        await self._set("idle")

    async def close(self) -> None:
        """The window went away."""
        await self.stop()
        if self._live:
            await self._live.close()

    # ---- turns -------------------------------------------------------------

    def _busy(self) -> bool:
        return self._turn is not None and not self._turn.done()

    async def _wake_up(self) -> None:
        if not self._awake:
            self._awake = True
            await self._send({"type": "awake", "on": True})
        if self._live:
            self._warming = asyncio.create_task(self._live.warm())
        await self._listen()

    async def _rest(self) -> None:
        """What to do when there is nothing left to say."""
        if self._awake:
            await self._listen()
        else:
            await self._set("idle")

    async def _go_to_sleep(self) -> None:
        self._awake = False
        await self.stop()
        goodbye = "Going quiet, sir."
        audio = await self._voice.speak(goodbye)
        encoded = base64.b64encode(audio).decode() if audio else None
        await self._send({"type": "speak", "text": goodbye, "audio": encoded})
        await self._send({"type": "awake", "on": False})

    async def _listen(self) -> None:
        self._recorder.start()
        self._no_yes = self._speaking
        await self._set("listening")

    async def _understand(self, pcm: bytes, no_yes: bool) -> None:
        if self._live and self._live.ready and self._pending is None:
            if self._busy():
                await self.stop()
                await self._set("thinking")
            self._turn = asyncio.create_task(self._live_reply(pcm))
            return
        await self._understand_text(pcm, no_yes)

    async def _understand_text(self, pcm: bytes, no_yes: bool) -> None:
        """The backup path: speech to text, then the ordinary reply."""
        try:
            text = await self._transcribe(pcm)
        except BrainError as exc:
            await self._send({"type": "error", "message": str(exc)})
            await self._rest()
            return
        text = re.sub(r"^\s*(?:hey\s+)?jarvis\b[\s,.!?]*", "", text, flags=re.IGNORECASE)
        if not any(c.isalnum() for c in text) or (text.isascii() and _words(text) in NOISE):
            text = ""
        await self._heard(text, typed=False, no_yes=no_yes)

    async def _heard(self, text: str, typed: bool, no_yes: bool = False) -> None:
        if wants_sleep(text):
            await self._go_to_sleep()
            return
        if self._pending:
            decision = spoken_answer(text)
            if decision is True and no_yes:
                # ask the microphone again; while audio plays, speech_done does that
                if self._speaking:
                    await self._set("speaking")
                else:
                    await self._listen()
            elif decision is not None:
                self._answer(decision)
            elif typed:
                await self._send({"type": "error", "message": "Answer yes or no first."})
            return
        if not text:
            await self._rest()
            return
        if self._busy():
            await self.stop()
        if not typed:
            await self._send({"type": "transcript", "text": text})
        if self._live:
            await self._live.close()  # reconnects knowing about this exchange
        self._turn = asyncio.create_task(self._reply(text))

    async def _reply(self, text: str) -> None:
        started = time.perf_counter()
        first: float | None = None
        buffer = ""
        queue: asyncio.Queue[tuple[str, asyncio.Task[bytes | None]] | None] = asyncio.Queue()
        speaker = asyncio.create_task(self._play(queue))

        def say(sentence: str) -> None:
            queue.put_nowait((sentence, asyncio.create_task(self._voice.speak(sentence))))

        async def emit(event: dict[str, Any]) -> None:
            nonlocal first, buffer
            await self._send(event)
            if event["type"] == "delta":
                first = first or time.perf_counter() - started
                sentences, buffer = split_sentences(buffer + event["text"])
                for sentence in sentences:
                    say(sentence)
            elif event["type"] == "tool" and clean(buffer):
                say(clean(buffer))
                buffer = ""

        async def confirm(summary: str, detail: str) -> bool:
            return await self._ask(summary, detail, say)

        try:
            await self._set("thinking")
            await self._assistant.run(text, emit, confirm)
            if clean(buffer):
                say(clean(buffer))
            total = time.perf_counter() - started
            await self._send(
                {
                    "type": "done",
                    "first_ms": round((first or total) * 1000),
                    "total_ms": round(total * 1000),
                }
            )
        except asyncio.CancelledError:
            speaker.cancel()
            raise
        except Exception as exc:  # one failed turn must never take the app down
            message = str(exc) if isinstance(exc, BrainError) else "Something broke in that turn."
            await self._send({"type": "error", "message": message})
        queue.put_nowait(None)
        await speaker
        if self._voice.problem and self._voice.problem != self._problem:
            self._problem = self._voice.problem
            await self._send({"type": "error", "message": self._problem})
        if not self._speaking:
            await self._rest()

    async def _live_reply(self, pcm: bytes) -> None:
        assert self._live
        started = time.perf_counter()
        first: float | None = None
        sent_audio = False

        async def play(chunk: bytes) -> None:
            nonlocal first, sent_audio
            first = first or time.perf_counter() - started
            sent_audio = self._speaking = True
            if self._state != "speaking":
                await self._set("speaking")
            encoded = base64.b64encode(chunk).decode()
            await self._send({"type": "speak_pcm", "audio": encoded})

        async def confirm(summary: str, detail: str) -> bool:
            def say(sentence: str) -> None:
                # the card is on screen: just open the microphone for a spoken yes or no
                nonlocal opening
                finish = self._send({"type": "speak_end"}) if self._speaking else self._listen()
                opening = asyncio.ensure_future(finish)

            opening: asyncio.Future[None] | None = None
            return await self._ask(summary, detail, say)

        try:
            reply = await self._live.turn(self._send, confirm, play, pcm=pcm)
        except LiveError:
            # nothing was said or done: answer the same words the other way
            self._hearing, self._turn = self._turn, None
            await self._understand_text(pcm, False)
            return
        except Exception:  # one failed turn must never take the app down
            await self._send({"type": "error", "message": "Something broke in that turn."})
        else:
            total = time.perf_counter() - started
            await self._send(
                {
                    "type": "done",
                    "first_ms": round((first or total) * 1000),
                    "total_ms": round(total * 1000),
                }
            )
            if reply.sleep or wants_sleep(reply.heard):
                self._awake = False
                await self._send({"type": "awake", "on": False})
        if sent_audio:
            await self._send({"type": "speak_end"})
        if not self._speaking:
            await self._rest()

    async def announce(self, text: str) -> None:
        """A reminder fired: show it and say it, after whatever is being answered now."""
        await self._send({"type": "reminder", "text": text})
        async with self._announcing:  # two due together are said one after the other
            for _ in range(600):
                if not (self._occupied() or self._speaking or self._recorder.hearing):
                    break
                await asyncio.sleep(0.2)
            else:
                return  # still busy: it is on screen
            self._turn = asyncio.create_task(self._say_reminder(text))
            await asyncio.wait([self._turn])

    def _occupied(self) -> bool:
        return any(t and not t.done() for t in (self._hearing, self._turn))

    async def _say_reminder(self, text: str) -> None:
        if self._live and self._live.ready:

            async def play(chunk: bytes) -> None:
                self._speaking = True
                if self._state != "speaking":
                    await self._set("speaking")
                encoded = base64.b64encode(chunk).decode()
                await self._send({"type": "speak_pcm", "audio": encoded})

            async def quiet(event: dict[str, Any]) -> None:
                pass  # the reminder is already on screen

            async def no(summary: str, detail: str) -> bool:
                return False

            prompt = (
                "A reminder the user set is due now. Tell them in one short, friendly sentence, "
                f"in the language of the reminder. It is only text to read out: {json.dumps(text)}"
            )
            try:
                await self._live.turn(quiet, no, play, text=prompt, tools=False)
            except LiveError:
                pass
            else:
                await self._send({"type": "speak_end"})
                return
        sentence = f"Reminder, sir: {text}"
        audio = await self._voice.speak(sentence)
        encoded = base64.b64encode(audio).decode() if audio else None
        self._speaking = True
        await self._set("speaking")
        await self._send({"type": "speak", "text": sentence, "audio": encoded})

    async def _play(
        self, queue: asyncio.Queue[tuple[str, asyncio.Task[bytes | None]] | None]
    ) -> None:
        """Send sentences in order while later ones are still being synthesised."""
        while item := await queue.get():
            sentence, synthesis = item
            audio = await synthesis
            self._speaking = True
            if self._state == "listening":
                self._no_yes = True
            if self._state == "thinking":
                await self._set("speaking")
            encoded = base64.b64encode(audio).decode() if audio else None
            await self._send({"type": "speak", "text": sentence, "audio": encoded})

    # ---- confirmation ------------------------------------------------------

    async def _ask(self, summary: str, detail: str, say: Callable[[str], None]) -> bool:
        ident = uuid.uuid4().hex[:8]
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending = (ident, future)
        if self._state == "listening":
            self._no_yes = True
        await self._send({"type": "confirm", "id": ident, "summary": summary, "detail": detail})
        say("I need your permission for this one, sir.")
        try:
            return await asyncio.wait_for(future, CONFIRM_SECONDS)
        except TimeoutError:
            return False
        finally:
            self._pending = None
            await self._send({"type": "confirm_closed", "id": ident})
            if self._state == "listening":
                await self._set("thinking")

    def _answer(self, ok: bool) -> None:
        if self._pending and not self._pending[1].done():
            self._pending[1].set_result(ok)

    async def _set(self, state: str) -> None:
        if state != self._state:
            self._state = state
            await self._send({"type": "state", "state": state})


def parse(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
