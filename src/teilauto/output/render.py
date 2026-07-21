from __future__ import annotations

import re
from datetime import datetime, timezone

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from teilauto.api.models import Bill, Booking, Car, Provider, Unavailability
from teilauto.services.availability import CarAvailability

console = Console()
err_console = Console(stderr=True)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CONTROL_CHARS_KEEP_NL_RE = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")


def sanitize_text(value: object, *, allow_newline: bool = False) -> str:
    """Strip C0/C1 control characters (and DEL) from untrusted text before rendering."""
    text = str(value)
    pattern = _CONTROL_CHARS_KEEP_NL_RE if allow_newline else _CONTROL_CHARS_RE
    return pattern.sub("", text)


def fuel_text(fuel: float | None) -> Text:
    if fuel is None:
        return Text("?", style="dim")
    style = "green" if fuel >= 50 else "yellow" if fuel >= 25 else "red"
    return Text(f"{fuel:.0f}%", style=style)


def _parse_api_timestamp(iso: str | None) -> datetime | None:
    if not iso:
        return None
    text = iso.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def format_local(dt: datetime) -> str:
    """Render a datetime in local time with date and UTC offset (naive treated as UTC)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone()
    offset = local.strftime("%z")
    if len(offset) == 5:
        offset = f"{offset[:3]}:{offset[3:]}"
    return f"{local.strftime('%Y-%m-%d %H:%M')} {offset}".rstrip()


def local_time_with_offset(iso: str | None) -> str:
    """Render an API ISO/Z timestamp as local '%Y-%m-%d %H:%M ±HH:MM'."""
    dt = _parse_api_timestamp(iso)
    if dt is None:
        return "—"
    return format_local(dt)


def local_time(iso: str | None) -> str:
    """Render an API ISO/Z timestamp in local time with UTC offset."""
    return local_time_with_offset(iso)


def kv_panel(title: str, mapping: dict[str, object]) -> Panel:
    body = Text()
    width = max((len(key) for key in mapping), default=0)
    for key, value in mapping.items():
        body.append(f"{key.rjust(width)}  ", style="bold dim")
        body.append(f"{sanitize_text(value)}\n")
    return Panel(body, title=Text(sanitize_text(title)), expand=False)


def cars_table(items: list[CarAvailability]) -> Table:
    table = Table(title="Cars", header_style="bold")
    for column in ("ID", "Name", "Plate", "Fuel", "Distance", "Address", "Available"):
        table.add_column(column)
    for ca in items:
        available = Text("✓", style="green") if ca.available else Text("✗", style="dim")
        table.add_row(
            Text(sanitize_text(ca.car.id)),
            Text(sanitize_text(ca.car.name)),
            Text(sanitize_text(ca.car.plate or "—")),
            fuel_text(ca.car.fuel),
            Text(f"{ca.distance_m} m" if ca.distance_m is not None else "—"),
            Text(sanitize_text(ca.car.address or "—")),
            available,
        )
    return table


def car_detail(car: Car) -> Panel:
    return kv_panel(
        f"{car.name} ({car.id})",
        {
            "plate": car.plate or "—",
            "type": car.car_type or "—",
            "fuel": f"{car.fuel:.0f}%" if car.fuel is not None else "—",
            "address": car.address or "—",
            "position": (
                f"{car.lat}, {car.lng}" if car.lat is not None and car.lng is not None else "—"
            ),
        },
    )


def unavailability_table(items: list[Unavailability]) -> Table:
    table = Table(title="Blocked time ranges", header_style="bold")
    table.add_column("From")
    table.add_column("Until")
    for item in items:
        table.add_row(
            Text(local_time_with_offset(item.start)),
            Text(local_time_with_offset(item.end)),
        )
    return table


def bill_date_text(iso: str | None) -> str:
    """Render an API bill date (ISO date or timestamp) as '%Y-%m-%d'."""
    if not iso:
        return "—"
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    return dt.strftime("%Y-%m-%d")


def bills_table(bills: list[Bill], totals: dict[str, float]) -> Table:
    total_text = ", ".join(f"{amount:.2f} {currency}" for currency, amount in totals.items())
    table = Table(
        title="Bills",
        header_style="bold",
        caption=Text(sanitize_text(f"{len(bills)} bill(s) · total {total_text or '—'}")),
    )
    for column in ("ID", "Number", "Date", "Amount"):
        table.add_column(column, justify="right" if column == "Amount" else "left")
    for bill in bills:
        amount = (
            f"{bill.gross_amount:.2f} {bill.currency or ''}".rstrip()
            if bill.gross_amount is not None
            else "—"
        )
        table.add_row(
            Text(sanitize_text(bill.id)),
            Text(sanitize_text(bill.bill_number or "—")),
            Text(sanitize_text(bill_date_text(bill.bill_date))),
            Text(sanitize_text(amount)),
        )
    return table


def providers_table(providers: list[Provider], current: str | None = None) -> Table:
    table = Table(
        title="Operators",
        header_style="bold",
        caption="Set yours with `teilauto config set api.prov_id <ID>`, then log in again.",
    )
    for column in ("ID", "Abbrev", "Name", "Selected"):
        table.add_column(column)
    for provider in providers:
        selected = Text("✓", style="green") if provider.id == current else Text("")
        table.add_row(
            Text(sanitize_text(provider.id)),
            Text(sanitize_text(provider.abbrev or "—")),
            Text(sanitize_text(provider.name or "—")),
            selected,
        )
    return table


def bookings_table(bookings: list[Booking]) -> Table:
    table = Table(title="Bookings", header_style="bold")
    for column in ("ID", "Car", "From", "Until", "State"):
        table.add_column(column)
    for booking in bookings:
        table.add_row(
            Text(sanitize_text(booking.id)),
            Text(sanitize_text(booking.car_label)),
            Text(local_time_with_offset(booking.start)),
            Text(local_time_with_offset(booking.end)),
            Text(sanitize_text(booking.state or "—")),
        )
    return table
