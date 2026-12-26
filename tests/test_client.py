from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from teilauto.api.client import BASE_URL, CantamenClient, _retry_after, iso_utc
from teilauto.api.errors import (
    AmbiguousBookingError,
    ApiError,
    AuthRequiredError,
    NotFoundError,
    RateLimitedError,
    TeilautoError,
)

START = datetime(2026, 7, 12, 10, 0, tzinfo=timezone.utc)
END = datetime(2026, 7, 12, 10, 30, tzinfo=timezone.utc)


def test_iso_utc_formats_z():
    assert iso_utc(START) == "2026-07-12T10:00:00.000Z"


def test_iso_utc_pads_year_for_time_range_comparison():
    assert iso_utc(START.replace(year=999)) == "0999-07-12T10:00:00.000Z"


def test_points_of_interest_parses_cars(respx_mock, poi_json):
    route = respx_mock.get(f"{BASE_URL}/pointsofinterest").mock(
        return_value=httpx.Response(200, json=poi_json)
    )
    with CantamenClient() as client:
        cars = client.points_of_interest(lat=51.33, lng=12.39, radius_m=500, start=START, end=END)
    assert [c.id for c in cars] == ["111", "222", "333"]
    params = route.calls.last.request.url.params
    assert params["range"] == "500"
    assert params["start"] == "2026-07-12T10:00:00.000Z"
    assert route.calls.last.request.headers["x-api-key"]


def test_booking_proposals(respx_mock, proposals_json):
    respx_mock.get(f"{BASE_URL}/bookingproposals").mock(
        return_value=httpx.Response(200, json=proposals_json)
    )
    with CantamenClient() as client:
        props = client.booking_proposals(lat=51.33, lng=12.39, radius_m=500, start=START, end=END)
    assert props[0].bookee_id == "111"


def test_token_header_sent(respx_mock, bookings_json):
    route = respx_mock.get(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json)
    )
    with CantamenClient(token_id="tok-abc123") as client:
        bookings = client.list_bookings()
    assert len(bookings) == 2
    auth = route.calls.last.request.headers["authorization"]
    assert auth.startswith("Basic ")  # base64("tok-abc123:")
    assert auth == "Basic dG9rLWFiYzEyMzo="


def test_create_booking_body(respx_mock, bookings_json):
    route = respx_mock.post(f"{BASE_URL}/bookings").mock(
        return_value=httpx.Response(200, json=bookings_json[0])
    )
    with CantamenClient(token_id="t") as client:
        booking = client.create_booking("111", START, END)
    assert booking.id == "b-1"
    import json as jsonlib

    body = jsonlib.loads(route.calls.last.request.content)
    assert body == {
        "bookeeId": "111",
        "timeRange": {"start": "2026-07-12T10:00:00.000Z", "end": "2026-07-12T10:30:00.000Z"},
    }


def test_login_posts_credentials(respx_mock, token_json):
    route = respx_mock.post(f"{BASE_URL}/tokens").mock(
        return_value=httpx.Response(200, json=token_json)
    )
    with CantamenClient() as client:
        info = client.login("me@example.org", "secret")
    assert info.id == "tok-abc123"
    import json as jsonlib

    body = jsonlib.loads(route.calls.last.request.content)
    assert body["login"] == "me@example.org"
    assert body["provId"] == "118"
    assert body["storeLogin"] is True


def test_price_takes_first_list_item(respx_mock, prices_json):
    respx_mock.get(f"{BASE_URL}/prices").mock(return_value=httpx.Response(200, json=prices_json))
    with CantamenClient() as client:
        price = client.price("111", START, END)
    assert price.total == 4.90


def test_401_raises_auth_required(respx_mock):
    respx_mock.get(f"{BASE_URL}/bookings").mock(return_value=httpx.Response(401))
    with CantamenClient() as client, pytest.raises(AuthRequiredError):
        client.list_bookings()


def test_404_and_429(respx_mock):
    respx_mock.get(f"{BASE_URL}/bookees/nope").mock(return_value=httpx.Response(404))
    respx_mock.get(f"{BASE_URL}/prices").mock(return_value=httpx.Response(429))
    with CantamenClient() as client:
        with pytest.raises(NotFoundError):
            client.get_car("nope")
        with pytest.raises(RateLimitedError):
            client.price("111", START, END)


def test_retries_5xx_then_succeeds(respx_mock, proposals_json):
    route = respx_mock.get(f"{BASE_URL}/bookingproposals")
    route.side_effect = [httpx.Response(500), httpx.Response(200, json=proposals_json)]
    with CantamenClient(sleeper=lambda _: None) as client:
        props = client.booking_proposals(lat=1, lng=2, radius_m=3, start=START, end=END)
    assert len(props) == 1
    assert route.call_count == 2


