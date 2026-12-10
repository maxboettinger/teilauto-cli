from __future__ import annotations

import httpx


class TelegramNotifier:
    name = "telegram"

    def __init__(self, bot_token: str, chat_id: str) -> None:
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._client: httpx.Client | None = None

    def _get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(timeout=20.0)
        return self._client

    def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            self._client.close()

    def __enter__(self) -> TelegramNotifier:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def send(self, title: str, message: str) -> None:
        text = f"{title}\n{message}" if title else message
        try:
            resp = self._get_client().post(
                f"https://api.telegram.org/bot{self._bot_token}/sendMessage",
                data={"chat_id": self._chat_id, "text": text},
            )
        except httpx.HTTPError as exc:  # transport errors; never expose exc text (may embed URL)
            raise RuntimeError(f"Telegram request failed ({type(exc).__name__})") from exc
        if resp.status_code >= 400:
            raise RuntimeError(f"Telegram API returned HTTP {resp.status_code}")
