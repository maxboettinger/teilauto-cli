from __future__ import annotations

import math
from datetime import datetime, timezone

import rich_click as click

from teilauto.core.config import MIN_INTERVAL_SEC, Settings
from teilauto.core.timeparse import add_duration, parse_duration, parse_end_time, parse_time


class FiniteFloatRange(click.FloatRange):
    """FloatRange that also rejects nan and inf (FloatRange lets nan through)."""

    def convert(self, value, param, ctx):
        rv = super().convert(value, param, ctx)
        if not math.isfinite(rv):
            self.fail(f"{value!r} is not a finite number.", param, ctx)
        return rv


LATITUDE = FiniteFloatRange(-90.0, 90.0)
LONGITUDE = FiniteFloatRange(-180.0, 180.0)
RADIUS_M = click.IntRange(min=1)
FUEL_PERCENT = FiniteFloatRange(0.0, 100.0)
INTERVAL_SEC = click.IntRange(min=MIN_INTERVAL_SEC)
WINDOW_MIN = click.IntRange(min=1)


def json_option(f):
    return click.option("--json", "as_json", is_flag=True, help="Output machine-readable JSON.")(f)


def location_options(f):
    f = click.option(
        "--radius",
        "radius_m",
        type=RADIUS_M,
        default=None,
        metavar="METRES",
        help="Search radius in metres (default: config).",
    )(f)
    f = click.option("--lng", type=LONGITUDE, default=None, help="Longitude (default: config).")(f)
    f = click.option("--lat", type=LATITUDE, default=None, help="Latitude (default: config).")(f)
    return f


def window_options(f):
    f = click.option(
        "--until",
        "until_text",
        default=None,
        metavar="TIME",
        help="Window end, e.g. '18:00' or 'tomorrow 09:00'.",
    )(f)
    f = click.option(
        "--for",
        "duration_text",
        default=None,
        metavar="DURATION",
        help="Window length, e.g. '30m', '2h', '1h30m'.",
    )(f)
    f = click.option(
        "--from",
        "start_text",
        default="now",
        metavar="TIME",
        show_default=True,
        help="Window start, e.g. 'now', '14:30', 'tomorrow 09:00'.",
    )(f)
    return f


def resolve_location(
    settings: Settings, lat: float | None, lng: float | None, radius_m: int | None
) -> tuple[float, float, int]:
    return (
        settings.lat if lat is None else lat,
        settings.lng if lng is None else lng,
        settings.radius_m if radius_m is None else radius_m,
    )


def validate_window_seconds(start: datetime, end: datetime) -> None:
    """Validate that end > start at the API's whole-UTC-second wire precision."""
    start_s = start.astimezone(timezone.utc).replace(microsecond=0)
    end_s = end.astimezone(timezone.utc).replace(microsecond=0)
    if end_s <= start_s:
        raise click.UsageError("Window end must be after its start.")


def resolve_window(
    start_text: str,
    duration_text: str | None,
    until_text: str | None,
    *,
    default_minutes: int,
    now: datetime | None = None,
) -> tuple[datetime, datetime]:
    if duration_text and until_text:
        raise click.UsageError("--for and --until are mutually exclusive.")
    try:
        start = parse_time(start_text, now=now)
        if until_text:
            end = parse_end_time(until_text, start=start, now=now)
        elif duration_text:
            end = add_duration(start, parse_duration(duration_text))
        else:
            end = add_duration(start, parse_duration(f"{default_minutes}m"))
    except (ValueError, OverflowError) as exc:
        raise click.BadParameter(str(exc)) from exc
    validate_window_seconds(start, end)
    return start, end
