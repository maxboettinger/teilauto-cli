# Noridoc: tests

Path: @/tests

### Overview

The pytest suite for the whole package: unit tests per module (client, models, config, tokenstore, timeparse, geo, availability, watcher, notifiers, JSON serialization) and CLI-level tests per command group driven through click's `CliRunner`. No test ever hits the live Cantamen API, the real OS keyring, or performs a real sleep.

### How it fits into the larger codebase

Tests import the public surfaces documented in @/src/teilauto: the `cli` group from @/src/teilauto/cli, `CantamenClient` from @/src/teilauto/api/client.py, and the core/services modules directly. HTTP is mocked with `respx` against `BASE_URL`, using recorded-API-shaped JSON under @/tests/fixtures (POIs, proposals, prices, bookings, live-shaped bookings, token, unavailabilities). CI (@/.github/workflows/ci.yml) runs the suite across three OSes and Python 3.10/3.12/3.14.

### Core Implementation

`conftest.py` provides the isolation machinery:

- `isolated_config` points `TEILAUTO_CONFIG_DIR` at a tmp dir, strips `TEILAUTO_TOKEN`/`TEILAUTO_TG_BOT_TOKEN`, and monkeypatches the `keyring` module inside @/src/teilauto/core/tokenstore.py with a `_NoKeyring` stub whose methods raise `NoKeyringError`. All secret storage in tests therefore exercises the `secrets.json` fallback, and `delete_secret` treats the missing keyring as nothing to delete rather than a failure.
- `logged_in` saves a `StoredToken` with a 2099 expiry, since expired tokens are now refused.
- `covering_proposals(proposals, request)` rewrites each fixture proposal's `timeRange` to the `start`/`end` the request asked for. This mirrors the live API, whose proposals cover the requested window; `find_cars` ignores proposals that do not cover it, so fixture proposals used as-is would make every car unavailable.
- Fixture loaders expose each JSON file in @/tests/fixtures as a pytest fixture.

CLI tests invoke `cli` (not `main()`) via `CliRunner` and assert on exit codes, stdout/stderr text, JSON schemas, and confirmation prompts. The endless loops are bounded without wall-clock time:

| Target | Technique |
| --- | --- |
| `watcher.watch()` unit tests | inject `sleeper` and `clock` fakes, `islice` the generator or pass a `deadline` |
| `watch` CLI | monkeypatch `teilauto.cli.watch.time.sleep` with a fake that raises a custom `Exception` subclass (not `KeyboardInterrupt`, which `CliRunner` does not catch), or expire the token mid-run |
| `autobook` CLI | the `clock` fixture replaces `teilauto.cli.autobook._now` and `time.sleep` with a fake clock that advances on sleep, so deadline, cutoff and window tests are deterministic |
| `CantamenClient` retries | `CantamenClient(sleeper=...)` records or skips the backoff sleeps |

### Things to Know

- Autobook has several pre-loop guard clauses (lock, criteria confirmation, existing-booking check, cutoff) that can short-circuit a test meant to reach the polling loop. `_mock_search` in `test_cli_autobook.py` mocks `GET /bookings` as an empty list for the existing-booking check; dry-run tests assert that no `GET /bookings` happens and that no `autobook.lock` is created in the isolated config dir.
- `test_cli_autobook.py` covers the money-safety paths: reconciliation outcomes after an ambiguous POST (found, cancelled, other window, failed or incomplete read), the 3-attempt cap, cutoff before poll and POST, booked window inside the checked window, `Retry-After`, token expiry mid-run, the lock, cars without coordinates, and JSON `status` values. `test_client.py` covers GET-only retries and the ambiguous-booking cases of `POST /bookings`.
- Autobook has no `--max-price` option and never calls `/prices`; tests assert that `--max-price` is rejected and that the JSON result has no `price` key.
- Time tests build `ZoneInfo` and fixed-offset `now` values to cover DST gaps, folds, `parse_end_time` rollover and `add_duration` across transitions.
- The bookings fixture is pinned to far-future dates so the `bookings list` past-filter tests do not depend on the real clock.
- `bookings.json` keeps the legacy flat shape; `bookings_live.json` and `unavailabilities.json` mirror the live responses (expanded `bookee`, nested `unavailabilityTimeRanges`) with made-up data.
- Usage-error assertions read `result.stderr` because click ≥ 8.2 prints usage errors there.
- `test_models.py` covers both `Price.from_api` shapes (live `priceIncl`/`code` and legacy `gross`/`currency`) and booking-id validation. `test_availability.py` covers case-insensitive car-type matching and window coverage.
- Since `main()` is bypassed in most CLI tests, tests asserting `TeilautoError` behavior check `result.exception` / exit codes from click; `test_cli_root.py` calls `main()` directly for the rendered-error, escaping and control-character paths.

Created and maintained by Nori.
