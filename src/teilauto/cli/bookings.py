from __future__ import annotations

from datetime import datetime, timezone

import rich_click as click
from rich.markup import escape

from teilauto.api.errors import AuthRequiredError, TeilautoError
from teilauto.api.models import CITYFLITZER_TYPE, Booking
from teilauto.cli.options import (
    json_option,
    resolve_window,
    validate_window_seconds,
    window_options,
)
from teilauto.core.timeparse import add_duration, parse_duration
from teilauto.output.json_out import print_json
from teilauto.output.render import (
    bookings_table,
    console,
    format_local,
    kv_panel,
    local_time_with_offset,
    sanitize_text,
)


def _now_local() -> datetime:
    return datetime.now().astimezone()


def _is_past(booking: Booking) -> bool:
    if not booking.end:
        return False
    text = booking.end.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        end = datetime.fromisoformat(text)
    except ValueError:
        return False
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return end < datetime.now(timezone.utc)


@click.group()
def bookings() -> None:
    """List, create and cancel your bookings (login required)."""


@bookings.command("list")
@click.option("--all", "show_all", is_flag=True, help="Include past bookings.")
@json_option
@click.pass_obj
def list_bookings(app, show_all, as_json) -> None:
    """Show your bookings (upcoming only by default)."""
    with app.require_auth_client() as client:
        items = client.list_bookings()
    if not show_all:
        items = [b for b in items if not _is_past(b)]
    if as_json:
        print_json(items)
        return
    if not items:
        console.print("No bookings." if show_all else "No upcoming bookings (try --all).")
        return
    console.print(bookings_table(items))


@bookings.command("show")
@click.argument("booking_id")
@json_option
@click.pass_obj
def show_booking(app, booking_id, as_json) -> None:
    """Show one booking in detail."""
    with app.require_auth_client() as client:
        booking = client.get_booking(booking_id)
    if as_json:
        print_json(booking)
        return
    console.print(
        kv_panel(
            f"Booking {booking.id}",
            {
                "car": booking.bookee_id or "—",
                "from": local_time_with_offset(booking.start),
                "until": local_time_with_offset(booking.end),
                "state": booking.state or "—",
            },
        )
    )


@bookings.command("create")
@click.argument("car_id")
@window_options
@click.option("--yes", "-y", is_flag=True, help="Skip the confirmation prompt.")
@json_option
@click.pass_obj
def create_booking(app, car_id, start_text, duration_text, until_text, yes, as_json) -> None:
    """Book CAR_ID for a time window. Asks for confirmation — this costs money."""
    if as_json and not yes:
        raise click.UsageError("--json is non-interactive; add --yes to confirm the booking.")
    default_minutes = app.settings.window_min
    start, end = resolve_window(
        start_text,
        duration_text,
        until_text,
        default_minutes=default_minutes,
        now=_now_local(),
    )
    with app.require_auth_client() as client:
        if not as_json:
            car = client.get_car(car_id)
            try:
                price = client.price(car_id, start, end)
                if price.total is not None:
                    currency = price.currency or ""
                    price_line = f"{price.total:.2f} {currency}".strip()
                else:
                    price_line = "unknown"
            except AuthRequiredError:
                raise
            except TeilautoError:
                price_line = "unknown"
            is_cityflitzer = (car.car_type or "").casefold() == CITYFLITZER_TYPE.casefold()
            estimate_label = "estimate (48 h cap)" if is_cityflitzer else "estimate"
            console.print(
                kv_panel(
                    "Confirm booking",
                    {
                        "car": f"{car.name} ({car.plate or car.id})",
                        "from": format_local(start),
                        "until": format_local(end),
                        estimate_label: price_line,
                    },
                )
            )
        if not yes:
            click.confirm("Book this car?", abort=True)
            if start_text.strip().lower() == "now":
                start = _now_local()
                if until_text:
                    validate_window_seconds(start, end)
                else:
                    try:
                        duration = parse_duration(duration_text or f"{default_minutes}m")
                        end = add_duration(start, duration)
                    except (ValueError, OverflowError) as exc:
                        raise click.BadParameter(str(exc)) from exc
                    validate_window_seconds(start, end)
        booking = client.create_booking(car_id, start, end)
    if as_json:
        print_json(booking)
        return
    console.print(f"[green]✓ Booked.[/green] Booking id: {escape(sanitize_text(booking.id))}")


@bookings.command("cancel")
@click.argument("booking_id")
@click.option("--yes", "-y", is_flag=True, help="Skip the confirmation prompt.")
@json_option
@click.pass_obj
def cancel_booking(app, booking_id, yes, as_json) -> None:
    """Cancel a booking."""
    if as_json and not yes:
        raise click.UsageError("--json is non-interactive; add --yes to confirm cancellation.")
    with app.require_auth_client() as client:
        if not yes:
            booking = client.get_booking(booking_id)
            console.print(
                kv_panel(
                    f"Cancel booking {booking.id}",
                    {
                        "car": booking.bookee_id or "—",
                        "from": local_time_with_offset(booking.start),
                        "until": local_time_with_offset(booking.end),
                        "state": booking.state or "—",
                    },
                )
            )
            click.confirm(f"Cancel booking {booking_id}?", abort=True)
        client.cancel_booking(booking_id)
    if as_json:
        print_json({"id": booking_id, "cancelled": True})
        return
    console.print(f"[green]✓ Booking {escape(sanitize_text(booking_id))} cancelled.[/green]")