def test_exhausted_retries_raise_api_error(respx_mock):
    respx_mock.get(f"{BASE_URL}/bookingproposals").mock(return_value=httpx.Response(502))
    with (
        CantamenClient(retries=1, sleeper=lambda _: None) as client,
        pytest.raises(ApiError, match="502"),
    ):
        client.booking_proposals(lat=1, lng=2, radius_m=3, start=START, end=END)


def test_login_providers_scoped_to_customer_login(respx_mock, providers_json):
    route = respx_mock.get(f"{BASE_URL}/providers").mock(
        return_value=httpx.Response(200, json=providers_json)
    )
    with CantamenClient() as client:
        providers = client.login_providers()
    assert [p.id for p in providers] == ["1", "19", "118"]
    assert providers[2].abbrev == "TAM"
    params = route.calls.last.request.url.params
    assert params["action"] == "CUSTOMER_LOGIN"


def test_custom_api_key_header(respx_mock, providers_json):
    route = respx_mock.get(f"{BASE_URL}/providers").mock(
        return_value=httpx.Response(200, json=providers_json)
    )
    with CantamenClient(api_key="my-key") as client:
        client.login_providers()
    assert route.calls.last.request.headers["x-api-key"] == "my-key"


def test_cancel_booking_deletes(respx_mock):
    route = respx_mock.delete(f"{BASE_URL}/bookings/b-1").mock(return_value=httpx.Response(204))
    with CantamenClient(token_id="t") as client:
        client.cancel_booking("b-1")
    assert route.called


@pytest.mark.parametrize(
    "reply",
    [
        httpx.ReadTimeout("response lost"),
        httpx.Response(502),
        httpx.Response(302, headers={"Location": "/bookings/1"}),
        httpx.Response(201),
        httpx.Response(204),
        httpx.Response(200, text="booking created"),
        httpx.Response(200, content=b"null"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"id": " "}),
        httpx.Response(200, json={"id": False}),
    ],
)
def test_create_booking_ambiguous_without_reposting(respx_mock, reply):
    route = respx_mock.post(f"{BASE_URL}/bookings")
    route.side_effect = [reply, httpx.Response(200, json={"id": "duplicate"})]
    with CantamenClient() as client, pytest.raises(TeilautoError) as raised:
        client.create_booking("111", START, END)
    assert isinstance(raised.value, AmbiguousBookingError)
    assert raised.value.exit_code == 1
    assert "teilauto bookings list" in raised.value.hint
    assert route.call_count == 1


@pytest.mark.parametrize("status", [400, 409, 422])
def test_create_booking_clear_rejection(respx_mock, status):
    route = respx_mock.post(f"{BASE_URL}/bookings").respond(status)
    with CantamenClient() as client, pytest.raises(ApiError) as raised:
        client.create_booking("111", START, END)
    assert type(raised.value) is ApiError
    assert route.call_count == 1


def test_create_booking_unknown_car_raises_not_found(respx_mock):
    route = respx_mock.post(f"{BASE_URL}/bookings").respond(404)
    with CantamenClient() as client, pytest.raises(NotFoundError) as raised:
        client.create_booking("111", START, END)
    assert raised.value.exit_code == 4
    assert route.call_count == 1


@pytest.mark.parametrize("status", [400, 403, 422])
def test_login_rejections_do_not_include_echoed_credentials(respx_mock, status):
    def echo_credentials(request):
        return httpx.Response(status, content=request.content)

    respx_mock.post(f"{BASE_URL}/tokens").mock(side_effect=echo_credentials)
    with CantamenClient() as client, pytest.raises(ApiError) as raised:
        client.login("driver@example.test", "example-password")
    assert str(status) in str(raised.value)
    assert "driver@example.test" not in str(raised.value)
    assert "example-password" not in str(raised.value)


@pytest.mark.parametrize(
    "method",
    ["points_of_interest", "booking_proposals", "unavailabilities", "price", "create_booking"],
)
@pytest.mark.parametrize("end_offset", [-1, 0, 100000])
def test_request_rejects_non_increasing_wire_window(respx_mock, method, end_offset):
    start = START.replace(microsecond=1)
    end = start + timedelta(microseconds=end_offset)
    location = {"lat": 51.34, "lng": 12.38, "radius_m": 500}
    params = (
        location if method in ("points_of_interest", "booking_proposals") else {"bookee_id": "111"}
    )
    body = {"id": "unexpected"} if method in ("price", "create_booking") else []
    respx_mock.route().respond(200, json=body)
    with CantamenClient() as client, pytest.raises(ValueError) as raised:
        getattr(client, method)(**params, start=start, end=end)
    assert raised.value.exit_code == 2
    assert not respx_mock.calls


