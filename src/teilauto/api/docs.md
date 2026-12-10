# Noridoc: api

Path: @/src/teilauto/api

### Overview

The HTTP boundary of the application: a thin, typed client for the reverse-engineered Cantamen `casirest/v3` REST API (base `https://de1.cantamen.de/casirest/v3`, provider id `118` = teilauto Mitteldeutschland), plus the frozen dataclass models that API responses are parsed into and the `TeilautoError` exception hierarchy that maps API failures to CLI exit codes.

### How it fits into the larger codebase

This is the only layer allowed to touch `httpx` for the Cantamen API (the notifiers in @/src/teilauto/services/notify make their own unrelated HTTP calls). `CantamenClient` instances are constructed by `AppContext.client()` / `AppContext.require_auth_client()` in @/src/teilauto/cli/__init__.py, which inject the stored token from @/src/teilauto/core/tokenstore.py (`client()` drops an expired token, `require_auth_client()` refuses it); `auth login` builds an anonymous client itself. The service layer (@/src/teilauto/services/availability.py) calls client methods and consumes the models; @/src/teilauto/services/watcher.py decides which errors are transient by their class (`TransientApiError`, `RateLimitedError`). The error hierarchy is caught once, in `main()` in @/src/teilauto/cli/__init__.py, which renders `message` + `hint` and exits with the error's `exit_code`. The hierarchy in `errors.py` is used codebase-wide: even `ConfigError` (raised by @/src/teilauto/core and notifier construction) lives here so there is a single base class for the root handler.

### Core Implementation

`client.py`: `CantamenClient` wraps an `httpx.Client` with a public app-level `x-api-key` (deliberately committed to source; it identifies the app). `default_api_key(prov_id)` picks `WEBSITE_API_KEY` (the buchen.teilauto.net key) for operator `118` and `UMBRELLA_API_KEY` (the "Carsharing Deutschland" app key) for every other operator; config `api.key` overrides both, see `Settings.request_api_key` in @/src/teilauto/core/config.py and, when a `token_id` is given, an `authorization: Basic base64("<tokenId>:")` header for member actions. All calls funnel through `_request()`:

| Situation | GET | POST / DELETE |
| --- | --- | --- |
| Attempts | `1 + retries` (default 3), backoff 0.5 s then 1.5 s via the injectable `sleeper` | exactly 1, never retried |
| Transport error or 5xx | retried; after the last attempt `TransientApiError` | `ApiError`, or `AmbiguousBookingError` for `POST /bookings` |
| 401 / 404 | `AuthRequiredError` (exit 3) / `NotFoundError` (exit 4) | same |
| 429 | `RateLimitedError` with `retry_after` parsed from the `Retry-After` header (seconds or HTTP date) | same |
| Other 4xx | `ApiError` with up to 200 chars of the body; `/tokens` gives only `Login failed (HTTP <code>)` | same |
| Non-2xx success, empty body, invalid JSON | `ApiError` | `ApiError`, or `AmbiguousBookingError` for `POST /bookings` |

`DELETE` accepts 200/202/204 and returns `None`. Responses are shape-checked by `_parse_object` / `_parse_objects` (wrong top-level type or a parse exception becomes `ApiError`). `create_booking()` converts a parse failure, such as a response without a booking id, into `AmbiguousBookingError`. Every request window goes through `_wire_window()`, which serializes with `iso_utc()` (UTC, microseconds dropped, `%Y-%m-%dT%H:%M:%S.000Z`) and raises `InvalidTimeRangeError` (exit 2) when start is not before end at that whole-second precision. The client is a context manager; CLI commands use `with app.client() as client:`.

