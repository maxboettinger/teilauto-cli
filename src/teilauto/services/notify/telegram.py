from __future__ import annotations

import logging
import re

import httpx

MAX_MESSAGE_LENGTH = 4096
_BOT_TOKEN_RE = re.compile(r"/bot[^/\s\"'&?]+(?=/|$|\s|\"|')")


def _redact_bot_token(text: str) -> str:
    return _BOT_TOKEN_RE.sub("/bot<redacted>", text)


def _redact_arg(arg: object) -> object:
    if isinstance(arg, (int, float, bool)) or arg is None:
        return arg
    if isinstance(arg, bytes):
        decoded = arg.decode("latin-1", errors="replace")
        if _BOT_TOKEN_RE.search(decoded):
            return _redact_bot_token(decoded).encode("latin-1", errors="replace")
        return arg
    text = str(arg)
    if _BOT_TOKEN_RE.search(text):
        return _redact_bot_token(text)
    return arg


class _TelegramTokenFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str) and _BOT_TOKEN_RE.search(record.msg):
            record.msg = _redact_bot_token(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact_arg(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: _redact_arg(v) for k, v in record.args.items()}
        elif record.args is not None:
            record.args = _redact_arg(record.args)
        return True


def _install_log_filter() -> None:
    for logger_name in ("httpx", "httpcore"):
        logger = logging.getLogger(logger_name)
        if not any(isinstance(f, _TelegramTokenFilter) for f in logger.filters):
            logger.addFilter(_TelegramTokenFilter())


_install_log_filter()


def _split_telegram_message(title: str, message: str, limit: int = MAX_MESSAGE_LENGTH) -> list[str]:
    """Split a message at line boundaries so each chunk (including title) is <= `limit` chars."""
    full = f"{title}\n{message}" if title else message
    if len(full) <= limit:
        return [full]

    prefix = f"{title}\n" if title else ""
    max_body = limit - len(prefix)
    if max_body <= 0:
        return [full[i : i + limit] for i in range(0, len(full), limit)]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        if current:
            chunks.append(prefix + "\n".join(current))
            current = []
            current_len = 0

    for line in message.split("\n"):
        if len(line) > max_body:
            flush()
            for i in range(0, len(line), max_body):
                chunks.append(prefix + line[i : i + max_body])
            continue
        added = len(line) + (1 if current else 0)
        if current and current_len + added > max_body:
            flush()
        current.append(line)
        current_len += len(line) + (1 if len(current) > 1 else 0)

    flush()
    return chunks or [full[:limit]]


class TelegramNotifier:
    name = "telegram"

    def __init__(self, bot_token: str, chat_id: str) -> None:
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._client: httpx.Client | None = None

    def _get_client(self) -> httpx.Client:
        _install_log_filter()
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
        client = self._get_client()
        url = f"https://api.telegram.org/bot{self._bot_token}/sendMessage"
        for text in _split_telegram_message(title, message):
            try:
                resp = client.post(url, data={"chat_id": self._chat_id, "text": text})
            except httpx.HTTPError as exc:  # never expose exc text (may embed bot URL)
                raise RuntimeError(f"Telegram request failed ({type(exc).__name__})") from exc
            if not (200 <= resp.status_code < 300):
                raise RuntimeError(f"Telegram API returned HTTP {resp.status_code}")