@pytest.mark.parametrize("reply", [httpx.ReadTimeout("response lost"), httpx.Response(502)])
@pytest.mark.parametrize(("method", "path"), [("DELETE", "/bookings/1"), ("POST", "/tokens")])
def test_other_writes_never_retry(respx_mock, method, path, reply):
    route = respx_mock.request(method, f"{BASE_URL}{path}")
    route.side_effect = [reply, httpx.Response(200, json={"id": "unexpected"})]
    with CantamenClient() as client, pytest.raises(ApiError):
        if method == "DELETE":
            client.cancel_booking("1")
        else:
            client.login("member", "credential")
    assert route.call_count == 1


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, text="not JSON"),
        httpx.Response(200, content=b"null"),
        httpx.Response(200, json={}),
        httpx.Response(200, json=[None]),
        httpx.Response(200, json=[{}]),
        httpx.DecodingError("invalid encoding"),
    ],
)
def test_list_bookings_rejects_unusable_responses(respx_mock, reply):
    respx_mock.get(f"{BASE_URL}/bookings").side_effect = [reply]
    with CantamenClient() as client, pytest.raises(ApiError):
        client.list_bookings()


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_list_bills_rejects_nonfinite_json(respx_mock, constant):
    body = '[{"id":"r-1","sum":{"grossAmount":' + constant + "}}]"
    respx_mock.get(f"{BASE_URL}/bills").respond(200, text=body)
    with CantamenClient() as client, pytest.raises(ApiError, match="Invalid JSON"):
        client.list_bills()


@pytest.mark.parametrize("reply", [httpx.Response(200, json=[]), httpx.Response(204)])
def test_get_booking_requires_object(respx_mock, reply):
    respx_mock.get(f"{BASE_URL}/bookings/b-1").mock(return_value=reply)
    with CantamenClient() as client, pytest.raises(ApiError):
        client.get_booking("b-1")


@pytest.mark.parametrize("status", [201, 206, 302])
def test_cancel_rejects_unexpected_status(respx_mock, status):
    respx_mock.delete(f"{BASE_URL}/bookings/b-1").respond(status)
    with CantamenClient() as client, pytest.raises(ApiError, match=str(status)):
        client.cancel_booking("b-1")


@pytest.mark.parametrize("status", [200, 202, 204])
def test_cancel_accepts_success_without_decoding_body(respx_mock, status):
    respx_mock.delete(f"{BASE_URL}/bookings/b-1").respond(status, text="cancelled")
    with CantamenClient() as client:
        client.cancel_booking("b-1")


@pytest.mark.parametrize(
    ("header", "seconds"),
    [("45", 45.0), ("1.5", 1.5), ("-2", None), ("inf", None), ("bogus", None), ("", None)],
)
def test_rate_limit_retry_after(respx_mock, header, seconds):
    route = respx_mock.post(f"{BASE_URL}/bookings").respond(429, headers={"Retry-After": header})
    with CantamenClient() as client, pytest.raises(RateLimitedError) as raised:
        client.create_booking("111", START, END)
    assert raised.value.retry_after == seconds
    assert route.call_count == 1


def test_rate_limit_retry_after_http_date(respx_mock, monkeypatch):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return START.astimezone(tz)

    monkeypatch.setattr("teilauto.api.client.datetime", FrozenDatetime)
    respx_mock.get(f"{BASE_URL}/bookings").respond(
        429, headers={"Retry-After": "Sun, 12 Jul 2026 10:01:30 GMT"}
    )
    with CantamenClient() as client, pytest.raises(RateLimitedError) as raised:
        client.list_bookings()
    assert raised.value.retry_after == 90


def test_retry_after_ignores_wrong_type():
    assert _retry_after(object()) is None


def test_get_retry_waits_between_attempts(respx_mock):
    route = respx_mock.get(f"{BASE_URL}/bookings")
    route.side_effect = [
        httpx.ReadTimeout("timed out"),
        httpx.Response(502),
        httpx.Response(200, json=[]),
    ]
    sleeps = []
    with CantamenClient(sleeper=sleeps.append) as client:
        assert client.list_bookings() == []
    assert sleeps == [0.5, 1.5]
    assert route.call_count == 3
