from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import covering_proposals
from teilauto.api.client import BASE_URL, iso_utc
from teilauto.api.errors import AuthRequiredError, NotFoundError
from teilauto.cli import cli, main
from teilauto.core import tokenstore
from teilauto.core.timeparse import parse_time


def _mock_search(respx_mock, poi_json, proposals_json):
    respx_mock.get(f"{BASE_URL}/bookings").respond(200, json=[])
    respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(
        return_value=httpx.Response(200, json=poi_json)
    )
    return respx_mock.get(f"{BASE_URL}/bookingproposals").mock(
        side_effect=lambda request: httpx.Response(
            200, json=covering_proposals(proposals_json, request)
        )
    )


def _parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def test_autobook_defaults_to_one_hour(
    runner, logged_in, respx_mock, poi_json, proposals_json, bookings_json, clock
):
    # CityFlitzer billing follows actual usage, so --for is optional; the
    # default 1h window is what gets sent to the booking API.
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    result = runner.invoke(cli, ["autobook", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    body = json.loads(post.calls[0].request.content)
    window = body["timeRange"]
    assert _parse_iso(window["end"]) - _parse_iso(window["start"]) == timedelta(hours=1)


def test_autobook_max_price_option_removed(runner, logged_in):
    # /prices ignores the requested window for CityFlitzer (fixed 48h worst
    # case) and all CityFlitzers share one tariff, so --max-price is gone.
    result = runner.invoke(cli, ["autobook", "--yes", "--max-price", "10"])
    assert result.exit_code == 2
    assert "--max-price" in result.stderr


def test_autobook_never_calls_prices(
    runner, logged_in, respx_mock, poi_json, proposals_json, bookings_json
):
    _mock_search(respx_mock, poi_json, proposals_json)
    respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    result = runner.invoke(cli, ["autobook", "--yes"])
    assert result.exit_code == 0, result.output
    price_calls = [c for c in respx_mock.calls if c.request.url.path.endswith("/prices")]
    assert not price_calls


def test_autobook_requires_login(runner, isolated_config):
    result = runner.invoke(cli, ["autobook", "--for", "1h", "--yes"])
    assert isinstance(result.exception, AuthRequiredError)


def test_autobook_books_first_match(
    runner, logged_in, respx_mock, poi_json, proposals_json, bookings_json
):
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    result = runner.invoke(cli, ["autobook", "--for", "1h", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    assert post.called
    data = json.loads(result.output)
    assert data["status"] == "booked"
    assert data["booking"]["id"] == "b-1"
    assert data["car"]["id"] == "111"
    assert "price" not in data


def test_autobook_dry_run_does_not_post(
    runner, isolated_config, respx_mock, poi_json, proposals_json
):
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings")
    result = runner.invoke(cli, ["autobook", "--for", "1h", "--yes", "--dry-run", "--json"])
    assert result.exit_code == 0, result.output
    assert not post.called
    assert not respx_mock.get(f"{BASE_URL}/bookings").called
    assert not (isolated_config / "autobook.lock").exists()
    assert json.loads(result.output)["status"] == "dry_run"


def test_autobook_keeps_polling_when_booking_races(
    runner, logged_in, respx_mock, monkeypatch, poi_json, proposals_json, bookings_json
):
    monkeypatch.setattr("teilauto.cli.autobook.time.sleep", lambda s: None)
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings")
    post.side_effect = [
        httpx.Response(409, json={"message": "already booked"}),
        httpx.Response(200, json=bookings_json[0]),
    ]
    result = runner.invoke(cli, ["autobook", "--for", "1h", "--yes"])
    assert result.exit_code == 0, result.output
    assert post.call_count == 2
    assert "Booked" in result.output


def test_autobook_until_in_past_fails_without_polling(
    runner, logged_in, respx_mock, poi_json, proposals_json
):
    proposals = _mock_search(respx_mock, poi_json, proposals_json)
    result = runner.invoke(cli, ["autobook", "--until", "2020-01-01T10:00:00", "--yes"])
    assert result.exit_code == 1
    assert "no successful poll" in result.stderr.lower()
    assert not proposals.called
    assert not respx_mock.calls


def test_autobook_for_and_until_are_mutually_exclusive(runner, logged_in):
    result = runner.invoke(
        cli, ["autobook", "--for", "1h", "--until", "2099-01-01T10:00:00", "--yes"]
    )
    assert result.exit_code == 2
    assert "mutually exclusive" in result.stderr


def test_autobook_gives_up_on_permanently_failing_car(
    runner, logged_in, clock, respx_mock, poi_json, proposals_json
):
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(400, json={"message": "nope"})
    )
    deadline = clock.after(400).isoformat()
    result = runner.invoke(cli, ["autobook", "--for", "1h", "--yes", "--deadline", deadline])
    # a permanently failing car is attempted at most 3 times, then dropped
    assert post.call_count == 3
    assert result.exception is not None


def test_autobook_json_requires_yes(runner, logged_in):
    result = runner.invoke(cli, ["autobook", "--for", "1h", "--json"])
    assert result.exit_code == 2
    assert "--yes" in result.stderr


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        def __init__(self):
            self.now = datetime(2026, 12, 10, 19, tzinfo=timezone.utc)
            self.sleeps = []

        def after(self, seconds):
            return self.now + timedelta(seconds=seconds)

        def advance(self, seconds):
            self.now = self.after(seconds)

        def sleep(self, seconds):
            self.sleeps.append(seconds)
            self.advance(seconds)

    clock = Clock()

    module = "teilauto.cli.autobook"
    monkeypatch.setattr(f"{module}._now", lambda: clock.now)
    monkeypatch.setattr(f"{module}.time.sleep", clock.sleep)
    return clock


def _booking_for(request, *, booking_id="b-1"):
    data = json.loads(request.content)
    return data | {"id": booking_id, "state": "CONFIRMED"}


@pytest.mark.parametrize(
    "outcome", ["found", "cancelled", "other_window", "rejected_read", "incomplete_read"]
)
def test_autobook_reconciles_before_another_post(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock, monkeypatch, outcome
):
    proposals_json.append(proposals_json[0] | {"bookeeId": "222"})
    _mock_search(respx_mock, poi_json, proposals_json)
    bookings = respx_mock.get(f"{BASE_URL}/bookings")
    post = respx_mock.post(f"{BASE_URL}/bookings")
    events = []
    notices = []

    def lost_response(request):
        events.append("post")
        raise httpx.ReadTimeout("response lost")

    def reconcile(request):
        events.append("list")
        if outcome == "rejected_read":
            return httpx.Response(403)
        book = _booking_for(post.calls[0].request)
        if outcome == "cancelled":
            book["state"] = "CANCELLED"
        elif outcome == "other_window":
            book["timeRange"] = {
                "start": iso_utc(clock.after(3600)),
                "end": iso_utc(clock.after(3660)),
            }
        elif outcome == "incomplete_read":
            book.pop("timeRange")
        return httpx.Response(200, json=[book])

    def complete(request):
        events.append("post")
        return httpx.Response(201, json=_booking_for(request, booking_id="b-2"))

    bookings.side_effect = [httpx.Response(200, json=[]), reconcile]
    post.side_effect = [lost_response, complete]
    monkeypatch.setattr(
        "teilauto.cli.autobook.send_all", lambda _, title, body: notices.append(body) or []
    )
    result = runner.invoke(cli, ["autobook", "--yes", "--json"])
    data = json.loads(result.stdout)
    if outcome in ("cancelled", "other_window"):
        assert events == ["post", "list", "post"]
        assert [json.loads(call.request.content)["bookeeId"] for call in post.calls] == [
            "111",
            "222",
        ]
    else:
        assert events == ["post", "list"]
    if outcome in ("rejected_read", "incomplete_read"):
        assert data["status"] == "unknown"
        assert data["booking"] is None
        assert result.exception.exit_code == 1
        assert "Booking outcome unknown for VW Polo" in notices[-1]
    else:
        assert result.exit_code == 0
        assert data["status"] == "booked"
        assert data["booking"]["id"] == ("b-1" if outcome == "found" else "b-2")


@pytest.mark.parametrize("earlier", ["--deadline", "--until"])
def test_autobook_does_not_post_after_a_slow_poll_crosses_earlier_cutoff(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock, earlier
):
    proposals = _mock_search(respx_mock, poi_json, proposals_json)

    def slow(request):
        clock.advance(10)
        return httpx.Response(200, json=covering_proposals(proposals_json, request))

    proposals.side_effect = slow
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(200, json={"id": "too late"})
    later = "--until" if earlier == "--deadline" else "--deadline"
    flags = [earlier, clock.after(5).isoformat(), later, clock.after(20).isoformat()]
    result = runner.invoke(cli, ["autobook", "--yes", "--json", *flags])
    assert not post.called
    assert proposals.call_count == 1
    assert result.exception.exit_code == 2


def test_autobook_books_only_within_the_checked_window(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock
):
    proposals = _mock_search(respx_mock, poi_json, proposals_json)

    def slow(request):
        clock.advance(15)
        return httpx.Response(200, json=covering_proposals(proposals_json, request))

    proposals.side_effect = slow
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "within window"})
    result = runner.invoke(cli, ["autobook", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    requested = proposals.calls.last.request.url.params
    booked = json.loads(post.calls.last.request.content)["timeRange"]
    assert booked["start"] == iso_utc(clock.now) > requested["start"]
    assert booked["end"] == requested["end"]


def test_autobook_never_sends_zero_length_wire_window(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock
):
    proposals = _mock_search(respx_mock, poi_json, proposals_json)

    def almost_expired(request):
        clock.advance(2)
        return httpx.Response(200, json=covering_proposals(proposals_json, request))

    proposals.side_effect = almost_expired
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "too late"})
    result = runner.invoke(
        cli, ["autobook", "--yes", "--json", "--until", clock.after(2.5).isoformat()]
    )
    assert not post.called
    assert result.exception.exit_code == 2


def test_autobook_does_not_poll_when_until_is_in_current_wire_second(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock
):
    _mock_search(respx_mock, poi_json, proposals_json)
    result = runner.invoke(
        cli, ["autobook", "--yes", "--json", "--until", clock.after(0.5).isoformat()]
    )
    assert not respx_mock.calls
    assert json.loads(result.stdout)["status"] == "error"
    assert result.exception.exit_code == 1


def test_autobook_duration_is_elapsed_time_across_dst(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock
):
    clock.now = datetime(2026, 3, 29, 1, 45, tzinfo=ZoneInfo("Europe/Berlin"))
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "b-1"})
    result = runner.invoke(cli, ["autobook", "--yes", "--json", "--for", "2h"])
    assert result.exit_code == 0, result.output
    assert json.loads(post.calls.last.request.content)["timeRange"] == {
        "start": "2026-03-29T00:45:00.000Z",
        "end": "2026-03-29T02:45:00.000Z",
    }


