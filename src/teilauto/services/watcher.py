from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone

from teilauto.api.errors import RateLimitedError, TransientApiError
from teilauto.services.availability import CarAvailability


@dataclass(frozen=True)
class AvailabilityPoll:
    cars: list[CarAvailability]
    checked_window: tuple[datetime, datetime]


@dataclass(frozen=True)
class WatchTick:
    nearby: int
    available: int
    new: tuple[CarAvailability, ...]
    retryable: tuple[CarAvailability, ...] = ()
    error: str | None = None
    checked_window: tuple[datetime, datetime] | None = None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def watch(
    fetch: Callable[[], list[CarAvailability] | AvailabilityPoll],
    *,
    interval: float,
    max_sleep: float = 1800.0,
    sleeper: Callable[[float], None] = time.sleep,
    deadline: datetime | None = None,
    clock: Callable[[], datetime] = _utc_now,
    minimum_sleep: Callable[[], float] | None = None,
) -> Iterator[WatchTick]:
    """Poll `fetch` until the deadline, yielding a tick per cycle.

    `new` contains cars that transitioned into availability since the last
    successful poll (the first tick reports everything available as new).
    Transient failures keep the previous seen-set and increase the polling
    delay. A rate limit may extend the sleep beyond max_sleep.
    """
    seen: set[str] = set()
    interval = max(1.0, interval)
    max_sleep = max(1.0, max_sleep)
    backoff = interval
    cutoff = deadline.astimezone(timezone.utc) if deadline is not None else None
    while True:
        if cutoff is not None and clock() >= cutoff:
            return
        retry_after = 0.0
        try:
            result = fetch()
        except (TransientApiError, RateLimitedError) as exc:
            backoff = min(backoff * 2, max_sleep)
            if isinstance(exc, RateLimitedError) and exc.retry_after is not None:
                retry_after = exc.retry_after
            yield WatchTick(nearby=0, available=0, new=(), error=str(exc))
        else:
            cars = result.cars if isinstance(result, AvailabilityPoll) else result
            checked_window = result.checked_window if isinstance(result, AvailabilityPoll) else None
            available = [ca for ca in cars if ca.available]
            current = {ca.car.id for ca in available}
            new = tuple(ca for ca in available if ca.car.id not in seen)
            seen = current
            backoff = interval
            yield WatchTick(
                nearby=len(cars),
                available=len(available),
                new=new,
                retryable=tuple(available),
                checked_window=checked_window,
            )
        sleep = max(backoff, retry_after, minimum_sleep() if minimum_sleep is not None else 0)
        if cutoff is not None:
            remaining = (cutoff - clock()).total_seconds()
            if remaining <= 0:
                return
            sleep = min(sleep, remaining)
        sleeper(sleep)
