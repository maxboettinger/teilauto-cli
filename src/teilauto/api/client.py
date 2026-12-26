from __future__ import annotations

import base64
import binascii
import math
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

import httpx

from teilauto.api.errors import (
    AmbiguousBookingError,
    ApiError,
    AuthRequiredError,
    InvalidTimeRangeError,
    NotFoundError,
    RateLimitedError,
    TransientApiError,
)
from teilauto.api.models import (
    Bill,
    BillDocument,
    Booking,
    Car,
    Price,
    Proposal,
    Provider,
    TokenInfo,
    Unavailability,
    cars_from_poi,
    unavailabilities_from_api,
)

# Public app keys. Each identifies an app, not a user, and decides what the
# backend shows and which operators' customers may log in.
# buchen.teilauto.net frontend: sees CityFlitzers, allows login only for 118.
WEBSITE_API_KEY = "6b4d4759-8fd1-b25a-c099-09c2af9c70ce"
# "Carsharing Deutschland" umbrella app (cantamen GmbH): allows login for every
# teilauto region and most German Cantamen-based operators, but the backend
# hides free-floating CityFlitzers from it (checked live 2026-12-10).
UMBRELLA_API_KEY = "ada76fb4-0561-40dd-50b4-2b780fb28a5f"
API_KEY = WEBSITE_API_KEY
BASE_URL = "https://de1.cantamen.de/casirest/v3"
PROV_ID = "118"  # teilauto/CityFlitzer Mitteldeutschland


def default_api_key(prov_id: str) -> str:
    """The app key for an operator when config `api.key` is not set."""
    return WEBSITE_API_KEY if prov_id == PROV_ID else UMBRELLA_API_KEY


T = TypeVar("T")


def iso_utc(dt: datetime) -> str:
    utc = dt.astimezone(timezone.utc).replace(microsecond=0)
    return utc.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _wire_window(start: datetime, end: datetime) -> dict[str, str]:
    start_text, end_text = iso_utc(start), iso_utc(end)
    if start_text >= end_text:
        raise InvalidTimeRangeError("Window end must be after its start at whole-second precision.")
    return {"start": start_text, "end": end_text}


