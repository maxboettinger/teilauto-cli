# Noridoc: notify

Path: @/src/teilauto/services/notify

### Overview

Pluggable push-notification channels (Telegram bot API and ntfy.sh) behind a minimal `Notifier` protocol (`name` attribute + `send(title, message)`), plus a factory that builds notifiers from configuration, a fan-out helper that never raises, and `close_all()` for the notifiers' HTTP clients.

### How it fits into the larger codebase

`build_notifiers(settings)`, `send_all()` and `close_all()` are the entry points, consumed by the `watch`, `autobook`, and `notify test` commands (@/src/teilauto/cli/watch.py, @/src/teilauto/cli/autobook.py, @/src/teilauto/cli/notify_cmd.py), each of which calls `close_all()` in a `finally`. The factory reads `Settings.channels` from @/src/teilauto/core/config.py (already restricted to `telegram`/`ntfy` there) and pulls the Telegram bot token from the secret store (@/src/teilauto/core/tokenstore.py, `TG_BOT_TOKEN_KEY`) with `TEILAUTO_TG_BOT_TOKEN` taking precedence. Misconfiguration (enabled channel with missing token/chat_id/topic, or an unknown channel name) raises `ConfigError` from @/src/teilauto/api/errors.py with a `teilauto config set ...` hint; the Telegram hint points at the hidden-prompt `config set notify.telegram.bot_token` so the token stays out of shell history.

### Core Implementation

`base.py` defines the `Notifier` `Protocol`, `send_all()`, which loops over all notifiers, catches every exception, and returns `"channel: error"` strings instead of raising (this keeps long-running watch/autobook loops alive through notifier outages), and `close_all()`, which calls `close()` on any notifier that has one.

Each notifier lazily creates one persistent `httpx.Client` (20 s timeout) and reuses it across sends; `close()` releases it and a closed client is recreated on the next send. Any status outside 2xx is a failure, which includes redirects since httpx does not follow them by default.

- `telegram.py` POSTs to `api.telegram.org/bot<token>/sendMessage`. `_split_telegram_message()` splits `title\nmessage` into chunks of at most 4096 characters at line boundaries, repeating the title on each chunk and hard-splitting single overlong lines; each chunk is a separate POST.
- `ntfy.py` POSTs the message body to `<server>/<topic>` with the title in a `Title` header.

Callers print the error strings `send_all()` returns as `notify failed: <error>` on stderr, also in `--json` mode. `watch` sends one notification per tick listing every new car, rather than one per car.

### Things to Know

- **Token/topic-leak protection**: neither notifier calls `raise_for_status()` or interpolates httpx exception text, because both can embed the full request URL, which contains the bot token (Telegram) or the topic (ntfy, which can itself be secret). Transport errors become `RuntimeError("... request failed (<ExceptionType>)")`; HTTP errors become `RuntimeError("... returned HTTP <code>")`.
- `telegram.py` installs a `_TelegramTokenFilter` on the `httpx` and `httpcore` loggers at import and again before each client is built. It rewrites `/bot<token>` to `/bot<redacted>` in log messages and arguments, so `-v` or debug logging never shows the token.
- `NtfyNotifier` puts the title in an HTTP header, which is latin-1 only. Callers keep titles ASCII and put emoji in the body.
- `send_all` never writes output itself (services never print; see @/src/teilauto/services/docs.md).

Created and maintained by Nori.