@pytest.mark.parametrize("first_status", [409, 502])
def test_autobook_distance_order_and_attempt_cap_across_reappearances(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock, first_status
):
    near = poi_json[0]["places"][0]
    far = near | {
        "geoCoordinate": {"latitude": 51.347, "longitude": 12.383},
        "bookees": [near["bookees"].pop()],
    }
    poi_json[0]["places"].insert(0, far)
    polls = iter([["111"], ["111", "222"], [], ["111"], [], ["111", "222"]])
    proposals = _mock_search(respx_mock, poi_json, proposals_json)

    def fetch(request):
        entries = [proposals_json[0] | {"bookeeId": car_id} for car_id in next(polls)]
        return httpx.Response(200, json=covering_proposals(entries, request))

    proposals.side_effect = fetch
    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        side_effect=[httpx.Response(first_status)] + [httpx.Response(409) for _ in range(5)]
    )
    result = runner.invoke(
        cli, ["autobook", "--yes", "--json", "--deadline", clock.after(610).isoformat()]
    )
    assert result.exception.exit_code == 2
    assert [json.loads(call.request.content)["bookeeId"] for call in post.calls] == [
        "111",
        "111",
        "222",
        "111",
        "222",
    ]
    assert respx_mock.get(f"{BASE_URL}/bookings").call_count == (2 if first_status == 502 else 1)