`models.py`: frozen dataclasses (`Car`, `Proposal`, `Price`, `Booking`, `Unavailability`, `TokenInfo`) each with a `from_api`/`from_bookee` classmethod that defensively parses raw dicts. `Car` coordinates and fuel go through `_optional_float` (non-numeric, bool or non-finite values become `None`). `Proposal` keeps both `free_from` and `free_until` from `timeRange`. `Booking.from_api` raises `ApiError` unless `id` is a non-empty str or int. `parse_api_time()` turns an API timestamp into an aware `datetime`, returning `None` for missing, unparsable or offset-less values; @/src/teilauto/services/availability.py and @/src/teilauto/cli/autobook.py use it for window comparisons. `cars_from_poi()` flattens the nested `/pointsofinterest` response (points, places, bookees) and dedupes by car id. `Price.from_api` sums `priceItems[].priceIncl.amount` (cents) with currency from `priceIncl.code`, the shape the live API sends; the legacy `gross.amount`/`gross.currency` shape is a fallback at both the per-item and top-level scope. `total` is euros or `None`. `unavailabilities_from_api()` flattens the live `/unavailabilities` shape (`[{"unavailabilityTimeRanges": [...]}]`) and still accepts flat items. `Booking.from_api` reads the expanded `bookee` (`list_bookings`/`get_booking` send `expand=bookee`): the car id comes from `bookee.actualBookeeId`, because `bookee.id` is a per-booking virtual id (`B118_…`). `car_label` renders `name (plate) [id]`. The state falls back to `CANCELLED` when `cancelled` is true, then to `billingState` (`DELIVERED`/`NOT_DELIVERED`). `Booking` and `Price` keep the raw API dict in a `raw` field.

`errors.py`: `TeilautoError(message, hint=)` base with `exit_code = 1`. Subclasses: `AuthRequiredError` (3), `NotFoundError` (4), `NoMatchError` (2, autobook cutoff reached), `InvalidTimeRangeError` (2, also a `ValueError`), `ApiError` and its children `TransientApiError` (retryable GET failure) and `RateLimitedError` (`retry_after`), `AmbiguousBookingError` (booking outcome unknown, fixed hint to check `bookings list`), `ConfigError`.

### Things to Know

- Only GET is retried. A booking POST that timed out or got a 5xx may still have created the booking, so the client raises `AmbiguousBookingError` instead of retrying; @/src/teilauto/cli/autobook.py reconciles it via `GET /bookings`. A 4xx on `POST /bookings` is a definitive rejection and stays a plain `ApiError`.
- `AmbiguousBookingError` is deliberately not an `ApiError` subclass, so callers that treat `ApiError` as "booking failed, try the next car" cannot swallow it.
- Login errors never echo the response body, so a rejected credential payload cannot reach the terminal.
- Timestamps in models are raw ISO strings from the API; humanizing happens in @/src/teilauto/output/render.py.
- The API's own `distance` field is known-unreliable, so the client does not expose it; distances are recomputed with haversine in @/src/teilauto/services/availability.py.
- `GET /providers?action=CUSTOMER_LOGIN` (`login_providers()`) lists the operators whose customers may log in with the current app key. The website key allows only 118; the umbrella key allows 53 operators, so `providers list` always asks with the umbrella key unless `api.key` is set. The umbrella key's `/pointsofinterest` and `/bookingproposals` contain no CityFlitzers (0 against 56 for the website key near Leipzig Hbf, checked 2026-12-10), which is why operator 118 keeps the website key.
- `GET /bills` (mapped from the official Android app) returns bill summaries; amounts are integer cents in `sum.grossAmount`, the currency is a top-level field. Line items exist only inside the PDF (`expand=billDocument`, inline base64 or a `reference` URL). `download_bill_document()` sends the token and app key only to the API host itself; a reference or redirect to another host is fetched over HTTPS with a bare client.
- `/prices` may return either a list or a single object; `CantamenClient.price()` takes the first list element.
- For CityFlitzer (free-floating) cars, `/prices` ignores the requested time window and always quotes a fixed now to +48h worst case. Station-based cars honor the requested window (snapped to a 15-minute grid). This is why @/src/teilauto/cli/autobook.py never calls `/prices`, and why `bookings create` labels the CityFlitzer quote "estimate (48 h cap)". CityFlitzer billing is usage-based, and the backend rewrites a booking's `timeRange.end` to the real trip end once it's returned.
- Cancelling a CityFlitzer booking rewrites `timeRange.end` to the cancel time but leaves `cancelled: false`. The caller's own active booking does not appear in that car's `/unavailabilities`.
- `GET /bookingproposals` is the availability oracle; `/pointsofinterest` supplies metadata only. The live API returns proposal ranges that cover the requested window rounded to the 15-minute grid.
- The `verbose` flag prints `[http] METHOD path -> status` lines to stderr (never stdout), keeping `--json` stdout purity intact.

Created and maintained by Nori.
