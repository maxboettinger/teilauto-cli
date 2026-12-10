# teilauto-cli

> Book a CityFlitzer before anyone else does — from your terminal.

[![CI](https://github.com/maxboettinger/teilauto-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/maxboettinger/teilauto-cli/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/teilauto-cli)](https://pypi.org/project/teilauto-cli/)
[![Python versions](https://img.shields.io/pypi/pyversions/teilauto-cli)](https://pypi.org/project/teilauto-cli/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An unofficial command-line client for [teilauto](https://teilauto.net)/CityFlitzer
carsharing (Leipzig & Mitteldeutschland). Search cars, check prices, and manage
bookings without opening a browser — plus `teilauto autobook`, which watches for
a matching car and books it the instant one becomes free, then pings you on
Telegram or ntfy.

## Install

```bash
uv tool install teilauto-cli     # or: pipx install teilauto-cli
```

Requires Python 3.10+.

## 30 seconds to your first car

```bash
teilauto auth login                        # once; token lasts ~90 days
teilauto config set location.lat 51.3455    # your home coordinates (default: Leipzig Hbf — set your own!)
teilauto config set location.lng 12.3821
teilauto cars list                          # what's nearby?
teilauto bookings create 111 --for 1h       # book the VW Polo for an hour
```

`cars list` shows what's parked around you, closest first:

```
                                        Cars
┏━━━━━┳━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┓
┃ ID  ┃ Name    ┃ Plate     ┃ Fuel ┃ Distance ┃ Address                 ┃ Available ┃
┡━━━━━╇━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━┩
│ 111 │ VW Polo │ L-TA 1111 │ 80%  │ 62 m     │ Willy-Brandt-Platz 7    │ ✓         │
│ 222 │ VW Golf │ L-TA 2222 │ 20%  │ 62 m     │ Willy-Brandt-Platz 7    │ ✗         │
└─────┴─────────┴───────────┴──────┴──────────┴─────────────────────────┴───────────┘
```

## Autobook (the good part)

`autobook` runs `cars list` on a loop and books the first car that matches your
criteria — no manual refreshing, no lost race against other members.

```bash
teilauto autobook --radius 800 --deadline 18:00
```

What it does:

1. Prints the criteria (location, booking window, min fuel, the resolved
   deadline with its date) and asks you to confirm. Skip with `--yes`
   (required if you also pass `--json`, since JSON mode can't prompt).
2. Refuses to start if you already have an upcoming booking (override with
   `--allow-existing`) or if another autobook is running on this machine.
3. Polls `cars list` every `--interval` seconds (120 s by default, at least
   15 s) for available cars with coordinates inside your radius.
4. Books the closest match and exits. The booked window lies inside the
   window it just checked. A car whose booking fails (someone beat you to it)
   is tried at most 3 times in total. A rate limit (HTTP 429) pauses
   booking for the time the API asks for.
5. Sends each booking request once and never repeats it. If the answer is
   unclear (timeout, server error), autobook looks at your bookings: a
   booking for that car counts as success; if none exists it moves on; if
   the check also fails it stops with exit code 1 (`--json` status
   `unknown`), so check the app.
6. Never books after `--deadline` or `--until`. When the cutoff passes with
   nothing booked it exits with code 2 (`no_match`), or code 1 (`error`) if
   not a single poll succeeded.
7. Prints the result first, then notifies you. A login that expires during
   the run is reported through your notification channels before exit 3.
8. `--dry-run` does everything except the actual booking (no login required,
   no lock, no existing-booking check). Use it to check your criteria first.

**About the booking window:** CityFlitzer bills actual usage — the first
started hour in full, then 15-minute steps, plus kilometers — and the booked
end time is rewritten to when you actually end the trip. The window `--for`
sets (default: 1h) is a formality the API requires and only affects the
availability check, so you neither overpay by booking long nor need to extend
a short booking.

This spends real money on your real account the moment a match is found.
There's an inherent race: someone else's app can win the same car between your
poll and your booking request — that's what the retry logic is for, not a bug.

## Notifications

Configure Telegram, ntfy, or both — `watch` and `autobook` send updates through
whichever channels you enable.

**Telegram** — create a bot with [@BotFather](https://t.me/BotFather), then:

```bash
teilauto config set notify.telegram.bot_token                            # prompts hidden; stored in OS keyring
teilauto config set notify.telegram.chat_id 987654321                    # your chat/user id
teilauto config set notify.channels telegram
```

**ntfy** — pick a topic name, subscribe to it in the [ntfy app](https://ntfy.sh/),
then:

```bash
teilauto config set notify.ntfy.topic my-teilauto-alerts
teilauto config set notify.channels telegram,ntfy   # comma-separated to use both
```

Turn all notifications off with `teilauto config set notify.channels ""`.

Verify either (or both) with:

```bash
teilauto notify test
```

## Commands

| Command | What it does |
| --- | --- |
| `teilauto auth login` | Log in; stores a session token good for ~90 days. |
| `teilauto auth status` | Show whether you're logged in and until when. |
| `teilauto auth logout` | Delete the stored token. |
| `teilauto cars list` | List cars near a location, closest first. |
| `teilauto cars show CAR_ID` | Car detail plus blocked time ranges (next 24h by default). |
| `teilauto price CAR_ID` | Price of booking a car for a time window. Login required for real prices; unauthenticated requests return "unknown". For CityFlitzer the API always prices a fixed 48h worst case regardless of the requested window — actual billing follows usage. |
| `teilauto providers list` | Operators you can log in to — pick your `api.prov_id` from here. |
| `teilauto bookings list` | Your bookings (upcoming only by default). |
| `teilauto bookings show BOOKING_ID` | One booking in detail. |
| `teilauto bookings create CAR_ID` | Book a car for a time window (asks for confirmation; skip with `--yes`, required if you also pass `--json`). |
| `teilauto bookings cancel BOOKING_ID` | Show the booking and cancel it after confirmation (`--json` requires `--yes`). |
| `teilauto bills list` | Your bills, newest first, with the accumulated total. |
| `teilauto bills download BILL_ID` | Download a bill's itemized PDF. |
| `teilauto watch` | Poll for newly available cars and notify — never books. |
| `teilauto autobook` | Poll and book the first match automatically. |
| `teilauto notify test` | Send a test message through every configured channel. |
| `teilauto config list/get/set/unset/path` | Inspect and edit configuration. |

Every command and group supports `-h`/`--help` for its full option list.

**Times:** `--from`, `--until` and `--deadline` accept `now`, `14:30`,
`today 14:30`, `tomorrow 09:00` or ISO-8601. A bare `--until 10:00` falls on
the day of `--from` (the next day if it is not after `--from`). On DST change
days, a local time that doesn't exist or occurs twice is rejected; add an
offset instead, e.g. `2027-10-31T02:30+01:00`.

## Configuration

Config lives in a TOML file; run `teilauto config path` to find it (it uses
[platformdirs](https://pypi.org/project/platformdirs/), so the location
follows OS convention — e.g. `~/.config/teilauto/config.toml` on Linux).
`teilauto config list` shows the effective configuration — defaults, then file,
then environment overrides:

| Key | Default | Meaning |
| --- | --- | --- |
| `location.lat` | `51.3455` | Home latitude used when `--lat` isn't given (default: Leipzig Hbf — set your own). |
| `location.lng` | `12.3821` | Home longitude used when `--lng` isn't given (default: Leipzig Hbf — set your own). |
| `location.radius_m` | `500` | Default search radius in metres. |
| `defaults.min_fuel` | `0.0` | Default minimum fuel level (%) filter. |
| `defaults.window_min` | `30` | Default booking/search window length in minutes. |
| `defaults.interval_sec` | `120` | Default poll interval for `watch`/`autobook`, in seconds (minimum 15). |
| `api.prov_id` | `'118'` | Your operator's Cantamen provider id (default: teilauto Mitteldeutschland) — see `teilauto providers list`. |
| `api.key` | `''` | App-level `x-api-key` sent with every request. Empty picks it from `api.prov_id`: the teilauto website key for `118` (the only key that shows CityFlitzers), the Carsharing Deutschland app key for every other operator. Rarely needs changing. |
| `notify.channels` | `[]` | Active notification channels: `telegram`, `ntfy`, or both. |
| `notify.telegram.chat_id` | `''` | Telegram chat/user id to message. |
| `notify.ntfy.topic` | `''` | ntfy.sh topic to publish to. |
| `notify.ntfy.server` | `'https://ntfy.sh'` | ntfy server, if self-hosting. |

`notify.telegram.bot_token` is a secret and doesn't appear in `config list` —
set it with `config set`, and it's stored in the OS keyring, not the file.

Every key can be overridden with an environment variable:
`TEILAUTO_<SECTION>_<KEY>` (dots become underscores, uppercased) —
e.g. `TEILAUTO_LOCATION_RADIUS_M=800`. Two extra env vars exist outside the
config-key scheme: `TEILAUTO_TOKEN` (override the session token) and
`TEILAUTO_TG_BOT_TOKEN` (override the Telegram bot token), plus
`TEILAUTO_CONFIG_DIR` to point the whole config directory somewhere else
(handy for tests). Keyring secrets are global, so this is not a way to
use several accounts on one machine.

**Secrets** (session token, Telegram bot token) are stored in this order:
OS keyring first; if no keyring is available, a `secrets.json` file in the
config directory with `chmod 600` permissions; environment variables always
win over both. Your account password is never stored anywhere — only the
session token returned by login.

## Other operators (all teilauto regions, stadtmobil, …)

The backend is multi-tenant: dozens of German carsharing operators share it,
distinguished by a provider id. The default configuration is teilauto
Mitteldeutschland (`118`); to use another operator, look up its id and save it:

```bash
teilauto providers list                    # login-eligible operators (no login needed)
teilauto config set api.prov_id 19         # e.g. teilAuto Neckar-Alb (Tübingen)
teilauto auth login                        # log in against that operator
```

Three things to know. The login is your account email or customer number
(Kundennummer); regional operators commonly use the Kundennummer. After
changing `api.prov_id` (or `api.key`) you need a fresh `teilauto auth login`,
since the session token belongs to the operator it was issued for. The app key
follows `api.prov_id`: other operators use the Carsharing Deutschland app key,
which allows their login but does not show teilauto's free-floating
CityFlitzers, so keep `118` for CityFlitzers.

## JSON output & scripting

Every data-producing command takes `--json` for machine-readable output.

```bash
teilauto cars list --available --json | jq -r '.[].car.name'
teilauto auth status --json | jq .expiry
```

Exit codes are stable and meant for scripting:

| Code | Meaning |
| --- | --- |
| `0` | Success. |
| `1` | Generic error (config problem, API error, aborted confirmation, unclear booking outcome, another autobook running). |
| `2` | Usage error, or no matching car found (`autobook` deadline reached). |
| `3` | Authentication required — not logged in or token expired. |
| `4` | Requested resource not found (e.g. unknown booking id). |

## How it works / API notes

teilauto-cli talks to the Cantamen `casirest/v3` backend at
`https://de1.cantamen.de` — the same multi-tenant API behind the official
`buchen.teilauto.net` booking site and the teilAuto / Carsharing Deutschland
Android apps, reverse-engineered from their traffic and app bundles. Every
request carries a public `x-api-key` that identifies the *app*, not a user, so
it's not treated as a secret here. The key decides what the backend shows and
who may log in: the `buchen.teilauto.net` key shows CityFlitzers but allows
login only for operator `118`; the Carsharing Deutschland app key allows login
for every teilauto region and most other German Cantamen-based operators but
hides CityFlitzers. The CLI picks the first for `118` and the second for any
other `api.prov_id` (override with the `api.key` config). Member actions (login, creating/cancelling bookings) use a
session token from `POST /tokens`, scoped to the operator selected via
`api.prov_id`. None of this is an official, documented, or supported API — see
Responsible use below.

## Responsible use

This is an **unofficial** client built by reverse-engineering the public
booking website; it is not affiliated with or endorsed by teilauto or
Cantamen. A few ground rules:

- Built for personal use on your own account, not for scraping at scale.
- Poll gently — the default interval is 120 seconds; don't turn it down
  aggressively across multiple instances.
- `autobook` and `bookings create` spend real money on your real account the
  moment a match is found. Read the confirmation prompt.
- The underlying endpoints are undocumented and can change or break without
  notice — there's no SLA here.

## Future extensions

Not implemented, but reasonable next steps: systemd/launchd service unit
helpers for running `watch`/`autobook` as a background service, geocoding
(address → coordinates, so you don't have to look up lat/lng by hand), and
quiet hours (suppress notifications overnight).

## Development

```bash
git clone https://github.com/maxboettinger/teilauto-cli
cd teilauto-cli
uv sync --dev
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Layout: `src/teilauto/api` (Cantamen client + models), `src/teilauto/cli`
(click commands, one module per command group), `src/teilauto/core`
(config, token storage, time parsing, geo), `src/teilauto/services`
(availability matching, notifiers, the poll loop), `src/teilauto/output`
(rendering — rich tables/panels and JSON).

Commits follow [Conventional Commits](https://www.conventionalcommits.org/).
Licensed under [MIT](LICENSE).
