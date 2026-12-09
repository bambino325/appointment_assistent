"""Greške booking core-a. `code` je stabilan identifikator za MCP sloj (faza 2)."""


class BookingError(Exception):
    code = "booking_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class SlotUnavailable(BookingError):
    code = "slot_unavailable"


class HoldExpired(BookingError):
    """Hold je istekao ili ne postoji (istekli hold-ovi se brišu)."""

    code = "hold_expired"


class InvalidInput(BookingError):
    code = "invalid_input"


class NotFound(BookingError):
    code = "not_found"


class TooLateToChange(BookingError):
    code = "too_late_to_change"


class NotAuthorized(BookingError):
    code = "not_authorized"


class InvalidState(BookingError):
    code = "invalid_state"
