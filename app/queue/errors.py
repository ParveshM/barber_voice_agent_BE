"""Typed domain errors raised by the queue service layer."""


class QueueError(Exception):
    """Base error for queue domain and validation failures."""

    code: str = "conflict"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.message = message


class NotFoundError(QueueError):
    code = "not_found"


class ValidationError(QueueError):
    code = "validation_error"


class SlotTakenError(QueueError):
    code = "slot_taken"


class NotTodayError(QueueError):
    """The booking date is in the past (code kept from the today-only contract)."""

    code = "not_today"


class TooFarAheadError(QueueError):
    code = "too_far_ahead"


class BarberOnLeaveError(QueueError):
    code = "barber_on_leave"


class ShopClosedError(QueueError):
    code = "shop_closed"


class ConflictError(QueueError):
    code = "conflict"