def test_autobook_stops_after_post_rate_limit_and_keeps_attempts(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock
):
    proposals_json.append(proposals_json[0] | {"bookeeId": "222"})
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings")
    post.side_effect = [httpx.Response(429, headers={"Retry-After": "210"}) for _ in range(3)] + [
        httpx.Response(201, json={"id": "b-1"})
    ]
    result = runner.invoke(cli, ["autobook", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    assert clock.sleeps == [210, 210, 210]
    assert [json.loads(call.request.content)["bookeeId"] for call in post.calls] == ["111"] * 4


def test_autobook_reports_failed_polling_at_cutoff(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock
):
    proposals = _mock_search(respx_mock, poi_json, proposals_json)
    proposals.respond(429, headers={"Retry-After": "600"})
    result = runner.invoke(
        cli, ["autobook", "--yes", "--json", "--deadline", clock.after(20).isoformat()]
    )
    assert proposals.call_count == 1
    assert clock.sleeps == []
    assert result.exception.exit_code == 1
    assert "no successful poll before the deadline" in str(result.exception).lower()


def test_autobook_notifies_on_expired_login(
    runner, logged_in, respx_mock, poi_json, proposals_json, monkeypatch
):
    _mock_search(respx_mock, poi_json, proposals_json)
    respx_mock.post(f"{BASE_URL}/bookings").respond(401)
    notices = []
    monkeypatch.setattr(
        "teilauto.cli.autobook.send_all", lambda _, title, body: notices.append(title) or []
    )
    result = runner.invoke(cli, ["autobook", "--yes", "--json"])
    assert isinstance(result.exception, AuthRequiredError)
    assert notices[-1] == "Autobook stopped: login expired"


@pytest.mark.parametrize("expires_during_poll", [False, True])
def test_autobook_stops_when_stored_token_expires(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock, monkeypatch, expires_during_poll
):
    clock.now = datetime(2099, 1, 1, tzinfo=timezone.utc)
    tokenstore.save_token(tokenstore.StoredToken("token", clock.after(5).isoformat(), None))
    proposals = _mock_search(respx_mock, poi_json, proposals_json)

    def fetch(request):
        if expires_during_poll:
            clock.advance(5)
        matches = proposals_json if expires_during_poll else []
        return httpx.Response(200, json=covering_proposals(matches, request))

    proposals.side_effect = fetch
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "too late"})
    notices = []
    monkeypatch.setattr(
        "teilauto.cli.autobook.send_all", lambda _, title, body: notices.append(title) or []
    )
    result = runner.invoke(
        cli,
        [
            "autobook",
            "--yes",
            "--json",
            "--interval",
            "15",
            "--deadline",
            clock.after(40).isoformat(),
        ],
    )
    assert proposals.call_count == 1
    assert not post.called
    assert isinstance(result.exception, AuthRequiredError)
    assert str(result.exception) == "Token expired."
    assert notices[-1] == "Autobook stopped: login expired"


