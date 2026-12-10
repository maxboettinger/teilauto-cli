# Noridoc: services

Path: @/src/teilauto/services

### Overview

The business-logic layer: `availability.py` answers "which cars near a point are bookable for a window", `watcher.py` turns any such fetch into a deadline-aware, transition-detecting poll loop, and @/src/teilauto/services/notify delivers push notifications. A hard layering rule applies here: **services never print**. They return data (or yield ticks / return error strings) and leave all terminal output to @/src/teilauto/cli.

### How it fits into the larger codebase

Sits between @/src/teilauto/api (whose `CantamenClient`, models and error classes it consumes) and @/src/teilauto/cli (which supplies the client, calls `find_cars`, and iterates `watch()` ticks). `cars list` calls `find_cars` once; `watch` and `autobook` wrap it in a closure and feed it to the `watch()` generator. Only autobook passes a `deadline`, a fake-able `clock`, and a `minimum_sleep` callback, and only autobook returns an `AvailabilityPoll` so the tick carries the window it checked. Distance filtering uses `haversine_m` from @/src/teilauto/core/geo.py.

### Core Implementation

**availability.py**: `find_cars()` merges two API calls: `/pointsofinterest` (car metadata) and `/bookingproposals` (the availability oracle). A car counts as available only when its proposal's `timeRange` covers the whole requested window at whole-second precision (`free_from <= start < end <= free_until`, parsed with `parse_api_time`); a proposal with a missing or partial range does not make the car available. The live API returns ranges that cover the requested window rounded to the 15-minute grid. It then filters by car type (default `cityFlitzer`, compared case-insensitively, since the live API sends `cityflitzer`), minimum fuel (unknown fuel counts as 0%), and recomputed haversine distance (cars beyond `radius_m` are dropped). Cars without coordinates are kept with `distance_m=None` and sorted last, unless `require_coordinates=True` (autobook) drops them. Result: `CarAvailability(car, distance_m, available, free_from)` sorted closest first. `describe()` renders a one-line plain-text summary used in notifications and logs.

**watcher.py**: `watch(fetch, interval, max_sleep=1800, sleeper=time.sleep, deadline=None, clock=..., minimum_sleep=None)` is a generator yielding one `WatchTick` per poll cycle. Each tick carries counts, `new` (cars that transitioned into availability since the last successful poll; the first tick reports everything available as new), `retryable` (the full currently-available set in `find_cars` order, closest first), `error`, and `checked_window` (from an `AvailabilityPoll`, else `None`).

```
loop:
  clock() >= deadline? ─────────────> return
  fetch()
    TransientApiError / RateLimitedError ─> error tick, backoff doubles (cap max_sleep)
    any other exception ─────────────────> propagates, loop ends
    success ─────────────────────────────> data tick, backoff resets to interval
  sleep = max(backoff, Retry-After, minimum_sleep())
  sleep >= time left to deadline? ──> return
  sleeper(sleep)
```

### Things to Know

- Only `TransientApiError` (a GET that failed after its retries) and `RateLimitedError` are treated as transient. Permanent errors (4xx `ApiError`, `AuthRequiredError`, `ConfigError`, shape errors) end the loop, so an expired token or a broken config stops `watch`/`autobook` instead of retrying forever.
- The watcher returns instead of sleeping into the cutoff, so autobook never wakes up after `--deadline`/`--until` to poll or book. A rate limit's `Retry-After` may extend a sleep beyond `max_sleep`. `interval` and `max_sleep` are floored at 1 s.
- **Seen-set survives failed polls**: on an error tick `seen` is not cleared, so cars that were already known-available are not re-reported as `new` after an outage. `seen` is replaced only on successful polls, so a car that disappears and reappears is reported again.
- The `sleeper` and `clock` parameters exist for tests (@/tests/test_watcher.py injects fakes, so no test ever sleeps).
- `WatchTick.retryable` looks redundant with `new` but is not: autobook uses it to retry cars whose booking POST failed on a previous tick (they are no longer "new" but still available). See @/src/teilauto/cli/autobook.py.
- State is in-memory only; a restarted watcher re-notifies everything (a documented non-goal to persist it).

Created and maintained by Nori.
