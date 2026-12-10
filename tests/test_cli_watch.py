from __future__ import annotations

import httpx
import pytest

from conftest import covering_proposals
from teilauto.api.client import BASE_URL
from teilauto.cli import cli


class StopLoop(Exception):
    """Raised by the fake sleeper to end the infinite watch loop in tests.

    (Not KeyboardInterrupt: CliRunner only catches Exception subclasses.)
    """


@pytest.fixture
def one_cycle(monkeypatch):
    """Let the watch loop run exactly one poll, then stop it."""

    def fake_sleep(seconds):
        raise StopLoop

    monkeypatch.setattr("teilauto.cli.watch.time.sleep", fake_sleep)


def _mock_search(respx_mock, poi_json, proposals_json):
    respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(
        return_value=httpx.Response(200, json=poi_json)
    )
    respx_mock.get(f"{BASE_URL}/bookingproposals").mock(
        side_effect=lambda request: httpx.Response(
            200, json=covering_proposals(proposals_json, request)
        )
    )


def test_watch_prints_status_and_new_car(
    runner, isolated_config, respx_mock, poi_json, proposals_json, one_cycle
):
    _mock_search(respx_mock, poi_json, proposals_json)
    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, StopLoop)
    # click >= 8.2: result.output is stdout only; warnings go to result.stderr
    assert "bookable" in result.output
    assert "VW Polo" in result.output
    assert "no notification channels" in result.stderr.lower()


def test_watch_notifies_via_ntfy(
    runner, isolated_config, respx_mock, monkeypatch, poi_json, proposals_json, one_cycle
):
    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "ntfy")
    monkeypatch.setenv("TEILAUTO_NOTIFY_NTFY_TOPIC", "t")
    _mock_search(respx_mock, poi_json, proposals_json)
    ntfy_route = respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(200))
    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, StopLoop)
    # startup message + one new car
    assert ntfy_route.call_count == 2


def test_watch_reports_failing_startup_notification(
    runner, isolated_config, respx_mock, monkeypatch, poi_json, proposals_json, one_cycle
):
    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "ntfy")
    monkeypatch.setenv("TEILAUTO_NOTIFY_NTFY_TOPIC", "t")
    _mock_search(respx_mock, poi_json, proposals_json)
    respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(500))
    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, StopLoop)
    assert "notify failed" in result.stderr


def test_watch_notifies_before_reraising_auth_error(
    runner, isolated_config, respx_mock, monkeypatch
):
    from teilauto.api.errors import AuthRequiredError

    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "ntfy")
    monkeypatch.setenv("TEILAUTO_NOTIFY_NTFY_TOPIC", "t")
    respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(return_value=httpx.Response(401))
    ntfy_route = respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(200))
    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, AuthRequiredError)
    # 1 startup + 1 auth-stopped notification
    assert ntfy_route.call_count == 2
    assert "auth" in ntfy_route.calls.last.request.content.decode().lower() or (
        "token" in ntfy_route.calls.last.request.content.decode().lower()
    )


@pytest.mark.parametrize(
    "args",
    [
        ["watch", "--interval", "0"],
        ["watch", "--interval", "14"],
        ["watch", "--window", "0"],
        ["watch", "--radius", "-10"],
        ["watch", "--min-fuel", "105"],
        ["watch", "--min-fuel", "nan"],
    ],
)
def test_watch_rejects_invalid_options(runner, isolated_config, one_cycle, args):
    result = runner.invoke(cli, args)
    assert result.exit_code == 2


def test_cars_list_rejects_invalid_options(runner, isolated_config):
    for args in [
        ["cars", "list", "--radius", "-1"],
        ["cars", "list", "--min-fuel", "-5"],
        ["cars", "list", "--min-fuel", "150"],
        ["cars", "list", "--for", "0"],
    ]:
        result = runner.invoke(cli, args)
        assert result.exit_code == 2, (args, result.output)


def test_watch_escapes_rich_markup_in_errors_and_car_names(
    runner, isolated_config, respx_mock, poi_json, proposals_json, one_cycle
):
    import copy

    pois = copy.deepcopy(poi_json)
    pois[0]["places"][0]["bookees"][0]["displayName"] = "VW [/green]Polo"
    _mock_search(respx_mock, pois, proposals_json)
    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, StopLoop)
    assert "VW [/green]Polo" in result.output

    # Poll error containing closing markup tag must not raise MarkupError
    respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(
        return_value=httpx.Response(500, text="oops [/red] server")
    )
    result_err = runner.invoke(cli, ["watch"])
    assert isinstance(result_err.exception, StopLoop)
    assert "poll failed" in result_err.stderr


def test_watch_batches_multiple_new_cars_into_one_notification(
    runner, isolated_config, respx_mock, monkeypatch, poi_json, proposals_json, one_cycle
):
    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "ntfy")
    monkeypatch.setenv("TEILAUTO_NOTIFY_NTFY_TOPIC", "t")
    two_proposals = [
        proposals_json[0],
        {**proposals_json[0], "bookeeId": "222"},
    ]
    _mock_search(respx_mock, poi_json, two_proposals)
    ntfy_route = respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(200))
    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, StopLoop)
    # 1 startup + 1 batched message for BOTH new cars (not 3!)
    assert ntfy_route.call_count == 2
    body = ntfy_route.calls.last.request.content.decode()
    assert "VW Polo" in body
    assert "VW Golf" in body


