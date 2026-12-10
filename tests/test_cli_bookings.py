from __future__ import annotations

import json

import httpx

from teilauto.api.client import BASE_URL
from teilauto.cli import cli


def test_bookings_require_auth(runner, isolated_config):
    result = runner.invoke(cli, ["bookings", "list"])
    assert result.exit_code != 0
    assert isinstance(result.exception, Exception)


def test_bookings_list_hides_past_by_default(runner, logged_in, respx_mock, bookings_json):
    respx_mock.get(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json)
    )
    result = runner.invoke(cli, ["bookings", "list", "--json"])
    assert result.exit_code == 0, result.output
    ids = [b["id"] for b in json.loads(result.output)]
    assert ids == ["b-1"]  # b-0 ended 2026-07-01, before "now" (2026-07-12+)


def test_bookings_list_all(runner, logged_in, respx_mock, bookings_json):
    respx_mock.get(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json)
    )
    result = runner.invoke(cli, ["bookings", "list", "--all", "--json"])
    assert len(json.loads(result.output)) == 2


def test_bookings_show(runner, logged_in, respx_mock, bookings_json):
    respx_mock.get(f"{BASE_URL}/bookings/b-1").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    result = runner.invoke(cli, ["bookings", "show", "b-1"])
    assert result.exit_code == 0
    assert "b-1" in result.output


def test_create_prompts_and_books(
    runner, logged_in, respx_mock, poi_json, prices_json, bookings_json
):
    bookee = poi_json[0]["places"][0]["bookees"][0] | {"place": poi_json[0]["places"][0]}
    respx_mock.get(f"{BASE_URL}/bookees/111").mock(return_value=httpx.Response(200, json=bookee))
    respx_mock.get(f"{BASE_URL}/prices").mock(return_value=httpx.Response(200, json=prices_json))
    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    result = runner.invoke(cli, ["bookings", "create", "111", "--for", "1h"], input="y\n")
    assert result.exit_code == 0, result.output
    assert post.called
    assert "Booked" in result.output


def test_create_aborts_on_no(runner, logged_in, respx_mock, poi_json, prices_json):
    bookee = poi_json[0]["places"][0]["bookees"][0] | {"place": poi_json[0]["places"][0]}
    respx_mock.get(f"{BASE_URL}/bookees/111").mock(return_value=httpx.Response(200, json=bookee))
    respx_mock.get(f"{BASE_URL}/prices").mock(return_value=httpx.Response(200, json=prices_json))
    post = respx_mock.post(f"{BASE_URL}/bookings")
    result = runner.invoke(cli, ["bookings", "create", "111", "--for", "1h"], input="n\n")
    assert result.exit_code != 0
    assert not post.called


