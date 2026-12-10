from __future__ import annotations

import os
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from teilauto.core.timeparse import parse_duration, parse_end_time, parse_time

NOW = datetime(2026, 7, 12, 15, 0, tzinfo=ZoneInfo("Europe/Berlin"))


@contextmanager
def _system_tz(name: str):
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset not available on this platform")
    old = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()


def test_now():
    assert parse_time("now", now=NOW) == NOW


def test_hhmm_future_today():
    assert parse_time("16:30", now=NOW) == NOW.replace(hour=16, minute=30)


def test_hhmm_past_rolls_to_tomorrow():
    assert parse_time("09:00", now=NOW) == NOW.replace(hour=9, minute=0) + timedelta(days=1)


def test_today_prefix_stays_today_even_if_past():
    assert parse_time("today 09:00", now=NOW) == NOW.replace(hour=9, minute=0)


def test_tomorrow():
    expected = NOW.replace(hour=8, minute=15) + timedelta(days=1)
    assert parse_time("tomorrow 08:15", now=NOW) == expected


def test_iso_naive_gets_local_tz():
    dt = parse_time("2026-08-01 10:00", now=NOW)
    assert dt == datetime(2026, 8, 1, 10, 0, tzinfo=NOW.tzinfo)


def test_iso_with_tz_preserved():
    dt = parse_time("2026-08-01T10:00:00+00:00", now=NOW)
    assert dt.utcoffset() == timedelta(0)


def test_bad_time_raises():
    with pytest.raises(ValueError, match="Cannot parse time"):
        parse_time("banana", now=NOW)


def test_z_suffix_parses_as_utc():
    dt = parse_time("2026-08-01T10:00:00Z", now=NOW)
    assert dt.utcoffset() == timedelta(0)


def test_naive_iso_in_other_dst_season_gets_correct_offset():
    berlin_summer = datetime(2026, 7, 12, 15, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    dt = parse_time("2026-12-15 10:00", now=berlin_summer)
    assert dt.utcoffset() == timedelta(hours=1)  # CET in December, not CEST


def test_tomorrow_across_dst_end_gets_correct_offset():
    # DST ends 2026-10-25 in Europe/Berlin
    now = datetime(2026, 10, 24, 15, 0, tzinfo=ZoneInfo("Europe/Berlin"))
    dt = parse_time("tomorrow 15:00", now=now)
    assert dt.utcoffset() == timedelta(hours=1)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("30m", timedelta(minutes=30)),
        ("2h", timedelta(hours=2)),
        ("1h30m", timedelta(hours=1, minutes=30)),
        ("90", timedelta(minutes=90)),
        ("45min", timedelta(minutes=45)),
    ],
)
def test_durations(text, expected):
    assert parse_duration(text) == expected


def test_bad_duration_raises():
    with pytest.raises(ValueError, match="Cannot parse duration"):
        parse_duration("soon")


@pytest.mark.parametrize("bad", ["0", "0m", "0h", "0h0m", "-5m", "-10"])
def test_zero_or_negative_duration_rejected(bad):
    with pytest.raises(ValueError):
        parse_duration(bad)


def test_nonexistent_spring_dst_time_rejected():
    berlin = ZoneInfo("Europe/Berlin")
    now = datetime(2027, 3, 28, 1, 0, tzinfo=berlin)
    with pytest.raises(ValueError, match="does not exist"):
        parse_time("2027-03-28T02:30", now=now)
    with pytest.raises(ValueError, match="does not exist"):
        parse_time("02:30", now=now)


def test_ambiguous_autumn_dst_time_rejected_without_offset():
    berlin = ZoneInfo("Europe/Berlin")
    now = datetime(2027, 10, 31, 0, 30, tzinfo=berlin)
    with pytest.raises(ValueError, match="ambiguous"):
        parse_time("2027-10-31T02:30", now=now)
    with pytest.raises(ValueError, match="ambiguous"):
        parse_time("02:30", now=now)

    # Explicit UTC offsets are accepted
    first = parse_time("2027-10-31T02:30+02:00", now=now)
    second = parse_time("2027-10-31T02:30+01:00", now=now)
    assert first.utcoffset() == timedelta(hours=2)
    assert second.utcoffset() == timedelta(hours=1)
    assert (second - first) == timedelta(hours=1)


def test_add_duration_on_utc_timeline_across_dst():
    from teilauto.core.timeparse import add_duration

    berlin = ZoneInfo("Europe/Berlin")
    # Spring forward: 2027-03-28 02:00 -> 03:00 in Europe/Berlin
    start_spring = datetime(2027, 3, 28, 1, 30, tzinfo=berlin)
    end_spring = add_duration(start_spring, timedelta(hours=2))
    assert (end_spring.astimezone(timezone.utc) - start_spring.astimezone(timezone.utc)) == (
        timedelta(hours=2)
    )
    assert end_spring.hour == 4 and end_spring.minute == 30
    assert end_spring.utcoffset() == timedelta(hours=2)

    # Fall back: 2027-10-31 03:00 -> 02:00 in Europe/Berlin
    start_autumn = datetime(2027, 10, 31, 1, 30, tzinfo=berlin)
    end_autumn = add_duration(start_autumn, timedelta(hours=2))
    assert (end_autumn.astimezone(timezone.utc) - start_autumn.astimezone(timezone.utc)) == (
        timedelta(hours=2)
    )
    assert end_autumn.hour == 2 and end_autumn.minute == 30
    assert end_autumn.utcoffset() == timedelta(hours=1)


def test_fixed_offset_now_uses_system_zone_for_future_dst_and_gaps():
    with _system_tz("Europe/Berlin"):
        # Mimics datetime.now().astimezone() in Berlin winter (fixed +01:00 offset)
        winter_now = datetime(2027, 1, 15, 10, 0, tzinfo=timezone(timedelta(hours=1)))
        summer = parse_time("2027-07-01T10:00", now=winter_now)
        assert summer.utcoffset() == timedelta(hours=2)
        assert summer.astimezone(timezone.utc) == datetime(2027, 7, 1, 8, 0, tzinfo=timezone.utc)

        summer_end = parse_end_time("12:00", start=summer, now=winter_now)
        assert summer_end.utcoffset() == timedelta(hours=2)
        assert summer_end.astimezone(timezone.utc) == datetime(
            2027, 7, 1, 10, 0, tzinfo=timezone.utc
        )

        with pytest.raises(ValueError, match="does not exist"):
            parse_time("2027-03-28T02:30", now=winter_now)
        with pytest.raises(ValueError, match="ambiguous"):
            parse_time("2027-10-31T02:30", now=winter_now)