@pytest.mark.parametrize("flags", [["--interval", "0"], ["--min-fuel", "nan"], ["--for", "0"]])
def test_autobook_rejects_bad_options(runner, isolated_config, flags):
    result = runner.invoke(cli, ["autobook", "--yes", *flags])
    assert result.exit_code == 2


def test_autobook_shows_resolved_dates_in_confirmation(runner, logged_in, clock, monkeypatch):
    clock.now = datetime(2026, 12, 10, 19).astimezone(timezone.utc)
    monkeypatch.setattr(
        "teilauto.cli.autobook.parse_time",
        lambda text: parse_time(text, now=clock.now.astimezone()),
    )
    result = runner.invoke(
        cli, ["autobook", "--until", "18:00", "--deadline", "17:00"], input="n\n"
    )
    for hhmm in ("18:00", "17:00"):
        resolved = parse_time(hhmm, now=clock.now.astimezone())
        assert f"{resolved:%A %Y-%m-%d %H:%M} {resolved.isoformat()[-6:]}" in result.stdout
    assert result.stdout.count("(tomorrow)") == 2
    assert "existing bookings" in result.stdout


def test_autobook_displays_api_car_and_notifier_markup_literally(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock, monkeypatch
):
    poi_json[0]["places"][0]["bookees"][0]["displayName"] = "VW Polo [/car-name]"
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings")
    post.side_effect = [
        httpx.Response(409, text="[/api-error]"),
        httpx.Response(201, json={"id": "[/booking-id]"}),
    ]
    monkeypatch.setattr("teilauto.cli.autobook.send_all", lambda *args: ["[/notifier]"])
    result = runner.invoke(cli, ["autobook", "--yes"])
    assert result.exit_code == 0, result.output
    assert "[/car-name]" in result.stdout
    assert "[/booking-id]" in result.stdout
    assert "[/notifier]" in result.stderr
    assert "[/api-error]" in result.stderr


