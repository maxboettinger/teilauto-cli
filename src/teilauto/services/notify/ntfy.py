from __future__ import annotations

import httpx


class NtfyNotifier:
    name = "ntfy"

    def __init__(self, server: str, topic: str) -> None:
        self._url = f"{server.rstrip('/')}/{topic}"
        self._client: httpx.Client | None = None

    def _get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(timeout=20.0)
        return self._client

    def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            self._client.close()

    def __enter__(self) -> NtfyNotifier:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def send(self, title: str, message: str) -> None:
        # HTTP headers are latin-1: keep titles ASCII, emoji go in the body.
        headers = {"Title": title} if title else {}
        try:
            resp = self._get_client().post(self._url, content=message.encode(), headers=headers)
        except httpx.HTTPError as exc:  # transport errors; never expose exc text (may embed URL)
            raise RuntimeError(f"ntfy request failed ({type(exc).__name__})") from exc
        if not (200 <= resp.status_code < 300):
            raise RuntimeError(f"ntfy returned HTTP {resp.status_code}")
