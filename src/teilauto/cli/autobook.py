from __future__ import annotations

import errno
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from typing import NoReturn

import rich_click as click
from rich.markup import escape

from teilauto.api.client import CantamenClient
from teilauto.api.errors import (
    AmbiguousBookingError,
    ApiError,
    AuthRequiredError,
    ConfigError,
    NoMatchError,
    RateLimitedError,
    TeilautoError,
)
from teilauto.api.models import Booking, parse_api_time
from teilauto.cli.options import (
    FUEL_PERCENT,
    INTERVAL_SEC,
    json_option,
    location_options,
    resolve_location,
)
from teilauto.core.config import config_dir
from teilauto.core.timeparse import add_duration, parse_duration, parse_time
from teilauto.output.json_out import print_json
from teilauto.output.render import (
    console,
    err_console,
    format_local,
    kv_panel,
    sanitize_text,
)
from teilauto.services.availability import CarAvailability, describe, find_cars
from teilauto.services.notify import build_notifiers, close_all, send_all
from teilauto.services.watcher import AvailabilityPoll, watch

DEFAULT_DURATION = "1h"


def _safe(value: object, *, allow_newline: bool = False) -> str:
    """Untrusted text made safe for Rich: control characters stripped, markup escaped."""
    return escape(sanitize_text(value, allow_newline=allow_newline))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _confirmation_time(value: datetime) -> str:
    local = value.astimezone()
    tomorrow = _now().astimezone().date() + timedelta(days=1)
    suffix = " (tomorrow)" if local.date() == tomorrow else ""
    return f"{local:%A} {format_local(local)}{suffix}"


@contextmanager
def _autobook_lock() -> Iterator[None]:
    path = config_dir() / "autobook.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = path.open("a+b")
    except OSError as exc:
        raise ConfigError(f"Cannot open autobook lock: {exc}") from exc
    with lock_file:
        try:
            if os.name == "nt":
                import msvcrt

                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK):
                raise TeilautoError("Another autobook is already running") from exc
            raise ConfigError(f"Cannot acquire autobook lock: {exc}") from exc
        # Keep the file so all runs open the same lock.
        try:
            yield
        finally:
            if os.name == "nt":
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)


def _is_cancelled(booking: Booking) -> bool:
    state = str(booking.state or "").casefold()
    return "cancelled" in state or "canceled" in state


def _check_existing_bookings(client: CantamenClient) -> None:
    bookings = client.list_bookings()
    now = _now()
    for booking in bookings:
        if _is_cancelled(booking):
            continue
        end = parse_api_time(booking.end)
        if end is None:
            raise ApiError(f"Cannot verify the end time of booking {booking.id}.")
        if end > now:
            raise ApiError(
                f"Upcoming booking {booking.id} already exists. "
                "Use --allow-existing to book another car."
            )


def _reconcile_booking(
    client: CantamenClient, bookee_id: str, start: datetime, end: datetime
) -> Booking | None:
    incomplete = False
    for booking in client.list_bookings():
        if _is_cancelled(booking) or booking.bookee_id not in (bookee_id, None):
            continue
        booked_start = parse_api_time(booking.start)
        booked_end = parse_api_time(booking.end)
        if booked_start is None or booked_end is None or booked_end <= booked_start:
            incomplete = True
        elif booked_start < end and start < booked_end:
            if booking.bookee_id == bookee_id:
                return booking
            incomplete = True
    if incomplete:
        raise ApiError("Could not verify an incomplete booking in the API response.")
    return None


def _create_or_reconcile(
    client: CantamenClient, bookee_id: str, start: datetime, end: datetime
) -> Booking:
    try:
        return client.create_booking(bookee_id, start, end)
    except AmbiguousBookingError as exc:
        try:
            booking = _reconcile_booking(client, bookee_id, start.replace(microsecond=0), end)
        except TeilautoError as reconciliation_error:
            raise exc from reconciliation_error
        if booking is not None:
            return booking
        raise ApiError(f"{exc} No overlapping booking found.") from exc