def test_autobook_strips_terminal_control_chars(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock, monkeypatch
):
    poi_json[0]["places"][0]["bookees"][0]["displayName"] = "VW \x1b[31mPolo\x07\x9b2J"
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings")
    post.side_effect = [
        httpx.Response(409, text="taken \x1b]0;pwned\x07"),
        httpx.Response(201, json={"id": "b-\x1b[2J1"}),
    ]
    monkeypatch.setattr("teilauto.cli.autobook.send_all", lambda *args: ["bad \x9b2J"])
    result = runner.invoke(cli, ["autobook", "--yes"])
    assert result.exit_code == 0, result.output
    for ch in ("\x1b", "\x07", "\x9b"):
        assert ch not in result.stdout
        assert ch not in result.stderr


def test_autobook_emits_booking_before_notification(
    runner, logged_in, respx_mock, poi_json, proposals_json, monkeypatch
):
    _mock_search(respx_mock, poi_json, proposals_json)
    respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "b-1"})

    def interrupt(_, title, body):
        if title == "Car booked":
            raise KeyboardInterrupt
        return []

    monkeypatch.setattr("teilauto.cli.autobook.send_all", interrupt)
    result = runner.invoke(cli, ["autobook", "--yes", "--json"])
    assert json.loads(result.stdout)["booking"]["id"] == "b-1"


@pytest.mark.parametrize("interrupt_notification", [False, True])
def test_autobook_prints_unknown_outcome_before_notification(
    logged_in, respx_mock, poi_json, proposals_json, monkeypatch, capsys, interrupt_notification
):
    poi_json[0]["places"][0]["bookees"][0]["displayName"] = "VW Polo [/car-name]"
    _mock_search(respx_mock, poi_json, proposals_json)
    respx_mock.get(f"{BASE_URL}/bookings").mock(
        side_effect=[httpx.Response(200, json=[]), httpx.Response(403)]
    )
    respx_mock.post(f"{BASE_URL}/bookings").respond(502)
    monkeypatch.setattr(sys, "argv", ["teilauto", "autobook", "--yes"])
    terminal_before_notification = []

    def interrupt(_, title, body):
        if title == "Autobook stopped":
            terminal_before_notification.append(capsys.readouterr().err)
            if interrupt_notification:
                raise KeyboardInterrupt
        return []

    monkeypatch.setattr("teilauto.cli.autobook.send_all", interrupt)
    with pytest.raises(SystemExit) as raised:
        main()
    assert raised.value.code == (130 if interrupt_notification else 1)
    (before_notification,) = terminal_before_notification
    assert "Booking outcome unknown for VW Polo [/car-name]" in before_notification
    assert "The booking may exist." in before_notification
    assert "Booking outcome unknown" not in capsys.readouterr().err


