"""Talk to Jarvis from the owner's phone through their own Telegram bot (official Bot API).

Only the chat id in TELEGRAM_CHAT_ID is obeyed. Anyone else is told their id and nothing else.
"""

import asyncio
import logging
from typing import Any

import httpx

from brain.assistant import Assistant
from brain.chat import BrainError

log = logging.getLogger("jarvis.telegram")
POLL_SECONDS = 50


class Telegram:
    def __init__(
        self, client: httpx.AsyncClient, token: str, owner: str, assistant: Assistant
    ) -> None:
        self._client = client
        self._base = f"https://api.telegram.org/bot{token}"
        self._owner = owner.strip()
        self._assistant = assistant
        self._offset = 0

    async def _api(self, method: str, **data: Any) -> Any:
        response = await self._client.post(
            f"{self._base}/{method}", json=data, timeout=POLL_SECONDS + 10
        )
        response.raise_for_status()
        return response.json()["result"]

    @property
    def ready(self) -> bool:
        return bool(self._owner)

    async def send(self, text: str) -> bool:
        if not self._owner:
            return False
        try:
            await self._api("sendMessage", chat_id=self._owner, text=text[:4000])
            return True
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.warning("could not send (%s)", type(exc).__name__)  # the address holds the token
            return False

    async def poll(self) -> None:
        for update in await self._api("getUpdates", offset=self._offset, timeout=POLL_SECONDS):
            self._offset = update["update_id"] + 1
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            text = str(message.get("text", "")).strip()
            if chat.get("type") != "private" or not text:
                continue
            if str(chat.get("id")) != self._owner:
                if not self._owner:
                    await self._api(
                        "sendMessage",
                        chat_id=chat["id"],
                        text=f"Your chat id is {chat['id']}. Put TELEGRAM_CHAT_ID={chat['id']} "
                        "in Jarvis's .env file and restart it.",
                    )
                continue
            await self.send(await self._answer(text))

    async def _answer(self, text: str) -> str:
        async def quiet(event: dict[str, Any]) -> None:
            pass

        async def refuse(summary: str, detail: str) -> bool:
            return False  # a "yes" can only be given at the laptop

        try:
            return await self._assistant.run(text[:4000], quiet, refuse)
        except BrainError as exc:
            return str(exc)
        except Exception:
            log.exception("telegram turn failed")
            return "Something broke while doing that."

    async def run(self) -> None:
        # messages sent while Jarvis was off are skipped: an old "shut down" must not run now
        try:
            if old := await self._api("getUpdates", offset=-1, timeout=0):
                self._offset = old[-1]["update_id"] + 1
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.warning("start failed (%s)", type(exc).__name__)
        while True:
            try:
                await self.poll()
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                log.warning("poll failed (%s)", type(exc).__name__)
                await asyncio.sleep(10)
