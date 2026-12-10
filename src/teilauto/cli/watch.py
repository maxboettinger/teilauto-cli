from __future__ import annotations

import time
from datetime import datetime, timedelta

import rich_click as click
from rich.markup import escape

from teilauto.api.errors import AuthRequiredError
from teilauto.cli.options import (
    FUEL_PERCENT,
    INTERVAL_SEC,
    WINDOW_MIN,
    location_options,
    resolve_location,
)
from teilauto.core.timeparse import add_duration
from teilauto.output.render import console, err_console, sanitize_text
from teilauto.services.availability import describe, find_cars
from teilauto.services.notify import build_notifiers, close_all, send_all
from teilauto.services.watcher import watch


@click.command("watch")
@location_options
@click.option(
    "--min-fuel",
    type=FUEL_PERCENT,
    default=None,
    metavar="PERCENT",
    help="Ignore cars below this fuel level (default: config).",
)
@click.option(
    "--window",
    "window_min",
    type=WINDOW_MIN,
    default=None,
    metavar="MINUTES",
    help="Booking window tested for availability (default: config).",
)
@click.option(
    "--interval",
    type=INTERVAL_SEC,
    default=None,
    metavar="SECONDS",
    help="Seconds between polls (default: config).",
)
@click.pass_obj
def watch_cmd(app, lat, lng, radius_m, min_fuel, window_min, interval) -> None:
    """Watch for CityFlitzers becoming available and send a notification.

    Notify-only: nothing is ever booked. Use `teilauto autobook` to book
    automatically. Runs until interrupted with Ctrl-C.
    """
    settings = app.settings
    lat, lng, radius_m = resolve_location(settings, lat, lng, radius_m)
    min_fuel = settings.min_fuel if min_fuel is None else min_fuel
    window_min = settings.window_min if window_min is None else window_min
    interval = settings.interval_sec if interval is None else interval

    notifiers = build_notifiers(settings)
    if not notifiers and not app.quiet:
        err_console.print(
            "[yellow]No notification channels configured — printing to terminal only.[/yellow]"
        )

    try:
        token = app.token
        active_token = token if (token is not None and not token.is_expired()) else None
        with app.client() as client:

            def fetch():
                if active_token is not None and active_token.is_expired():
                    raise AuthRequiredError("Token expired.")
                start = datetime.now().astimezone()
                end = add_duration(start, timedelta(minutes=window_min))
                return find_cars(
                    client,
                    lat=lat,
                    lng=lng,
                    radius_m=radius_m,
                    start=start,
                    end=end,
                    min_fuel=min_fuel,
                )

            if not app.quiet:
                console.print(
                    f"Watching CityFlitzers within {radius_m} m of ({lat}, {lng}); "
                    f"polling every {interval}s. Ctrl-C to stop."
                )
            for error in send_all(
                notifiers,
                "teilauto watch",
                f"🚗 Watcher started (radius {radius_m} m, every {interval}s)",
            ):
                err_console.print(f"[red]notify failed:[/red] {escape(sanitize_text(error))}")

            try:
                for tick in watch(fetch, interval=interval, sleeper=time.sleep):
                    stamp = datetime.now().astimezone().strftime("%H:%M:%S")
                    if tick.error:
                        err_console.print(
                            f"[dim]{stamp}[/dim] [red]poll failed:[/red] "
                            f"{escape(sanitize_text(tick.error))}"
                        )
                        continue
                    if not app.quiet:
                        extra = f", [green]{len(tick.new)} new[/green]" if tick.new else ""
                        console.print(
                            f"[dim]{stamp}[/dim] {tick.nearby} nearby, "
                            f"{tick.available} bookable{extra}"
                        )
                        for ca in tick.new:
                            console.print(
                                f"  [green]★[/green] {escape(sanitize_text(describe(ca)))}"
                            )
                    if tick.new:
                        lines = ["🚗 " + " ".join(describe(ca).splitlines()) for ca in tick.new]
                        title = (
                            "CityFlitzer available"
                            if len(tick.new) == 1
                            else f"{len(tick.new)} CityFlitzers available"
                        )
                        for error in send_all(notifiers, title, "\n".join(lines)):
                            err_console.print(
                                f"[red]notify failed:[/red] {escape(sanitize_text(error))}"
                            )
            except AuthRequiredError as exc:
                for error in send_all(notifiers, "teilauto watch stopped", f"🔒 {exc}"):
                    err_console.print(f"[red]notify failed:[/red] {escape(sanitize_text(error))}")
                raise
    finally:
        close_all(notifiers)