def test_autobook_requires_explicit_override_for_existing_booking(
    runner, logged_in, respx_mock, poi_json, proposals_json, bookings_json
):
    proposals = _mock_search(respx_mock, poi_json, proposals_json)
    preflight = respx_mock.get(f"{BASE_URL}/bookings").mock(
        side_effect=[httpx.Response(200, json=bookings_json), httpx.Response(403)]
    )
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "b-2"})
    result = runner.invoke(cli, ["autobook", "--yes"])
    assert result.exception.exit_code == 1
    assert "b-1" in str(result.exception)
    assert not proposals.called
    assert not post.called
    override = runner.invoke(cli, ["autobook", "--yes", "--allow-existing", "--json"])
    assert override.exit_code == 0, override.output
    assert preflight.call_count == 1
    assert post.call_count == 1


def test_autobook_unknown_car_stops_without_reconciliation(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock
):
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(404)
    result = runner.invoke(cli, ["autobook", "--yes", "--deadline", clock.after(10).isoformat()])
    assert isinstance(result.exception, NotFoundError)
    assert result.exception.exit_code == 4
    assert post.call_count == 1
    assert respx_mock.get(f"{BASE_URL}/bookings").call_count == 1


def test_autobook_excludes_cancelled_bookings_from_preflight(
    runner, logged_in, respx_mock, poi_json, proposals_json, bookings_json
):
    _mock_search(respx_mock, poi_json, proposals_json)
    respx_mock.get(f"{BASE_URL}/bookings").respond(
        200, json=[bookings_json[0] | {"state": "CANCELED"}, bookings_json[1]]
    )
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "b-2"})
    result = runner.invoke(cli, ["autobook", "--yes"])
    assert result.exit_code == 0, result.output
    assert post.call_count == 1


def test_autobook_holds_lock_through_notification_and_releases_it(
    runner, logged_in, respx_mock, poi_json, proposals_json, monkeypatch
):
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "b-1"})
    overlap = []

    def notify(_, title, body):
        if title == "Car booked" and not overlap:
            overlap.append(None)
            overlap[0] = runner.invoke(cli, ["autobook", "--yes", "--json"])
        return []

    monkeypatch.setattr("teilauto.cli.autobook.send_all", notify)
    result = runner.invoke(cli, ["autobook", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    assert post.call_count == 1
    assert overlap[0].exception.exit_code == 1
    assert "Another autobook is already running" in str(overlap[0].exception)
    assert runner.invoke(cli, ["autobook", "--yes", "--json"]).exit_code == 0


def test_autobook_cannot_book_car_without_coordinates(
    runner, logged_in, respx_mock, poi_json, proposals_json, clock
):
    del poi_json[0]["places"][0]["geoCoordinate"]
    _mock_search(respx_mock, poi_json, proposals_json)
    post = respx_mock.post(f"{BASE_URL}/bookings").respond(201, json={"id": "must not book"})
    result = runner.invoke(
        cli, ["autobook", "--yes", "--json", "--deadline", clock.after(15).isoformat()]
    )
    assert not post.called
    assert json.loads(result.stdout)["status"] == "no_match"
    assert result.exception.exit_code == 2


@pytest.mark.parametrize("abort_confirmation", [False, True])
def test_autobook_closes_notifiers(
    runner, isolated_config, respx_mock, poi_json, proposals_json, monkeypatch, abort_confirmation
):
    class Notifier:
        name = "test"
        closed = False

        def send(self, title, message):
            pass

        def close(self):
            self.closed = True

    notifier = Notifier()
    _mock_search(respx_mock, poi_json, proposals_json)
    monkeypatch.setattr("teilauto.cli.autobook.build_notifiers", lambda settings: [notifier])
    args = ["autobook", "--dry-run"]
    if not abort_confirmation:
        args.append("--yes")
    result = runner.invoke(cli, args, input="n\n")
    assert result.exit_code == int(abort_confirmation), result.output
    assert notifier.closed
