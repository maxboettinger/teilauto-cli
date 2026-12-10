from __future__ import annotations

import click
import pytest

from teilauto.cli import cli, main
from teilauto.cli.options import resolve_location, resolve_window
from teilauto.core.config import Settings
from teilauto.output.render import fuel_text, local_time

SETTINGS = Settings(
    lat=51.0,
    lng=12.0,
    radius_m=500,
    min_fuel=0.0,
    window_min=30,
    interval_sec=120,
    prov_id="118",
    api_key="test-key",
    channels=(),
    tg_chat_id="",
    ntfy_topic="",
    ntfy_server="https://ntfy.sh",
)


def test_help_lists_groups(runner, isolated_config):
    result = runner.invoke(cli, ["-h"])
    assert result.exit_code == 0


def test_resolve_location_flag_beats_settings():
    assert resolve_location(SETTINGS, 50.0, None, None) == (50.0, 12.0, 500)
    assert resolve_location(SETTINGS, None, None, 900) == (51.0, 12.0, 900)


def test_resolve_window_default_minutes():
    start, end = resolve_window("now", None, None, default_minutes=30)
    assert (end - start).total_seconds() == 30 * 60


def test_resolve_window_for_and_until_conflict():
    with pytest.raises(click.UsageError, match="mutually exclusive"):
        resolve_window("now", "1h", "18:00", default_minutes=30)


def test_resolve_window_bad_time_is_bad_parameter():
    with pytest.raises(click.BadParameter, match="Cannot parse"):
        resolve_window("banana", None, None, default_minutes=30)


def test_main_renders_teilauto_error(monkeypatch, capsys, isolated_config):
    monkeypatch.setattr("sys.argv", ["teilauto", "bookings", "list"])
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert exc_info.value.code == 3  # not logged in
    err = capsys.readouterr().err
    assert "auth login" in err


def test_fuel_text_colors():
    assert fuel_text(80).style == "green"
    assert fuel_text(30).style == "yellow"
    assert fuel_text(10).style == "red"
    assert "?" in str(fuel_text(None))


def test_local_time_handles_z_and_none():
    assert local_time(None) == "—"
    assert local_time("2026-07-12T10:00:00.000Z") != "—"


def _register_hidden(name, fn):
    cmd = click.command(name=name, hidden=True)(fn)
    cli.add_command(cmd)
    return cmd


def test_main_propagates_nonzero_ctx_exit(monkeypatch, isolated_config):
    @click.pass_context
    def _exit7(ctx):
        ctx.exit(7)

    _register_hidden("_exit7", _exit7)
    try:
        monkeypatch.setattr("sys.argv", ["teilauto", "_exit7"])
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 7
    finally:
        cli.commands.pop("_exit7", None)


def test_main_ctrl_c_exits_130(monkeypatch, capsys, isolated_config):
    def _boom():
        raise KeyboardInterrupt

    _register_hidden("_boom", _boom)
    try:
        monkeypatch.setattr("sys.argv", ["teilauto", "_boom"])
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 130
        assert "Stopped" in capsys.readouterr().err
    finally:
        cli.commands.pop("_boom", None)


def test_local_time_unparseable_returns_dash():
    assert local_time("not-a-date") == "—"


def test_resolve_window_until_relative_to_start():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    berlin = ZoneInfo("Europe/Berlin")
    # 09:00 now; --from "tomorrow 08:00" --until 10:00 -> tomorrow 08:00..10:00
    now_morning = datetime(2027, 6, 10, 9, 0, tzinfo=berlin)
    start, end = resolve_window(
        "tomorrow 08:00", None, "10:00", default_minutes=30, now=now_morning
    )
    assert start == datetime(2027, 6, 11, 8, 0, tzinfo=berlin)
    assert end == datetime(2027, 6, 11, 10, 0, tzinfo=berlin)

    # 14:00 now; --from "today 13:50" --until 13:55 -> 5 minutes, not ~24h
    now_afternoon = datetime(2027, 6, 10, 14, 0, tzinfo=berlin)
    start, end = resolve_window("today 13:50", None, "13:55", default_minutes=30, now=now_afternoon)
    assert start == datetime(2027, 6, 10, 13, 50, tzinfo=berlin)
    assert end == datetime(2027, 6, 10, 13, 55, tzinfo=berlin)
    assert end - start == timedelta(minutes=5)

    # Overnight bare HH:MM rolls +1 day relative to start
    start, end = resolve_window("today 23:00", None, "01:00", default_minutes=30, now=now_afternoon)
    assert start == datetime(2027, 6, 10, 23, 0, tzinfo=berlin)
    assert end == datetime(2027, 6, 11, 1, 0, tzinfo=berlin)

    # Explicit "today" in --until is NOT treated as bare HH:MM
    with pytest.raises(click.UsageError, match="after its start"):
        resolve_window("tomorrow 08:00", None, "today 10:00", default_minutes=30, now=now_morning)