def test_create_json_yes_prints_single_json_document(
    runner, logged_in, respx_mock, poi_json, prices_json, bookings_json
):
    bookee = poi_json[0]["places"][0]["bookees"][0] | {"place": poi_json[0]["places"][0]}
    respx_mock.get(f"{BASE_URL}/bookees/111").mock(return_value=httpx.Response(200, json=bookee))
    respx_mock.get(f"{BASE_URL}/prices").mock(return_value=httpx.Response(200, json=prices_json))
    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    result = runner.invoke(cli, ["bookings", "create", "111", "--for", "1h", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    assert post.called
    data = json.loads(result.stdout)
    assert data["id"] == "b-1"


def test_create_json_without_yes_is_rejected(runner, logged_in):
    result = runner.invoke(cli, ["bookings", "create", "111", "--for", "1h", "--json"])
    assert result.exit_code == 2
    assert "--yes" in result.stderr


def test_cancel_with_yes(runner, logged_in, respx_mock):
    route = respx_mock.delete(f"{BASE_URL}/bookings/b-1").mock(return_value=httpx.Response(204))
    result = runner.invoke(cli, ["bookings", "cancel", "b-1", "--yes"])
    assert result.exit_code == 0, result.output
    assert route.called
    assert "cancelled" in result.output.lower()


def test_create_confirmation_panel_includes_date_and_utc_offset(
    runner, logged_in, respx_mock, poi_json, prices_json
):
    import re

    bookee = poi_json[0]["places"][0]["bookees"][0] | {"place": poi_json[0]["places"][0]}
    respx_mock.get(f"{BASE_URL}/bookees/111").mock(return_value=httpx.Response(200, json=bookee))
    respx_mock.get(f"{BASE_URL}/prices").mock(return_value=httpx.Response(200, json=prices_json))
    result = runner.invoke(
        cli,
        ["bookings", "create", "111", "--from", "2027-03-28T01:30+01:00", "--for", "2h"],
        input="n\n",
    )
    # Confirmation panel must render date + UTC offset (+HH:MM / -HH:MM)
    offsets = re.findall(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} [+-]\d{2}:\d{2}", result.output)
    assert len(offsets) >= 2, result.output


def test_bookings_list_handles_naive_end_timestamp(runner, logged_in, respx_mock):
    payload = [
        {
            "id": "b-naive-past",
            "bookeeId": "111",
            "state": "FINISHED",
            "timeRange": {"start": "2020-01-01T10:00:00", "end": "2020-01-01T11:00:00"},
        },
        {
            "id": "b-naive-future",
            "bookeeId": "111",
            "state": "CONFIRMED",
            "timeRange": {"start": "2099-01-01T10:00:00", "end": "2099-01-01T11:00:00"},
        },
    ]
    respx_mock.get(f"{BASE_URL}/bookings").mock(return_value=httpx.Response(200, json=payload))
    result = runner.invoke(cli, ["bookings", "list", "--json"])
    assert result.exit_code == 0, result.output
    ids = [b["id"] for b in json.loads(result.output)]
    assert ids == ["b-naive-future"]


def test_create_shows_48h_cap_label_and_handles_missing_currency(
    runner, logged_in, respx_mock, poi_json
):
    bookee = poi_json[0]["places"][0]["bookees"][0] | {"place": poi_json[0]["places"][0]}
    respx_mock.get(f"{BASE_URL}/bookees/111").mock(return_value=httpx.Response(200, json=bookee))
    respx_mock.get(f"{BASE_URL}/prices").mock(
        return_value=httpx.Response(200, json=[{"gross": {"amount": 490}}])
    )
    result = runner.invoke(cli, ["bookings", "create", "111", "--for", "1h"], input="n\n")
    assert "estimate (48 h cap)" in result.output
    assert "4.90" in result.output
    assert "None" not in result.output


def test_create_json_skips_get_car_and_prices(runner, logged_in, respx_mock, bookings_json):
    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    # Neither /bookees/111 nor /prices is mocked — calling either would fail under respx
    result = runner.invoke(cli, ["bookings", "create", "111", "--for", "1h", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    assert post.called
    assert json.loads(result.stdout)["id"] == "b-1"


def test_create_from_now_recomputes_start_after_prompt(
    runner, logged_in, respx_mock, monkeypatch, poi_json, prices_json, bookings_json
):
    import sys
    from datetime import datetime, timedelta, timezone

    bookee = poi_json[0]["places"][0]["bookees"][0] | {"place": poi_json[0]["places"][0]}
    respx_mock.get(f"{BASE_URL}/bookees/111").mock(return_value=httpx.Response(200, json=bookee))
    respx_mock.get(f"{BASE_URL}/prices").mock(return_value=httpx.Response(200, json=prices_json))
    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )

    bookings_mod = sys.modules["teilauto.cli.bookings"]
    t1 = datetime(2027, 6, 10, 12, 0, tzinfo=timezone.utc)
    t2 = datetime(2027, 6, 10, 12, 5, tzinfo=timezone.utc)
    times = iter([t1, t2])
    monkeypatch.setattr(bookings_mod, "_now_local", lambda: next(times))

    result = runner.invoke(cli, ["bookings", "create", "111", "--for", "1h"], input="y\n")
    assert result.exit_code == 0, result.output
    body = json.loads(post.calls.last.request.content)
    sent_start = datetime.fromisoformat(body["timeRange"]["start"].replace("Z", "+00:00"))
    sent_end = datetime.fromisoformat(body["timeRange"]["end"].replace("Z", "+00:00"))
    assert sent_start == t2
    assert sent_end - sent_start == timedelta(hours=1)

    # Also with --until: keeps the same end, advances start to post-prompt now
    times2 = iter([t1, t2])
    monkeypatch.setattr(bookings_mod, "_now_local", lambda: next(times2))
    result2 = runner.invoke(
        cli, ["bookings", "create", "111", "--until", "2027-06-10T14:00:00Z"], input="y\n"
    )
    assert result2.exit_code == 0, result2.output
    body2 = json.loads(post.calls.last.request.content)
    sent_start2 = datetime.fromisoformat(body2["timeRange"]["start"].replace("Z", "+00:00"))
    sent_end2 = datetime.fromisoformat(body2["timeRange"]["end"].replace("Z", "+00:00"))
    assert sent_start2 == t2
    assert sent_end2 == datetime(2027, 6, 10, 14, 0, tzinfo=timezone.utc)


def test_cancel_shows_booking_details_before_confirming(
    runner, logged_in, respx_mock, bookings_json
):
    get_route = respx_mock.get(f"{BASE_URL}/bookings/b-1").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    del_route = respx_mock.delete(f"{BASE_URL}/bookings/b-1").mock(return_value=httpx.Response(204))
    result = runner.invoke(cli, ["bookings", "cancel", "b-1"], input="y\n")
    assert result.exit_code == 0, result.output
    assert get_route.called
    assert del_route.called
    assert "111" in result.output
    assert "2099-01-01" in result.output


def test_cancel_json_output_and_requires_yes(runner, logged_in, respx_mock):
    res_no_yes = runner.invoke(cli, ["bookings", "cancel", "b-1", "--json"])
    assert res_no_yes.exit_code == 2
    assert "--yes" in res_no_yes.stderr

    del_route = respx_mock.delete(f"{BASE_URL}/bookings/b-1").mock(return_value=httpx.Response(204))
    res_ok = runner.invoke(cli, ["bookings", "cancel", "b-1", "--yes", "--json"])
    assert res_ok.exit_code == 0, res_ok.output
    assert del_route.called
    data = json.loads(res_ok.stdout)
    assert data == {"id": "b-1", "cancelled": True}


def test_create_summer_date_from_winter_now_posts_summer_utc_offset(
    runner, logged_in, respx_mock, monkeypatch, bookings_json
):
    import os
    import sys
    import time
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    post = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    bookings_mod = sys.modules["teilauto.cli.bookings"]

    old_tz = os.environ.get("TZ")
    has_tzset = hasattr(time, "tzset")
    if has_tzset:
        os.environ["TZ"] = "Europe/Berlin"
        time.tzset()
        winter_now = datetime(2027, 1, 15, 10, 0, tzinfo=timezone(timedelta(hours=1)))
    else:
        winter_now = datetime(2027, 1, 15, 10, 0, tzinfo=ZoneInfo("Europe/Berlin"))

    try:
        monkeypatch.setattr(bookings_mod, "_now_local", lambda: winter_now)
        res = runner.invoke(
            cli,
            [
                "bookings",
                "create",
                "111",
                "--from",
                "2027-07-01T10:00",
                "--for",
                "2h",
                "--yes",
                "--json",
            ],
        )
        assert res.exit_code == 0, res.output
        body = json.loads(post.calls.last.request.content)
        assert body["timeRange"]["start"] == "2027-07-01T08:00:00.000Z"
        assert body["timeRange"]["end"] == "2027-07-01T10:00:00.000Z"

        res_gap = runner.invoke(
            cli,
            [
                "bookings",
                "create",
                "111",
                "--from",
                "2027-03-28T02:30",
                "--for",
                "1h",
                "--yes",
                "--json",
            ],
        )
        assert res_gap.exit_code == 2

        res_fold = runner.invoke(
            cli,
            [
                "bookings",
                "create",
                "111",
                "--from",
                "2027-10-31T02:30",
                "--for",
                "1h",
                "--yes",
                "--json",
            ],
        )
        assert res_fold.exit_code == 2
    finally:
        if has_tzset:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()


def test_create_from_now_post_prompt_rejects_same_second_window(
    runner, logged_in, respx_mock, monkeypatch, poi_json, prices_json
):
    import sys
    from datetime import datetime, timezone

    bookee = poi_json[0]["places"][0]["bookees"][0] | {"place": poi_json[0]["places"][0]}
    respx_mock.get(f"{BASE_URL}/bookees/111").mock(return_value=httpx.Response(200, json=bookee))
    respx_mock.get(f"{BASE_URL}/prices").mock(return_value=httpx.Response(200, json=prices_json))
    post = respx_mock.post(f"{BASE_URL}/bookings")

    bookings_mod = sys.modules["teilauto.cli.bookings"]
    t1 = datetime(2027, 6, 10, 12, 0, 0, 100_000, tzinfo=timezone.utc)
    t2 = datetime(2027, 6, 10, 12, 0, 1, 100_000, tzinfo=timezone.utc)
    times = iter([t1, t2])
    monkeypatch.setattr(bookings_mod, "_now_local", lambda: next(times))

    res = runner.invoke(
        cli, ["bookings", "create", "111", "--until", "2027-06-10T12:00:01.900Z"], input="y\n"
    )
    assert res.exit_code == 2
    assert not post.called
