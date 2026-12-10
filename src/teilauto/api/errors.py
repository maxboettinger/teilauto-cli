from __future__ import annotations


class TeilautoError(Exception):
    """Base error; the CLI root handler renders message + hint and exits with exit_code."""

    exit_code = 1

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint


class ApiError(TeilautoError):
    pass


class InvalidTimeRangeError(TeilautoError, ValueError):
    exit_code = 2


class TransientApiError(ApiError):
    """A network or server error on a retryable request."""


class AmbiguousBookingError(TeilautoError):
    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            hint="The booking may exist. Check `teilauto bookings list` or the app "
            "before retrying.",
        )


class RateLimitedError(ApiError):
    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class AuthRequiredError(TeilautoError):
    exit_code = 3

    def __init__(self, message: str = "Not logged in or token expired.") -> None:
        super().__init__(message, hint="Run `teilauto auth login` to authenticate.")


class NotFoundError(TeilautoError):
    exit_code = 4


class ConfigError(TeilautoError):
    pass


class NoMatchError(TeilautoError):
    exit_code = 2