def test_resolve_window_duration_across_dst_spring_forward():
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    berlin = ZoneInfo("Europe/Berlin")
    now = datetime(2027, 3, 27, 12, 0, tzinfo=berlin)
    start, end = resolve_window("2027-03-28T01:30", "2h", None, default_minutes=30, now=now)
    assert start == datetime(2027, 3, 28, 1, 30, tzinfo=berlin)
    assert end.hour == 4 and end.minute == 30
    assert end.utcoffset() == timedelta(hours=2)
    assert end.astimezone(timezone.utc) - start.astimezone(timezone.utc) == timedelta(hours=2)


def test_resolve_window_rejects_same_utc_second():
    with pytest.raises(click.UsageError, match="after its start"):
        resolve_window(
            "2027-07-01T10:00:00.100Z", None, "2027-07-01T10:00:00.900Z", default_minutes=30
        )


def test_resolve_window_oversized_duration_is_usage_error(runner, isolated_config):
    with pytest.raises(click.BadParameter):
        resolve_window("now", "99999999999999h", None, default_minutes=30)

    res = runner.invoke(cli, ["cars", "list", "--for", "99999999999999h"])
    assert res.exit_code == 2


def test_main_escapes_rich_markup_in_error_and_hint(monkeypatch, capsys, isolated_config):
    from teilauto.api.errors import ApiError

    def _markup_boom():
        raise ApiError("bad [/red] body", hint="hint [/dim] text")

    _register_hidden("_markup_boom", _markup_boom)
    try:
        monkeypatch.setattr("sys.argv", ["teilauto", "_markup_boom"])
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert "bad [/red] body" in err
        assert "hint [/dim] text" in err
    finally:
        cli.commands.pop("_markup_boom", None)


def test_render_escapes_rich_markup_in_panel_and_tables():
    from io import StringIO

    from rich.console import Console

    from teilauto.api.models import Booking, Car
    from teilauto.output.render import bookings_table, car_detail, cars_table, kv_panel
    from teilauto.services.availability import CarAvailability

    buf = StringIO()
    con = Console(file=buf, force_terminal=False)
    car = Car(
        id="1[/red]",
        name="VW [/bold]Polo",
        plate="L-[/green]1",
        fuel=80.0,
        car_type="cityFlitzer",
        lat=51.0,
        lng=12.0,
        address="Street [/red] 7",
    )
    con.print(kv_panel("Title [/red]", {"k": "v [/dim]"}))
    con.print(car_detail(car))
    con.print(cars_table([CarAvailability(car=car, available=True, distance_m=10, free_from=None)]))
    con.print(
        bookings_table(
            [Booking(id="b[/red]", bookee_id="c[/bold]", start=None, end=None, state="OK[/red]")]
        )
    )
    rendered = buf.getvalue()
    assert "VW [/bold]Polo" in rendered
    assert "b[/red]" in rendered


def test_local_time_treats_naive_api_timestamps_as_utc():
    from teilauto.output.render import local_time_with_offset

    assert local_time_with_offset("2027-07-01T10:00:00") == local_time_with_offset(
        "2027-07-01T10:00:00Z"
    )
    assert local_time("2027-07-01T10:00:00") == local_time("2027-07-01T10:00:00Z")


def test_main_strips_control_chars_in_error_and_hint(monkeypatch, capsys, isolated_config):
    from teilauto.api.errors import ApiError

    def _ctrl_boom():
        raise ApiError("bad \x1b[31mred\x07\x9b2J\nline2", hint="try \x1b]52;c;xx\x07this")

    _register_hidden("_ctrl_boom", _ctrl_boom)
    try:
        monkeypatch.setattr("sys.argv", ["teilauto", "_ctrl_boom"])
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        for ch in ("\x1b", "\x07", "\x9b"):
            assert ch not in err
        assert "line2" in err
        assert "this" in err
    finally:
        cli.commands.pop("_ctrl_boom", None)


def test_render_strips_control_chars_in_panels_and_tables():
    from io import StringIO

    from rich.console import Console

    from teilauto.api.models import Booking, Car
    from teilauto.output.render import bookings_table, car_detail, cars_table, kv_panel
    from teilauto.services.availability import CarAvailability

    buf = StringIO()
    con = Console(file=buf, force_terminal=False)
    car = Car(
        id="1\x1b[31m",
        name="VW \x1b[2JPolo\x07",
        plate="L-\x9b31m1",
        fuel=80.0,
        car_type="cityFlitzer",
        lat=51.0,
        lng=12.0,
        address="Street \r\n7\x00",
    )
    con.print(kv_panel("Title \x1b[31m", {"k": "v \x07\x9b2J"}))
    con.print(car_detail(car))
    con.print(cars_table([CarAvailability(car=car, available=True, distance_m=10, free_from=None)]))
    con.print(
        bookings_table(
            [
                Booking(
                    id="b\x1b[31m",
                    bookee_id="c\x07",
                    start=None,
                    end=None,
                    state="OK\x9b31m",
                )
            ]
        )
    )
    rendered = buf.getvalue()
    for ch in ("\x1b", "\x07", "\x9b", "\x00", "\r"):
        assert ch not in rendered