def test_watch_quiet_suppresses_per_tick_output(
    runner, isolated_config, respx_mock, poi_json, proposals_json, one_cycle
):
    _mock_search(respx_mock, poi_json, proposals_json)
    result = runner.invoke(cli, ["-q", "watch"])
    assert isinstance(result.exception, StopLoop)
    assert result.output == ""


def test_watch_splits_huge_telegram_batch_within_4096_limit(
    runner, isolated_config, respx_mock, monkeypatch, one_cycle
):
    from urllib.parse import parse_qs

    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "telegram")
    monkeypatch.setenv("TEILAUTO_NOTIFY_TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("TEILAUTO_TG_BOT_TOKEN", "TOK")

    bookees = [
        {
            "id": str(1000 + i),
            "displayName": f"CityFlitzer Long Display Name {i:02d}",
            "licenseNumber": f"L-CF {1000 + i}",
            "fuelLevel": 80,
            "bookeeType": {"name": "cityFlitzer"},
        }
        for i in range(60)
    ]
    pois = [
        {
            "id": "poi-big",
            "places": [
                {
                    "id": "place-big",
                    "name": "Very Long Street Address In Central Leipzig Number 123",
                    "geoCoordinate": {"latitude": 51.3455, "longitude": 12.3821},
                    "bookees": bookees,
                }
            ],
        }
    ]
    proposals = [{"bookeeId": b["id"], "timeRange": {}} for b in bookees]
    _mock_search(respx_mock, pois, proposals)
    tg_route = respx_mock.post("https://api.telegram.org/botTOK/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )

    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, StopLoop)
    # 1 startup message + at least 2 chunked car-batch messages
    assert tg_route.call_count >= 3
    alert_calls = tg_route.calls[1:]
    seen_cars: list[str] = []
    for call in alert_calls:
        text = parse_qs(call.request.content.decode())["text"][0]
        assert len(text) <= 4096
        assert text.startswith("60 CityFlitzers available\n")
        seen_cars.extend(text.split("\n")[1:])
    assert len(seen_cars) == 60
    for i in range(60):
        assert any(f"L-CF {1000 + i}" in line for line in seen_cars)


def test_watch_stops_with_auth_notification_when_token_expires_mid_run(
    runner, isolated_config, respx_mock, monkeypatch, poi_json, proposals_json
):
    from teilauto.api.errors import AuthRequiredError
    from teilauto.core import tokenstore
    from teilauto.core.tokenstore import StoredToken

    monkeypatch.setenv("TEILAUTO_NOTIFY_CHANNELS", "ntfy")
    monkeypatch.setenv("TEILAUTO_NOTIFY_NTFY_TOPIC", "t")
    tokenstore.save_token(
        StoredToken(id="tok-live", expiry="2099-01-01T00:00:00.000Z", customer_id="cust-9")
    )

    state = {"expired": False, "sleeps": 0}
    monkeypatch.setattr(StoredToken, "is_expired", lambda self, now=None: state["expired"])

    def expire_on_sleep(_seconds):
        state["sleeps"] += 1
        if state["sleeps"] >= 2:
            raise StopLoop
        state["expired"] = True

    monkeypatch.setattr("teilauto.cli.watch.time.sleep", expire_on_sleep)

    poi_route = respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(
        return_value=httpx.Response(200, json=poi_json)
    )
    respx_mock.get(f"{BASE_URL}/bookingproposals").mock(
        side_effect=lambda req: httpx.Response(200, json=covering_proposals(proposals_json, req))
    )
    ntfy_route = respx_mock.post("https://ntfy.sh/t").mock(return_value=httpx.Response(200))

    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, AuthRequiredError)
    assert result.exception.exit_code == 3
    assert poi_route.call_count == 1  # never polled a second time with an expired token
    assert "authorization" in {k.lower() for k in poi_route.calls.last.request.headers}
    last_req = ntfy_route.calls.last.request
    assert last_req.headers["title"] == "teilauto watch stopped"
    assert "expired" in last_req.content.decode().lower()


def test_watch_with_already_expired_token_runs_anonymously(
    runner, isolated_config, respx_mock, poi_json, proposals_json, one_cycle
):
    from teilauto.core import tokenstore
    from teilauto.core.tokenstore import StoredToken

    tokenstore.save_token(
        StoredToken(id="tok-old", expiry="2020-01-01T00:00:00.000Z", customer_id="cust-9")
    )
    poi_route = respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(
        return_value=httpx.Response(200, json=poi_json)
    )
    respx_mock.get(f"{BASE_URL}/bookingproposals").mock(
        side_effect=lambda req: httpx.Response(200, json=covering_proposals(proposals_json, req))
    )

    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, StopLoop)
    assert poi_route.call_count == 1
    assert "authorization" not in {k.lower() for k in poi_route.calls.last.request.headers}


def test_watch_strips_terminal_control_chars(
    runner, isolated_config, respx_mock, poi_json, proposals_json, one_cycle
):
    import copy

    pois = copy.deepcopy(poi_json)
    pois[0]["places"][0]["bookees"][0]["displayName"] = "VW \x1b[31mPolo\x07\x9b2J"
    _mock_search(respx_mock, pois, proposals_json)
    result = runner.invoke(cli, ["watch"])
    assert isinstance(result.exception, StopLoop)
    for ch in ("\x1b", "\x07", "\x9b"):
        assert ch not in result.output
