# Noridoc: cli

Path: @/src/teilauto/cli

### Overview

The rich-click command layer: one module per command group (`auth`, `cars`, `price`, `bookings`, `watch`, `autobook`, `config`, `notify`), the root group + `main()` entry point in `__init__.py`, and shared option types and decorators in `options.py`. This layer owns all printing and all exit-code decisions; it never touches httpx directly (that is @/src/teilauto/api's job).

### How it fits into the larger codebase

`pyproject.toml` maps the `teilauto` script to `teilauto.cli:main`. The root group builds an `AppContext` as `ctx.obj` with both `token` and `settings` as lazily loaded, cached properties. The root `cli()` callback does not call `load_settings()` (@/src/teilauto/core/config.py) itself; it only runs the first time a command reads `app.settings`, so `config get/set/unset`, `auth logout`, and `--version` work even against a broken `config.toml`. Commands get clients via `app.client()` (token-bearing only while the token is unexpired, so read-only commands never send an expired token) or `app.require_auth_client()` (raises `AuthRequiredError` when logged out or expired). Business logic is delegated to @/src/teilauto/services; rendering to @/src/teilauto/output.

```
main() ── error mapping ──> exit code
  └─ cli (root group, builds AppContext)
       ├─ auth / cars / price / bookings / config / notify   (one-shot commands)
       └─ watch / autobook  ──> services.watcher.watch(fetch) loop
                                    └─ fetch() = services.availability.find_cars(client, ...)
```

### Core Implementation

**Error handling / exit codes** (`__init__.py`): `main()` runs the group with `standalone_mode=False` so exceptions reach it, then maps: `click.exceptions.Exit` to its code (rich-click can swallow `ctx.exit()` return paths, so both the exception and an integer return value `rv` are honored); `Abort` caused by `KeyboardInterrupt` to 130 with "Stopped.", other aborts (declined confirmation) to 1; `ClickException` (usage errors) self-rendered, exit 2; `TeilautoError` to red message + dim hint on stderr, both passed through `sanitize_text` and `rich.markup.escape`, exit per the hierarchy in @/src/teilauto/api/errors.py; bare `KeyboardInterrupt` to 130.

**Shared options** (`options.py`): validated click types shared by every command: `LATITUDE`/`LONGITUDE`/`FUEL_PERCENT` (`FiniteFloatRange`, which also rejects NaN and inf), `RADIUS_M`, `WINDOW_MIN`, and `INTERVAL_SEC` (minimum `MIN_INTERVAL_SEC` from @/src/teilauto/core/config.py). `location_options`, `window_options` (`--from` default `now`, `--for` XOR `--until`), `json_option`. `resolve_window` parses `--from` with `parse_time`, a bare `--until HH:MM` with `parse_end_time` (relative to `--from`), adds durations with `add_duration`, maps `ValueError`/`OverflowError` to `BadParameter`, and calls `validate_window_seconds`, which requires end after start at whole-UTC-second precision.

**Command modules**:

- `auth.py`: `login` prompts email or customer number + hidden password, POSTs `/tokens` with `api.prov_id` and `api.key`, stores only the token; a 401 becomes "Invalid login or password." `status` reports `expired` and exits 3 when logged out or expired (after printing JSON in `--json` mode). `logout` lets a keyring delete failure surface as `ConfigError` and warns when `TEILAUTO_TOKEN` still provides a token.
- `cars.py`: `list` = one `find_cars` call, `show` = bookee detail + unavailabilities.
- `price.py`: panel with offset-bearing times; suggests login when no price came back and the token is missing or expired.
- `bookings.py`: `list` filters past bookings client-side unless `--all` (an offset-less end counts as UTC). `create` requires `--yes` with `--json`; without `--json` it shows a confirmation panel with car, offset-bearing times and an "estimate" line ("estimate (48 h cap)" for CityFlitzers), and skips the car and price lookup entirely in JSON mode. When `--from now` and a prompt was shown, start (and a `--for` end) is recomputed after confirmation so the booking does not start in the past. `cancel` fetches and shows the booking before confirming; `--json` requires `--yes` and prints `{"id", "cancelled": true}`.
- `bills.py`: `list` shows bill summaries (newest first, `--year` filters client-side) with a per-currency total. `download` re-lists with `expand=billDocument` and writes the PDF. Without `--out`, the API file name is cut to its last path segment, so a name like `../x.pdf` lands in the current directory.
- `config_cmd.py`: validates keys against `KNOWN_KEYS` plus `SECRET_KEYS` (routes `notify.telegram.bot_token` to the keyring). `set` parses the text with `parse_value_for_key()` and checks it with `validate_value()` from @/src/teilauto/core/config.py before writing TOML; a secret key without a value prompts with hidden input. `get` on a secret only reports `(set)`/`(not set)`. `list` shows `effective_config()`.
- `notify_cmd.py`: `notify test` fan-out with per-channel status, closes notifiers, exit 1 if any failed.
- `watch.py`: notify-only loop. One notification per tick lists every new car; `-q` suppresses the banner and per-tick lines. Each `fetch()` refuses a token that expired mid-run with `AuthRequiredError`; `watch` then sends a "teilauto watch stopped" notification and re-raises. Notifier clients are closed in `finally`.
- `autobook.py`: see below.

**Autobook money-safety rails** (`autobook.py`):

```
parse --for/--until/--deadline ──> cutoff = min(deadline, until)
  │
  ├─ lock config_dir()/autobook.lock (not in --dry-run)
  ├─ criteria panel + confirm (--yes skips; --json requires --yes)
  ├─ GET /bookings: refuse an upcoming booking unless --allow-existing (not in --dry-run)
  └─ watch(fetch, deadline=cutoff, minimum_sleep=Retry-After)
        fetch: check token expiry, window = [now, now+duration or until], whole seconds
        per car (closest first, max 3 failed attempts each):
          cutoff passed or window empty? wait for next poll   token expired? stop
          POST /bookings once
            ok ─────────────> print result, then notify, exit 0
            ApiError ───────> count attempt, next car
            RateLimited ────> wait Retry-After, next poll
            Ambiguous ──────> GET /bookings reconcile
                               found ──────────> booked
                               confirmed absent > counts as failed attempt
                               check failed ───> stop, notify, exit 1, JSON "unknown"
```

- `--for`/`--until` are mutually exclusive and optional; `--for` defaults to `DEFAULT_DURATION` ("1h"). `--until` is parsed once, truncated to whole seconds, and doubles as a cutoff.
- The lock uses `fcntl.flock` (POSIX) or `msvcrt.locking` (Windows) non-blocking; a held lock raises "Another autobook is already running". The file is kept so all runs open the same one.
- `fetch()` returns an `AvailabilityPoll` carrying the checked window. The POST uses `start = max(now, checked_start)` and the checked end, so the booked window always lies inside the window `/bookingproposals` confirmed. `find_cars` runs with `require_coordinates=True`, so cars without coordinates are skipped.
- `_create_or_reconcile()` handles `AmbiguousBookingError`: `_reconcile_booking()` looks for a non-cancelled booking for that car overlapping the window. A match is returned as the booking; no match raises `ApiError`, which counts as a failed attempt; an overlapping booking for another car, a booking without parseable times, or a failed GET re-raises the original `AmbiguousBookingError`, which stops autobook.
- JSON mode prints exactly one document `{status, car, booking}` with `status` one of `booked`, `dry_run`, `no_match` (exit 2), `unknown` (ambiguous booking, exit 1) or `error` (no successful poll before the cutoff, exit 1). The result is printed before any notification is sent.
- `--dry-run` skips the lock, the existing-booking check, login and the POST, and sends a "would have booked" notification.
- An `AuthRequiredError` anywhere in the run sends "Autobook stopped: login expired" and exits 3.

There is deliberately no `--max-price` and no per-candidate `/prices` lookup: CityFlitzer's `/prices` quotes a fixed 48h worst case regardless of the requested window (see @/src/teilauto/api/docs.md), and all CityFlitzers share one tariff. The `--for`/`--until` window only affects the availability check, since CityFlitzer billing follows actual usage and the backend rewrites the booking's end time when the trip finishes.

### Things to Know

- Subcommand modules are imported *after* the root group is defined at the bottom of `__init__.py` (with `noqa: E402`) to avoid circular imports, then registered with `add_command`.
- `AppContext.token` and `AppContext.settings` are lazy, cached properties; `TEILAUTO_TOKEN` env makes `token` non-None without any stored login. Only commands that read `app.settings` (e.g. `cars list`, `bookings create`, `autobook`, `watch`, `auth login` for `prov_id`) surface a `ConfigError` from a broken config.
- Untrusted text (API error strings, addresses, car names, booking ids, notifier errors) is passed through `sanitize_text` and `escape` before it reaches a Rich markup string; autobook wraps this as `_safe()`.
- Every `send_all()` result is printed to stderr as `notify failed: ...`, including in `--json` mode.
- A cutoff already past at start means no poll runs, which ends as `error` (exit 1), not `no_match`. `no_match` (exit 2) needs at least one successful poll.
- Autobook's `_now()` and `time.sleep` are module-level seams that the tests replace with a fake clock.
- Both `KeyboardInterrupt` mappings exist because click wraps Ctrl-C in `Abort` inside prompts but lets it propagate bare inside the poll loops.

Created and maintained by Nori.
