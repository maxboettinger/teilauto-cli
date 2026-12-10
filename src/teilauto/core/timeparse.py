from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo

_HHMM = re.compile(r"(?:(today|tomorrow)\s+)?(\d{1,2}):(\d{2})")
_BARE_HHMM = re.compile(r"(\d{1,2}):(\d{2})")
_DURATION = re.compile(r"(?:(\d+)\s*h)?\s*(?:(\d+)\s*m(?:in)?)?")


def _zone_of(dt: datetime | None) -> tzinfo | None:
    """Return a real timezone database zone from `dt`, or None for naive / fixed offsets."""
    if dt is not None and dt.tzinfo is not None and not isinstance(dt.tzinfo, timezone):
        return dt.tzinfo
    return None


def _localize_naive(naive: datetime, tz: tzinfo | None, raw_text: str) -> datetime:
    """Attach `tz` (or system local timezone when `tz` is None), rejecting DST gaps & folds."""
    if tz is not None:
        dt0 = naive.replace(tzinfo=tz, fold=0)
        dt1 = naive.replace(tzinfo=tz, fold=1)
        rt0 = dt0.astimezone(timezone.utc).astimezone(tz)
        if rt0.replace(tzinfo=None) != naive:
            raise ValueError(f"Local time {raw_text!r} does not exist (skipped by DST transition).")
        if dt0.utcoffset() != dt1.utcoffset():
            raise ValueError(
                f"Local time {raw_text!r} is ambiguous (DST transition); "
                "specify an explicit UTC offset (e.g. +02:00 or +01:00)."
            )
        return dt0

    s0 = naive.replace(fold=0).astimezone()
    s1 = naive.replace(fold=1).astimezone()
    rt0 = s0.astimezone(timezone.utc).astimezone()
    if rt0.replace(tzinfo=None) != naive:
        raise ValueError(f"Local time {raw_text!r} does not exist (skipped by DST transition).")
    if s0.utcoffset() != s1.utcoffset():
        raise ValueError(
            f"Local time {raw_text!r} is ambiguous (DST transition); "
            "specify an explicit UTC offset (e.g. +02:00 or +01:00)."
        )
    return s0


def _hhmm_candidate(base: datetime, hh: int, mm: int, day: str | None) -> datetime:
    """Compute the naive HH:MM candidate relative to `base` (naive wall-clock)."""
    candidate = base.replace(hour=hh, minute=mm, second=0, microsecond=0, tzinfo=None)
    base_naive = base.replace(tzinfo=None)
    if day == "tomorrow" or (day is None and candidate <= base_naive - timedelta(minutes=1)):
        candidate += timedelta(days=1)
    return candidate


def add_duration(start: datetime, duration: timedelta) -> datetime:
    """Add an elapsed duration on the UTC timeline and convert back to local time."""
    utc_end = start.astimezone(timezone.utc) + duration
    if start.tzinfo is not None and not isinstance(start.tzinfo, timezone):
        return utc_end.astimezone(start.tzinfo)
    return utc_end.astimezone()


def parse_time(text: str, *, now: datetime | None = None) -> datetime:
    """Parse a user-supplied time into a tz-aware local datetime.

    Accepts: 'now', 'HH:MM', 'today HH:MM', 'tomorrow HH:MM', ISO-8601
    (a trailing 'Z'/'z' is accepted as shorthand for '+00:00').
    A bare 'HH:MM' more than a minute in the past means tomorrow.
    Rejects nonexistent (spring DST gap) and ambiguous (autumn DST fold)
    local times unless an explicit UTC offset is given.
    """
    explicit_now = now is not None
    tz = _zone_of(now)
    now = now if explicit_now else datetime.now().astimezone()
    stripped = text.strip()
    t = stripped.lower()
    if t == "now":
        return now
    m = _HHMM.fullmatch(t)
    if m:
        day, hh, mm = m.group(1), int(m.group(2)), int(m.group(3))
        if hh > 23 or mm > 59:
            raise ValueError(f"Cannot parse time: {text!r} (hour 0-23, minute 0-59)")
        base = (now if tz is not None else now.astimezone()) if explicit_now else datetime.now()
        candidate = _hhmm_candidate(base, hh, mm, day)
        return _localize_naive(candidate, tz, text)
    iso_text = stripped
    if iso_text.endswith(("Z", "z")):
        iso_text = iso_text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(iso_text)
    except ValueError:
        raise ValueError(
            f"Cannot parse time: {text!r}. Try 'now', '14:30', 'tomorrow 09:00' or ISO-8601."
        ) from None
    if dt.tzinfo is None:
        return _localize_naive(dt, tz, text)
    return dt


def parse_end_time(text: str, *, start: datetime, now: datetime | None = None) -> datetime:
    """Parse a window end time, resolving a bare 'HH:MM' relative to `start`.

    A bare 'HH:MM' (no 'today'/'tomorrow', no date) resolves on the same local
    date as `start`, rolling +1 day if that wall-clock time is not after `start`.
    """
    stripped = text.strip()
    m = _BARE_HHMM.fullmatch(stripped)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh > 23 or mm > 59:
            raise ValueError(f"Cannot parse time: {text!r} (hour 0-23, minute 0-59)")
        tz = _zone_of(now) or _zone_of(start)
        local_start = start.astimezone(tz) if tz is not None else start.astimezone()
        start_naive = local_start.replace(tzinfo=None)
        candidate = start_naive.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if candidate <= start_naive:
            candidate += timedelta(days=1)
        return _localize_naive(candidate, tz, text)
    return parse_time(text, now=now)


def parse_duration(text: str) -> timedelta:
    """Parse '30m', '2h', '1h30m', '45min' or a bare number of minutes."""
    t = text.strip().lower()
    if t.isdigit():
        delta = timedelta(minutes=int(t))
    else:
        m = _DURATION.fullmatch(t)
        if not m or (m.group(1) is None and m.group(2) is None):
            raise ValueError(f"Cannot parse duration: {text!r}. Try '30m', '2h' or '1h30m'.")
        delta = timedelta(hours=int(m.group(1) or 0), minutes=int(m.group(2) or 0))
    if delta <= timedelta(0):
        raise ValueError(f"Duration must be positive: {text!r}.")
    return delta