def _retry_after(header: str | None) -> float | None:
    if not header:
        return None
    try:
        seconds = float(header)
    except TypeError:
        return None
    except ValueError:
        try:
            when = parsedate_to_datetime(header)
        except (ValueError, TypeError, OverflowError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def _parse_object(data: Any, parse: Callable[[dict], T]) -> T:
    if not isinstance(data, dict):
        raise ApiError("Expected a JSON object in the API response.")
    try:
        return parse(data)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ApiError("Invalid fields in the API response.") from exc


def _parse_objects(data: Any, parse: Callable[[list[dict]], T]) -> T:
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise ApiError("Expected a JSON array of objects in the API response.")
    try:
        return parse(data)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ApiError("Invalid fields in the API response.") from exc


class CantamenClient:
    """Thin typed client for the Cantamen casirest/v3 API."""

    def __init__(
        self,
        *,
        token_id: str | None = None,
        base_url: str = BASE_URL,
        api_key: str = API_KEY,
        timeout: float = 20.0,
        verbose: bool = False,
        retries: int = 2,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        headers = {"x-api-key": api_key, "Accept": "application/json"}
        if token_id:
            encoded = base64.b64encode(f"{token_id}:".encode()).decode()
            headers["authorization"] = f"Basic {encoded}"
        self._http = httpx.Client(base_url=base_url, headers=headers, timeout=timeout)
        self._verbose = verbose
        self._retries = retries
        self._sleeper = sleeper

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> CantamenClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _request(
        self, method: str, path: str, *, params: dict | None = None, json: dict | None = None
    ) -> Any:
        attempts = 1 + max(0, self._retries) if method == "GET" else 1
        is_booking = method == "POST" and path == "/bookings"
        response_error = AmbiguousBookingError if is_booking else ApiError
        last_error = ""
        for attempt in range(attempts):
            if attempt:
                self._sleeper(0.5 * (2 * attempt - 1))
            try:
                resp = self._http.request(method, path, params=params, json=json)
            except httpx.TransportError as exc:
                last_error = f"network error: {exc}"
                continue
            except httpx.HTTPError as exc:
                raise response_error(f"HTTP error: {exc}") from exc
            if self._verbose:
                print(f"[http] {method} {path} -> {resp.status_code}", file=sys.stderr)
            if resp.status_code == 401:
                raise AuthRequiredError()
            if resp.status_code == 404:
                raise NotFoundError(f"Not found: {path}")
            if resp.status_code == 429:
                raise RateLimitedError(
                    "Rate limited by the API. Slow down and retry later.",
                    retry_after=_retry_after(resp.headers.get("Retry-After")),
                )
            if resp.status_code >= 500:
                last_error = f"server error {resp.status_code}"
                continue
            if resp.status_code >= 400:
                if path == "/tokens":
                    raise ApiError(f"Login failed (HTTP {resp.status_code}).")
                raise ApiError(f"API error {resp.status_code}: {resp.text[:200]}")
            if method == "DELETE":
                if resp.status_code in (200, 202, 204):
                    return None
                raise ApiError(f"Unexpected cancellation status {resp.status_code}.")
            if not resp.is_success:
                raise response_error(f"Unexpected HTTP status {resp.status_code}.")
            if resp.status_code == 204 or not resp.content:
                raise response_error("Empty API response.")
            try:
                return resp.json(parse_constant=_reject_constant)
            except ValueError as exc:
                raise response_error("Invalid JSON in the API response.") from exc
        failure = TransientApiError if method == "GET" else response_error
        raise failure(f"Request failed after {attempts} attempt(s) ({last_error}).")

    # -- read-only ---------------------------------------------------------

    def points_of_interest(
        self, *, lat: float, lng: float, radius_m: int, start: datetime, end: datetime
    ) -> list[Car]:
        data = self._request(
            "GET",
            "/pointsofinterest",
            params={
                "expand": "place.bookee.bookeeType",
                "lat": lat,
                "lng": lng,
                "range": radius_m,
                **_wire_window(start, end),
                "sort": "distance",
            },
        )
        return _parse_objects(data, cars_from_poi)

    def booking_proposals(
        self, *, lat: float, lng: float, radius_m: int, start: datetime, end: datetime
    ) -> list[Proposal]:
        data = self._request(
            "GET",
            "/bookingproposals",
            params={
                "expand": "bookeeId",
                "lat": lat,
                "lng": lng,
                "range": radius_m,
                **_wire_window(start, end),
            },
        )
        return _parse_objects(data, lambda items: [Proposal.from_api(item) for item in items])

    def get_car(self, bookee_id: str) -> Car:
        data = self._request(
            "GET", f"/bookees/{bookee_id}", params={"expand": ["bookeeType", "place"]}
        )
        return _parse_object(data, Car.from_bookee)

    def unavailabilities(
        self, bookee_id: str, start: datetime, end: datetime
    ) -> list[Unavailability]:
        data = self._request(
            "GET",
            "/unavailabilities",
            params={"bookeeId": bookee_id, **_wire_window(start, end)},
        )
        return _parse_objects(data, unavailabilities_from_api)

    def price(self, bookee_id: str, start: datetime, end: datetime) -> Price:
        data = self._request(
            "GET",
            "/prices",
            params={"bookeeId": bookee_id, **_wire_window(start, end)},
        )
        if isinstance(data, list):
            return _parse_objects(data, lambda items: Price.from_api(items[0] if items else {}))
        return _parse_object(data, Price.from_api)

    def login_providers(self) -> list[Provider]:
        """Operators whose customers may log in with the current app key.

        Deliberately scoped to action=CUSTOMER_LOGIN — the unfiltered
        /providersettings list contains many operators that are bookable but
        not login-eligible, and picking one of those makes login impossible.
        """
        data = self._request(
            "GET", "/providers", params={"expand": "remark", "action": "CUSTOMER_LOGIN"}
        )
        return _parse_objects(data, lambda items: [Provider.from_api(item) for item in items])

    # -- member actions ------------------------------------------------------

    def login(self, login: str, credential: str, prov_id: str = PROV_ID) -> TokenInfo:
        data = self._request(
            "POST",
            "/tokens",
            json={
                "login": login,
                "credential": credential,
                "provId": prov_id,
                "storeLogin": True,
            },
        )
        return _parse_object(data, TokenInfo.from_api)

    def list_bookings(self) -> list[Booking]:
        data = self._request("GET", "/bookings", params={"expand": "bookee"})
        return _parse_objects(data, lambda items: [Booking.from_api(item) for item in items])

    def get_booking(self, booking_id: str) -> Booking:
        data = self._request("GET", f"/bookings/{booking_id}", params={"expand": "bookee"})
        return _parse_object(data, Booking.from_api)

    def create_booking(self, bookee_id: str, start: datetime, end: datetime) -> Booking:
        data = self._request(
            "POST",
            "/bookings",
            json={
                "bookeeId": bookee_id,
                "timeRange": _wire_window(start, end),
            },
        )
        try:
            return _parse_object(data, Booking.from_api)
        except ApiError as exc:
            raise AmbiguousBookingError(str(exc)) from exc

    def cancel_booking(self, booking_id: str) -> None:
        self._request("DELETE", f"/bookings/{booking_id}")

    def list_bills(self, *, expand_document: bool = False) -> list[Bill]:
        expand = ["customerId"]
        if expand_document:
            expand.append("billDocument")
        data = self._request("GET", "/bills", params={"expand": expand, "sort": "-billDate"})
        # Tolerate a wrapped object; the app treats the response as a plain array.
        if isinstance(data, dict):
            wrapped = data.get("items", data.get("bills"))
            data = wrapped if isinstance(wrapped, list) else data
        return _parse_objects(data, lambda items: [Bill.from_api(item) for item in items])

    def download_bill_document(self, document: BillDocument) -> bytes:
        if document.base64_string:
            try:
                return base64.b64decode(document.base64_string, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ApiError("The bill document is not valid base64.") from exc
        if document.reference:
            return self._fetch_document(document.reference)
        raise ApiError("Bill has no downloadable document.")

    def _fetch_document(self, reference: str) -> bytes:
        """Fetch a document URL; credentials go only to the API host itself.

        A reference on another host (or a redirect to one) is fetched with a
        bare client, so the session token and app key never leave the API.
        """
        api = self._http.base_url
        url = api.join(reference)
        try:
            if url.netloc == api.netloc and url.scheme == api.scheme:
                resp = self._http.get(url, follow_redirects=False)
                if resp.status_code == 401:
                    raise AuthRequiredError()
                if resp.is_redirect and "location" in resp.headers:
                    resp = self._fetch_foreign(url.join(resp.headers["location"]))
            else:
                resp = self._fetch_foreign(url)
        except httpx.HTTPError as exc:
            raise ApiError(f"Document download failed: {type(exc).__name__}.") from exc
        if resp.status_code >= 400 or resp.is_redirect:
            raise ApiError(f"Document download failed (HTTP {resp.status_code}).")
        return resp.content

    def _fetch_foreign(self, url: httpx.URL, max_redirects: int = 5) -> httpx.Response:
        """GET without credentials, HTTPS only on every hop."""
        with httpx.Client(timeout=self._http.timeout, follow_redirects=False) as bare:
            for _ in range(max_redirects + 1):
                if url.scheme != "https":
                    raise ApiError("Refusing to download the bill document over plain HTTP.")
                resp = bare.get(url)
                if not (resp.is_redirect and "location" in resp.headers):
                    return resp
                url = url.join(resp.headers["location"])
        raise ApiError("Document download failed: too many redirects.")
