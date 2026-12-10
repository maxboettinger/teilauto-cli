from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import islice

import pytest

from teilauto.api.errors import (
    ApiError,
    AuthRequiredError,
    ConfigError,
    NotFoundError,
    RateLimitedError,
    TransientApiError,
)
from teilauto.api.models import Car
from teilauto.services.availability import CarAvailability
from teilauto.services.watcher import watch


def _car(car_id: str, available: bool = True) -> CarAvailability:
    return CarAvailability(
        car=Car(
            id=car_id,
            name=f"Car {car_id}",
            plate=None,
            fuel=50,
            car_type="cityFlitzer",
            lat=None,
            lng=None,
            address=None,
        ),
        distance_m=100,
        available=available,
        free_from=None,
    )


def test_first_tick_reports_available_as_new():
    fetch_results = iter([[_car("1"), _car("2", available=False)]])
    ticks = list(islice(watch(lambda: next(fetch_results), interval=1, sleeper=lambda s: None), 1))
    assert ticks[0].nearby == 2
    assert ticks[0].available == 1
    assert [ca.car.id for ca in ticks[0].new] == ["1"]


def test_only_transitions_are_new():
    results = iter([[_car("1")], [_car("1"), _car("2")], [_car("1"), _car("2")]])
    gen = watch(lambda: next(results), interval=1, sleeper=lambda s: None)
    t1, t2, t3 = islice(gen, 3)
    assert [ca.car.id for ca in t1.new] == ["1"]
    assert [ca.car.id for ca in t2.new] == ["2"]
    assert t3.new == ()


def test_disappear_and_reappear_is_new_again():
    results = iter([[_car("1")], [], [_car("1")]])
    gen = watch(lambda: next(results), interval=1, sleeper=lambda s: None)
    t1, t2, t3 = islice(gen, 3)
    assert len(t1.new) == 1
    assert t2.new == ()
    assert len(t3.new) == 1


def test_backoff_doubles_and_resets():
    sleeps: list[float] = []
    calls = {"n": 0}

    def fetch():
        calls["n"] += 1
        if calls["n"] in (2, 3):
            raise TransientApiError("api down")
        return [_car("1")]

    gen = watch(fetch, interval=10, max_sleep=25, sleeper=sleeps.append)
    ticks = list(islice(gen, 6))
    assert ticks[1].error == "api down"
    assert ticks[2].error == "api down"
    assert ticks[3].error is None
    assert sleeps == [10, 20, 25, 10, 10]


def test_fatal_auth_error_is_not_swallowed():
    def fetch():
        raise AuthRequiredError()

    gen = watch(fetch, interval=1, sleeper=lambda s: None)
    with pytest.raises(AuthRequiredError):
        next(gen)


def test_error_keeps_seen_set():
    results = iter([[_car("1")], TransientApiError("x"), [_car("1")]])

    def fetch():
        item = next(results)
        if isinstance(item, Exception):
            raise item
        return item

    gen = watch(fetch, interval=1, sleeper=lambda s: None)
    t1, t2, t3 = islice(gen, 3)
    assert len(t1.new) == 1
    assert t2.error == "x"
    assert t3.new == ()  # car "1" was already known before the outage


@pytest.mark.parametrize(
    "error", [NotFoundError("missing"), ApiError("forbidden"), ConfigError("x")]
)
def test_watch_propagates_permanent_poll_errors(error):
    def fetch():
        raise error

    iterator = watch(fetch, interval=15, sleeper=lambda _: None)
    with pytest.raises(type(error)):
        next(iterator)


def test_watch_never_sleeps_below_one_second_during_polling():
    sleeps = []
    ticks = watch(lambda: [], interval=0, sleeper=sleeps.append)
    list(islice(ticks, 3))
    assert sleeps == [1, 1]


@pytest.mark.parametrize("remaining", [42, 60])
def test_watch_does_not_sleep_when_rate_limit_reaches_deadline(remaining):
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    deadline = now + timedelta(seconds=remaining)
    sleeps = []
    calls = []

    def advance(seconds):
        nonlocal now
        sleeps.append(seconds)
        now += timedelta(seconds=seconds)

    def fetch():
        calls.append(now)
        raise RateLimitedError("rate limited", retry_after=60)

    ticks = list(watch(fetch, interval=15, sleeper=advance, deadline=deadline, clock=lambda: now))
    assert len(ticks) == 1
    assert ticks[0].error == "rate limited"
    assert sleeps == []
    assert len(calls) == 1


def test_watch_does_not_sleep_when_interval_reaches_deadline():
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    sleeps = []
    ticks = watch(
        lambda: [],
        interval=15,
        sleeper=sleeps.append,
        deadline=now + timedelta(seconds=15),
        clock=lambda: now,
    )
    assert len(list(islice(ticks, 2))) == 1
    assert sleeps == []


def test_watch_skips_first_poll_after_deadline():
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)

    def unreachable():
        pytest.fail("poll after deadline")

    assert list(watch(unreachable, interval=15, deadline=now, clock=lambda: now)) == []


def test_watch_honors_larger_backoff_when_retry_after_is_shorter():
    sleeps = []

    def fetch():
        raise RateLimitedError("rate limited", retry_after=2)

    list(islice(watch(fetch, interval=15, sleeper=sleeps.append), 2))
    assert sleeps == [30]


def test_watch_tick_carries_the_checked_window():
    from teilauto.services.watcher import AvailabilityPoll

    start = datetime(2026, 12, 10, tzinfo=timezone.utc)
    end = start + timedelta(hours=1)
    tick = next(watch(lambda: AvailabilityPoll([_car("1")], (start, end)), interval=15))
    assert tick.checked_window == (start, end)
    assert tick.retryable == tick.new


def test_watch_does_not_sleep_for_subsecond_time_left():
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    deadline = now + timedelta(milliseconds=500)
    sleeps = []
    ticks = watch(
        lambda: [], interval=15, sleeper=sleeps.append, deadline=deadline, clock=lambda: now
    )
    assert len(list(islice(ticks, 2))) == 1
    assert sleeps == []
