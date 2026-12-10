from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from teilauto.api.errors import ApiError

CITYFLITZER_TYPE = "cityFlitzer"


def parse_api_time(value: str | None) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _optional_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _optional_str(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    return str(value)


@dataclass(frozen=True)
class Car:
    id: str
    name: str
    plate: str | None
    fuel: float | None
    car_type: str | None
    lat: float | None
    lng: float | None
    address: str | None

    @classmethod
    def from_bookee(cls, bookee: dict, place: dict | None = None) -> Car:
        place = place or bookee.get("place") or {}
        coord = place.get("geoCoordinate") or {}
        return cls(
            id=str(bookee["id"]),
            name=bookee.get("displayName") or bookee.get("name") or "?",
            plate=bookee.get("licenseNumber"),
            fuel=_optional_float(bookee.get("fuelLevel")),
            car_type=(bookee.get("bookeeType") or {}).get("name"),
            lat=_optional_float(coord.get("latitude")),
            lng=_optional_float(coord.get("longitude")),
            address=place.get("name"),
        )


def cars_from_poi(poi: list[dict]) -> list[Car]:
    """Flatten a /pointsofinterest response into cars, deduplicated by id."""
    seen: dict[str, Car] = {}
    for point in poi:
        for place in point.get("places", []):
            for bookee in place.get("bookees", []):
                car = Car.from_bookee(bookee, place)
                seen.setdefault(car.id, car)
    return list(seen.values())


@dataclass(frozen=True)
class Proposal:
    bookee_id: str
    free_from: str | None
    free_until: str | None = None

    @classmethod
    def from_api(cls, data: dict) -> Proposal:
        time_range = data.get("timeRange") or {}
        return cls(
            bookee_id=str(data.get("bookeeId")),
            free_from=time_range.get("start"),
            free_until=time_range.get("end"),
        )


@dataclass(frozen=True)
class Price:
    total: float | None
    currency: str | None
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_api(cls, data: dict) -> Price:
        # the live API sends priceIncl/code; gross/currency is the legacy shape
        def amount_of(container: dict) -> tuple[int, str | None] | None:
            for gross in (container.get("priceIncl"), container.get("gross")):
                if gross and "amount" in gross:
                    return gross["amount"], gross.get("code") or gross.get("currency")
            return None

        total_cents = 0
        currency: str | None = None
        found = False
        for item in data.get("priceItems") or []:
            parsed = amount_of(item)
            if parsed:
                total_cents += parsed[0]
                currency = parsed[1] or currency
                found = True
        if not found:
            parsed = amount_of(data)
            if parsed:
                total_cents, currency = parsed
                found = True
        return cls(total=total_cents / 100 if found else None, currency=currency, raw=data)


@dataclass(frozen=True)
class Booking:
    id: str
    bookee_id: str | None
    start: str | None
    end: str | None
    state: str | None
    car_name: str | None = None
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_api(cls, data: dict) -> Booking:
        booking_id = data.get("id")
        if type(booking_id) not in (str, int) or not str(booking_id).strip():
            raise ApiError("Response did not contain a usable booking ID.")
        time_range = data.get("timeRange") or {}
        bookee = data.get("bookee") or {}
        # bookee.id is a per-booking virtual id ("B118_…"), not the car id
        bookee_id = data.get("bookeeId") or bookee.get("actualBookeeId")
        name = bookee.get("name")
        plate = bookee.get("displayName") or bookee.get("licenseNumber")
        car_name = f"{name} ({plate})" if name and plate else name or plate
        state = data.get("state") or data.get("bookingState")
        if not state and data.get("cancelled"):
            state = "CANCELLED"
        return cls(
            id=str(booking_id),
            bookee_id=str(bookee_id) if bookee_id is not None else None,
            start=time_range.get("start"),
            end=time_range.get("end"),
            state=state or data.get("billingState"),
            car_name=car_name,
            raw=data,
        )

    @property
    def car_label(self) -> str:
        if self.car_name and self.bookee_id:
            return f"{self.car_name} [{self.bookee_id}]"
        return self.car_name or self.bookee_id or "—"


@dataclass(frozen=True)
class BillDocument:
    reference: str | None
    base64_string: str | None
    mime_type: str | None
    file_name: str | None

    @classmethod
    def from_api(cls, data: dict) -> BillDocument:
        return cls(
            reference=_optional_str(data.get("reference")),
            base64_string=_optional_str(data.get("base64String")),
            mime_type=_optional_str(data.get("mimeType")),
            file_name=_optional_str(data.get("fileName")),
        )


@dataclass(frozen=True)
class Bill:
    id: str
    bill_number: str | None
    bill_date: str | None
    gross_amount: float | None
    currency: str | None
    document: BillDocument | None
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_api(cls, data: dict) -> Bill:
        bill_id = data.get("id")
        if type(bill_id) not in (str, int) or not str(bill_id).strip():
            raise ApiError("Response did not contain a usable bill ID.")
        # Wire shape: the amount is integer cents in `sum.grossAmount` and the
        # currency is a top-level bill field. A Price-style nested `sum.gross`
        # is tolerated as fallback.
        total = data.get("sum") or {}
        amount = total.get("grossAmount")
        currency = total.get("currency") or data.get("currency")
        if amount is None:
            gross = total.get("gross") or {}
            amount = gross.get("amount")
            currency = gross.get("currency") or currency
        cents = _optional_float(amount)
        document = data.get("billDocument")
        return cls(
            id=str(bill_id),
            bill_number=_optional_str(data.get("billNumber")),
            bill_date=_optional_str(data.get("billDate")),
            gross_amount=cents / 100 if cents is not None else None,
            currency=_optional_str(currency),
            document=BillDocument.from_api(document) if isinstance(document, dict) else None,
            raw=data,
        )


@dataclass(frozen=True)
class Unavailability:
    start: str | None
    end: str | None

    @classmethod
    def from_api(cls, data: dict) -> Unavailability:
        time_range = data.get("timeRange") or data
        return cls(start=time_range.get("start"), end=time_range.get("end"))


def unavailabilities_from_api(data: list[dict]) -> list[Unavailability]:
    items: list[Unavailability] = []
    for entry in data:
        nested = entry.get("unavailabilityTimeRanges")
        if nested is None:
            items.append(Unavailability.from_api(entry))
        else:
            items.extend(Unavailability.from_api(r) for r in nested)
    return items


@dataclass(frozen=True)
class Provider:
    id: str
    abbrev: str | None
    name: str | None

    @classmethod
    def from_api(cls, data: dict) -> Provider:
        provider_id = _optional_str(data.get("id"))
        if not provider_id or not provider_id.strip():
            raise ApiError("Response did not contain a usable provider ID.")
        return cls(
            id=provider_id,
            abbrev=_optional_str(data.get("abbrev")),
            name=_optional_str(data.get("name")),
        )


@dataclass(frozen=True)
class TokenInfo:
    id: str
    expiry: str | None
    customer_id: str | None

    @classmethod
    def from_api(cls, data: dict) -> TokenInfo:
        customer = data.get("customerId")
        return cls(
            id=str(data["id"]),
            expiry=data.get("expiry"),
            customer_id=str(customer) if customer is not None else None,
        )
