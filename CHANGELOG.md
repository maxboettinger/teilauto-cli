# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- API responses containing `NaN` or `Infinity` now report invalid JSON
  instead of crashing when a command prints `--json` output.

## [0.2.0] - 2026-12-14

### Fixed

- Booking requests are never retried. A timed-out or failed `POST /bookings`
  could book a car twice, and autobook then booked a second car. An unclear
  outcome now raises a dedicated error; autobook checks your bookings before
  doing anything else and stops when it cannot tell.
- `autobook` no longer books after `--deadline` or `--until`: sleeps end at
  the cutoff and every booking request checks it first.
- `autobook` books inside the window it checked, tries each car at most 3
  times, closest first, and skips cars without coordinates.
- Rate limits honour `Retry-After`; permanent API errors stop polling instead
  of retrying forever; read retries back off.
- Unusable API responses (non-JSON, wrong shape, booking without id) raise a
  clear error instead of a traceback or a fake booking id.
- Expired session tokens are detected: `auth status` exits 3, member commands
  refuse them, read-only commands no longer send them.
- A bare `--until HH:MM` resolves on the day of `--from`; durations are added
  on the UTC timeline; nonexistent and ambiguous DST times are rejected;
  confirmation panels show dates and UTC offsets.
- `config set` parses values by key type: `notify.channels ""` disables
  notifications, string keys such as `notify.ntfy.topic 1e5` stay verbatim,
  unknown channels are rejected. Config values are range-checked on load.
- Untrusted text (API errors, addresses) can no longer crash output through
  Rich markup.
- `auth logout` reports a failed keyring delete and a still-set
  `TEILAUTO_TOKEN`; a corrupt `secrets.json` gives a clear error and logout
  can reset it.
- `auth login` reports a wrong password as "Invalid login or password".
- `bookings list` no longer crashes on timestamps without an offset.
- Future local times use the system zone's offset for that date: in winter,
  `--from 2027-07-01T10:00` booked 11:00 local summer time.
- Long `watch` and `autobook` runs stop with a notification when the token
  expires mid-run instead of sending an expired token.
- `auth logout` no longer reports success when the keyring refused or the
  user cancelled the delete.
- The Telegram bot token is redacted from HTTP logs, and login errors never
  echo the response body.
- Old config files with numeric `prov_id` or `chat_id` load again;
  `config list --json` never prints `NaN`.
- Terminal control characters from API text are stripped before output.
- Telegram batches longer than 4096 characters are split; notifiers treat
  redirects as failures; `autobook` closes its notifier connections.
- A booking POST that answers 404 exits 4.
- Car-type filtering now matches case-insensitively: the live API reports the
  free-floating type as `cityflitzer`, not `cityFlitzer`, which made
  `cars list` and `autobook` match zero cars.
- Price parsing now understands the live `/prices` schema
  (`priceItems[].priceIncl.amount` + `code`); the legacy `gross`/`currency`
  shape remains as a fallback. Previously every price came back "unknown".
- `cars show` now lists blocked time ranges: the live `/unavailabilities`
  response nests them in `unavailabilityTimeRanges`, so none were shown before.
- `bookings list`/`show` now show the car and a state instead of "—": bookings
  are fetched with `expand=bookee` (car id from `actualBookeeId`), and the state
  falls back to `CANCELLED` or `billingState`.

### Added

- `teilauto providers list`: the operators you can log in to (id, abbrev,
  name), with the configured `api.prov_id` marked. It asks only for
  `action=CUSTOMER_LOGIN` operators, because picking a bookable but not
  login-eligible operator makes login impossible.
- Other operators: with `api.prov_id` set to anything but `118`, requests use
  the "Carsharing Deutschland" app key, which allows login for 53 operators,
  including every teilauto region. Operator `118` keeps the website key,
  because the backend hides CityFlitzers from the other key.
- Config key `api.key` (env: `TEILAUTO_API_KEY`) overrides the app-level
  `x-api-key`.
- `teilauto bills list` and `bills download`: bill summaries with the
  accumulated total per currency, a `--year` filter, and download of the
  itemized bill PDF (`billDocument`, inline base64 or a reference URL).
- `autobook --allow-existing`. Without it, autobook refuses to start while you
  have an upcoming booking, and a lock allows one autobook per machine.
- `bookings cancel --json`; `cancel` shows the booking before confirming.
- `config set notify.telegram.bot_token` without a value prompts with hidden
  input, so the token stays out of shell history.

### Changed

- `auth login` prompts for "Email or customer number", because regional
  operators often use the customer number (Kundennummer) as the login.
- Input validation: `--interval` and `defaults.interval_sec` are at least
  15 s; coordinates, radius, fuel, window and durations are range-checked.
- `autobook` prints its result before sending notifications and notifies
  when the login expires mid-run.
- `watch` sends one notification per poll for all new cars and honours `-q`.
- `bookings create` labels the CityFlitzer quote "estimate (48 h cap)".
- `cars list` shows `✓` for available cars instead of `✓ now`.
- `autobook --for` is now optional and defaults to `1h`. CityFlitzer bills
  actual usage (first started hour in full, then 15-minute steps, plus
  kilometers) and the backend rewrites the booking end to the real trip end,
  so the window is a formality that only affects the availability check.

### Removed

- `autobook --max-price` and the per-candidate price lookup. The API prices
  CityFlitzer bookings as a fixed 48-hour worst case regardless of the
  requested window, and all CityFlitzers share one tariff, so a price cap
  could never distinguish candidates. The autobook `--json` result no longer
  contains a `price` field.

## [0.1.0] - 2026-07-12

Initial public release.

### Added

- `teilauto auth` — `login`, `logout`, `status`: session-token authentication
  against the Cantamen `casirest/v3` API, token valid ~90 days.
- `teilauto cars` — `list`, `show`: find nearby cars with distance, fuel,
  and live bookability; inspect a single car's blocked time ranges.
- `teilauto price`: quote the cost of booking a car for a given time window.
- `teilauto bookings` — `list`, `show`, `create`, `cancel`: full booking
  lifecycle, with a confirmation prompt before anything that costs money.
- `teilauto watch`: poll for newly available cars near you and notify —
  never books on its own.
- `teilauto autobook`: poll and book the first matching car the instant it's
  available, with safety rails (`--dry-run`, `--max-price` that fails closed
  on unknown price, `--deadline`/`--until`, a criteria confirmation, and a
  3-attempt retry cap per car if a booking is lost to another member).
- `teilauto notify test`: send a test message through every configured
  notification channel.
- `teilauto config` — `list`, `get`, `set`, `unset`, `path`: TOML-backed
  configuration with `TEILAUTO_*` environment variable overrides for every key.
- Telegram and ntfy.sh notification channels, selectable via `notify.channels`.
- `--json` output on every data-producing command, for scripting with `jq`.
- Stable, documented exit codes (0 ok, 1 error, 2 usage/no-match, 3 auth
  required, 4 not found).
- Secret storage via the OS keyring, falling back to a chmod-600
  `secrets.json`, with environment-variable overrides taking precedence over
  both; account passwords are never persisted.
- CI across Linux/macOS/Windows and Python 3.10–3.14 (lint, format check,
  tests), plus a tag-triggered PyPI release workflow.
- 140-test suite covering the API client, CLI commands, config, token
  storage, time parsing, geo, and notification services.