@click.command("autobook")
@location_options
@click.option(
    "--for",
    "duration_text",
    default=None,
    metavar="DURATION",
    help=(
        f"Booking window sent to the API (default: {DEFAULT_DURATION}). CityFlitzer bills "
        "actual usage, so this only affects the availability check, not the price."
    ),
)
@click.option(
    "--until",
    "until_text",
    default=None,
    metavar="TIME",
    help="Fixed booking end time instead of --for.",
)
@click.option(
    "--min-fuel",
    type=FUEL_PERCENT,
    default=None,
    metavar="PERCENT",
    help="Ignore cars below this fuel level (default: config).",
)
@click.option(
    "--deadline",
    "deadline_text",
    default=None,
    metavar="TIME",
    help="Stop searching for a car at this time.",
)
@click.option(
    "--interval",
    type=INTERVAL_SEC,
    default=None,
    metavar="SECONDS",
    help="Seconds between polls (default: config).",
)
@click.option(
    "--dry-run", is_flag=True, help="Do everything except the actual booking (no login needed)."
)
@click.option(
    "--allow-existing", is_flag=True, help="Allow autobook to run with an upcoming booking."
)
@click.option("--yes", "-y", is_flag=True, help="Skip the confirmation prompt.")
@json_option
@click.pass_obj
def autobook_cmd(
    app,
    lat,
    lng,
    radius_m,
    duration_text,
    until_text,
    min_fuel,
    deadline_text,
    interval,
    dry_run,
    allow_existing,
    yes,
    as_json,
) -> None:
    """Book the closest CityFlitzer the moment one becomes available.

    This spends real money on your real account. Safety rails: a criteria
    confirmation before starting, --dry-run, and an optional --deadline.

    CityFlitzer billing follows actual usage (first hour in full, then
    15-minute steps, plus kilometers) — the booked window is a formality
    the API requires and is rewritten to the real end when you finish the
    trip. Exits as soon as a car is booked.
    """
    settings = app.settings
    lat, lng, radius_m = resolve_location(settings, lat, lng, radius_m)
    if duration_text and until_text:
        raise click.UsageError("--for and --until are mutually exclusive.")
    try:
        fixed_end = parse_time(until_text) if until_text else None
        if fixed_end is not None:
            fixed_end = fixed_end.astimezone(timezone.utc).replace(microsecond=0)
        deadline = parse_time(deadline_text) if deadline_text else None
        duration = parse_duration(duration_text or DEFAULT_DURATION)
    except (ValueError, OverflowError) as exc:
        raise click.BadParameter(str(exc)) from exc
    if duration <= timedelta(0):
        raise click.BadParameter("Duration must be positive.", param_hint="--for")
    cutoff = min(
        (value.astimezone(timezone.utc) for value in (deadline, fixed_end) if value is not None),
        default=None,
    )
    min_fuel = settings.min_fuel if min_fuel is None else min_fuel
    interval = settings.interval_sec if interval is None else interval

    if as_json and not yes:
        raise click.UsageError("--json is non-interactive; add --yes to confirm the criteria.")

    def notify(title: str, message: str) -> None:
        for error in send_all(notifiers, title, message):
            err_console.print(f"[red]notify failed:[/red] {_safe(error)}")

    def stop(error: TeilautoError, title: str, message: str | None = None) -> NoReturn:
        if not as_json:
            err_console.print(f"[red]Error:[/red] {_safe(error, allow_newline=True)}")
            if error.hint:
                err_console.print(f"[dim]{_safe(error.hint, allow_newline=True)}[/dim]")
        notify(title, str(error) if message is None else message)
        if as_json:
            raise error
        raise click.exceptions.Exit(error.exit_code)

    def finish(
        status: str, ca: CarAvailability | None = None, booking: Booking | None = None
    ) -> None:
        if as_json:
            print_json({"status": status, "car": ca.car if ca else None, "booking": booking})

    def run(client: CantamenClient) -> None:
        if cutoff is None or _now() < cutoff:
            if not dry_run and not allow_existing:
                _check_existing_bookings(client)
            notify(
                "teilauto autobook", f"🤖 Autobook started (radius {radius_m} m, every {interval}s)"
            )
            if not app.quiet and not as_json:
                console.print(f"Hunting for a car... polling every {interval}s. Ctrl-C to stop.")

        retry_after = 0.0

        def minimum_sleep() -> float:
            return retry_after

        def check_token(now: datetime) -> None:
            token = app.token
            if token is not None and token.is_expired(now):
                raise AuthRequiredError("Token expired.")

        def fetch() -> AvailabilityPoll:
            nonlocal retry_after
            retry_after = 0.0
            start = _now()
            check_token(start)
            end = fixed_end if fixed_end is not None else add_duration(start, duration)
            # The API receives timestamps to the second. Carry that exact window to the POST.
            start = start.replace(microsecond=0)
            end = end.astimezone(timezone.utc).replace(microsecond=0)
            cars = find_cars(
                client,
                lat=lat,
                lng=lng,
                radius_m=radius_m,
                start=start,
                end=end,
                min_fuel=min_fuel,
                require_coordinates=True,
            )
            return AvailabilityPoll(cars, (start, end))

        failed_counts: dict[str, int] = {}
        successful_poll = False
        for tick in watch(
            fetch,
            interval=interval,
            sleeper=time.sleep,
            deadline=cutoff,
            clock=_now,
            minimum_sleep=minimum_sleep,
        ):
            stamp = _now().astimezone().strftime("%H:%M:%S")
            if tick.error is not None:
                err_console.print(f"[dim]{stamp}[/dim] [red]poll failed:[/red] {_safe(tick.error)}")
                continue

            successful_poll = True
            if not app.quiet and not as_json:
                console.print(f"[dim]{stamp}[/dim] {tick.nearby} nearby, {tick.available} bookable")
            assert tick.checked_window is not None
            checked_start, end = tick.checked_window
            for ca in tick.retryable:
                car_id = ca.car.id
                if failed_counts.get(car_id, 0) >= 3:
                    continue
                now = _now()
                if cutoff is not None and now >= cutoff:
                    break
                start = max(now, checked_start)
                if start.replace(microsecond=0) >= end:
                    break
                if dry_run:
                    message = f"Would have booked: {describe(ca)}"
                    if not as_json:
                        console.print(f"[green]✓ DRY RUN[/green] {_safe(message)}")
                    finish("dry_run", ca)
                    notify("teilauto dry-run", f"🤖 {message}")
                    return
                check_token(now)
                try:
                    booking = _create_or_reconcile(client, car_id, start, end)
                except RateLimitedError as exc:
                    retry_after = exc.retry_after or 0.0
                    err_console.print(f"[yellow]{_safe(exc)}[/yellow]")
                    break
                except AmbiguousBookingError:
                    message = f"Booking outcome unknown for {describe(ca)} — check the app"
                    finish("unknown", ca)
                    stop(AmbiguousBookingError(message), "Autobook stopped")
                except ApiError as exc:
                    failed_counts[car_id] = failed_counts.get(car_id, 0) + 1
                    err_console.print(
                        f"  [yellow]booking failed:[/yellow] {_safe(exc)} — continuing"
                    )
                    if failed_counts[car_id] == 3:
                        err_console.print(
                            f"  [yellow]giving up on[/yellow] {_safe(describe(ca))} "
                            "after 3 failed booking attempts"
                        )
                    continue

                finish("booked", ca, booking)
                message = f"Booked {describe(ca)} — booking id {booking.id}"
                if not as_json:
                    console.print(f"[green]✓ Booked![/green] {_safe(message)}")
                notify("Car booked", f"🚗 {message}")
                return

        if not successful_poll:
            message = "No successful poll before the deadline."
            finish("error")
            stop(ApiError(message), "Autobook gave up")
        if cutoff is not None and _now() < cutoff:
            message = "No matching car was booked. No further poll fits before the cutoff."
        elif fixed_end is not None and cutoff == fixed_end:
            message = "The --until time has passed — nothing left to book."
        else:
            message = "Deadline reached — no matching car was booked."
        finish("no_match")
        stop(NoMatchError(message), "Autobook gave up", f"⏰ {message}")

    with (
        nullcontext() if dry_run else _autobook_lock(),
        app.client() if dry_run else app.require_auth_client() as client,
    ):
        notifiers = build_notifiers(settings)
        try:
            if not notifiers and not app.quiet and not as_json:
                err_console.print(
                    "[yellow]No notification channels configured"
                    " — printing to terminal only.[/yellow]"
                )
            if not yes:
                existing = "allowed" if allow_existing else "blocks autobook"
                console.print(
                    kv_panel(
                        "Autobook criteria",
                        {
                            "location": f"{lat}, {lng} (±{radius_m} m)",
                            "window": (
                                f"until {_confirmation_time(fixed_end)}"
                                if fixed_end is not None
                                else duration_text or DEFAULT_DURATION
                            ),
                            "min fuel": f"{min_fuel:.0f}%",
                            "deadline": _confirmation_time(deadline)
                            if deadline is not None
                            else "—",
                            "mode": "DRY RUN" if dry_run else "books immediately",
                            "existing bookings": "unchecked in dry-run" if dry_run else existing,
                        },
                    )
                )
                click.confirm("Start autobook with these criteria?", abort=True)
            run(client)
        except AuthRequiredError as error:
            message = "Autobook stopped: login expired"
            stop(error, message, message)
        finally:
            close_all(notifiers)
