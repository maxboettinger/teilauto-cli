# Noridoc: core

Path: @/src/teilauto/core

### Overview

Cross-cutting infrastructure with no CLI or HTTP dependencies: layered TOML configuration with per-key validation (`config.py`), secret/token storage with keyring-to-file fallback (`tokenstore.py`), human-friendly time and duration parsing (`timeparse.py`), and haversine distance (`geo.py`).

### How it fits into the larger codebase

`load_settings()` produces the frozen `Settings` dataclass exposed as the lazy, cached `AppContext.settings` property in @/src/teilauto/cli/__init__.py; it only runs the first time a command reads `app.settings`. @/src/teilauto/cli/config_cmd.py drives the raw read/write helpers plus `parse_value_for_key()` and `validate_value()`, so `config set` and `load_settings()` apply the same rules. `MIN_INTERVAL_SEC` also backs the `INTERVAL_SEC` click type in @/src/teilauto/cli/options.py. `tokenstore.load_token()` supplies the session token that `AppContext` injects into `CantamenClient` (@/src/teilauto/api/client.py), and `StoredToken.is_expired()` decides whether that token is sent, refused, or ends a running `watch`/`autobook`. The same secret store holds the Telegram bot token consumed by `build_notifiers()` in @/src/teilauto/services/notify/base.py. `config_dir()` also hosts `autobook.lock` (@/src/teilauto/cli/autobook.py). `parse_time`/`parse_end_time`/`parse_duration`/`add_duration` back the `--from/--for/--until/--deadline` options in @/src/teilauto/cli/options.py and @/src/teilauto/cli/autobook.py. `haversine_m` is used by @/src/teilauto/services/availability.py. Config and secret-store errors raise `ConfigError` from @/src/teilauto/api/errors.py so the root handler renders them uniformly.

### Core Implementation

**config.py**: precedence is built-in `DEFAULTS` ← `config.toml` (deep-merged; a scalar where a table is expected raises `ConfigError`) ← `TEILAUTO_<SECTION>_<KEY>` env vars. Env values are cast to the type of the default (bools accept `1/true/yes/on`, lists are comma-separated). `KNOWN_KEYS` is derived from the leaf keys of `DEFAULTS` and is both the `config get/set` whitelist and the set of env vars scanned. `effective_config()` runs every merged value through `validate_value()`, and `load_settings()` builds `Settings` from that result, so a bad value anywhere fails as one `ConfigError` with a `config set`/`config unset` hint.

| Function | Role |
| --- | --- |
| `parse_value_for_key(key, text)` | Parses `config set` text by the default's type: strict `true`/`false`, int, finite float, comma list (`""` means empty list), or verbatim string (so `notify.ntfy.topic 1e5` stays a string) |
| `validate_value(key, value)` | Type and range checks: lat -90..90, lng -180..180, radius ≥ 1, fuel 0..100, window ≥ 1, interval ≥ `MIN_INTERVAL_SEC` (15), channels ⊆ `VALID_CHANNELS`; rejects NaN/inf and bools for numbers; coerces legacy int values of string keys (`prov_id`, `chat_id`) to `str` |
| `_cast(key, value, caster)` | Wraps casts that can fail and re-raises `TypeError`/`ValueError` as `ConfigError` |

The config directory comes from `platformdirs.user_config_path("teilauto")`, overridable wholesale via `TEILAUTO_CONFIG_DIR`. Invalid TOML raises `ConfigError` with a fix-or-delete hint.

**tokenstore.py**: secrets are namespaced under keyring service `teilauto-cli`. Write path: try keyring; on any exception fall back to `secrets.json` in the config dir, warning once per process. The fallback file is created 0600 from birth (`os.open(..., 0o600)`, atomic `os.replace`, extra `chmod`). Read path: keyring first, then the file. A `secrets.json` that is not valid JSON, not an object, or holds a non-string entry raises `ConfigError` pointing at `auth logout`. `delete_secret()` scrubs both locations: on `PasswordDeleteError` it re-reads the keyring and only fails when the entry is still there or the check errors; `NoKeyringError` counts as nothing to delete; any other keyring error raises `ConfigError` after the file is scrubbed. Deleting from a corrupt `secrets.json` removes the file, which is how logout resets it. Env overrides always win: `TEILAUTO_TOKEN` short-circuits `load_token()` (a `StoredToken` with no expiry/customer), and `TEILAUTO_TG_BOT_TOKEN` is checked before the store in the notifier factory. The session token is a JSON blob `{id, expiry, customer_id}` under key `cantamen-token`; `load_token()` rejects a blob with a missing id or non-string fields as corrupt. `StoredToken.is_expired(now)` is true only for a parseable expiry at or before `now` (offset-less expiry is treated as UTC); no or unparsable expiry means not expired. The account password is never persisted.

**timeparse.py**:

- `parse_time` accepts `now`, `HH:MM`, `today/tomorrow HH:MM`, and ISO-8601 (trailing `Z`/`z` normalized to `+00:00`); a bare `HH:MM` more than a minute in the past rolls over to tomorrow.
- `parse_end_time(text, start=)` resolves a bare `HH:MM` on the local date of `start`, rolling a day when that time is not after `start`; everything else goes to `parse_time`. This makes `--from tomorrow 09:00 --until 11:00` end tomorrow.
- `add_duration(start, duration)` adds on the UTC timeline and converts back, so a 1h window across a DST change is one real hour.
- `parse_duration` accepts `30m`, `2h`, `1h30m`, `45min`, or a bare minute count, and rejects zero.

**geo.py**: plain haversine on WGS84 coordinates returning metres.

### Things to Know

- Naive local times are localized by `_localize_naive()`, which rejects a time in the spring DST gap ("does not exist") and a time in the autumn fold ("is ambiguous", asks for an explicit offset). An explicit ISO offset bypasses both checks.
- Zone choice: a `now` carrying a real tz database zone (e.g. `ZoneInfo`) is reused; a naive or fixed-offset `now` (`datetime.timezone`) falls back to the system zone, so a future date gets that date's offset. Without this, `--from 2027-07-01T10:00` given in winter used the winter offset and booked an hour late.
- `TEILAUTO_CONFIG_DIR` is not a multi-account profile mechanism: keyring secrets are global under service `teilauto-cli`, so two config dirs on one machine share the session and bot tokens unless the file fallback is in use. This is an owner decision.
- `secrets.json` is also consulted when keyring reads fail, so a machine that later gains a keyring backend still finds file-stored secrets.
- `Settings` is flat and frozen; CLI code never re-reads config mid-run.
- `notify.telegram.bot_token` is deliberately absent from `DEFAULTS`/`KNOWN_KEYS`: it is a secret handled by @/src/teilauto/cli/config_cmd.py via `SECRET_KEYS`, never written to the TOML file.

Created and maintained by Nori.
