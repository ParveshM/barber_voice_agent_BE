"""Thin FastAPI route handlers for the queue, barber, service, shop, and callback API."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status

from app.core.auth import require_barber_auth
from app.core.errors import ErrorResponse
from app.queue.schemas import (
    E164_PHONE_PATTERN,
    BarberCreate,
    BarberDTO,
    BarberLeaveCreate,
    BarberLeaveDTO,
    BarberLeaveResult,
    BarberStatusUpdate,
    BarberUpdate,
    BookingCreate,
    BookingDTO,
    CallbackCreate,
    CallbackDTO,
    NextCustomerRequest,
    NextCustomerResponse,
    QueueEntryDTO,
    ServiceCreate,
    ServiceDTO,
    ServiceUpdate,
    ShopSettingsDTO,
    ShopSettingsUpdate,
    ShopStatusDTO,
    WaitTimeDTO,
    WalkInCreate,
)
from app.queue.service import QueueService

router = APIRouter(dependencies=[Depends(require_barber_auth)])

_COMMON_AUTH_ERROR = {
    401: {"model": ErrorResponse, "description": "Missing or invalid bearer token or PIN"},
}
_VALIDATION_ERROR = {
    422: {"model": ErrorResponse, "description": "Validation error"},
}
_NOT_FOUND_ERROR = {
    404: {"model": ErrorResponse, "description": "Resource not found"},
}
_CONFLICT_ERROR = {
    409: {"model": ErrorResponse, "description": "Conflict with current state"},
}

ResourceId = Annotated[int, Path(ge=1, description="Integer resource ID")]


def get_queue_service(request: Request) -> QueueService:
    return request.app.state.queue_service  # type: ignore[no-any-return]


QueueServiceDep = Annotated[QueueService, Depends(get_queue_service)]


# --- Shop ---


@router.get(
    "/shop/status",
    tags=["shop"],
    summary="Get current shop status (open, lunch break, closed, or weekly off)",
    response_model=ShopStatusDTO,
    responses={**_COMMON_AUTH_ERROR},
)
def get_shop_status(service: QueueServiceDep) -> ShopStatusDTO:
    return service.get_shop_status()


@router.get(
    "/shop/settings",
    tags=["shop"],
    summary="Get dynamic shop settings (hours, lunch break, weekly off day, grace period)",
    response_model=ShopSettingsDTO,
    responses={**_COMMON_AUTH_ERROR},
)
def get_shop_settings(service: QueueServiceDep) -> ShopSettingsDTO:
    return service.get_shop_settings()


@router.patch(
    "/shop/settings",
    tags=["shop"],
    summary="Dynamically update shop settings without restarting the server",
    response_model=ShopSettingsDTO,
    responses={**_COMMON_AUTH_ERROR, **_VALIDATION_ERROR},
)
def update_shop_settings(body: ShopSettingsUpdate, service: QueueServiceDep) -> ShopSettingsDTO:
    return service.update_shop_settings(body)


# --- Barbers ---


@router.get(
    "/barbers",
    tags=["barbers"],
    summary="List barbers and their current statuses",
    response_model=list[BarberDTO],
    responses={**_COMMON_AUTH_ERROR},
)
def list_barbers(
    service: QueueServiceDep,
    include_inactive: Annotated[bool, Query()] = False,
) -> list[BarberDTO]:
    return service.list_barbers(include_inactive=include_inactive)


@router.post(
    "/barbers",
    tags=["barbers"],
    summary="Add a new barber",
    status_code=status.HTTP_201_CREATED,
    response_model=BarberDTO,
    responses={**_COMMON_AUTH_ERROR, **_CONFLICT_ERROR, **_VALIDATION_ERROR},
)
def create_barber(body: BarberCreate, service: QueueServiceDep) -> BarberDTO:
    return service.create_barber(body)


@router.patch(
    "/barbers/{id}",
    tags=["barbers"],
    summary="Update a barber's name or active flag",
    response_model=BarberDTO,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_CONFLICT_ERROR, **_VALIDATION_ERROR},
)
def update_barber(
    id: ResourceId,
    body: BarberUpdate,
    service: QueueServiceDep,
) -> BarberDTO:
    return service.update_barber(id, body)


@router.patch(
    "/barbers/{id}/status",
    tags=["barbers"],
    summary="Set a barber's availability status (open, break, off) in one tap",
    response_model=BarberDTO,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_VALIDATION_ERROR},
)
def set_barber_status(
    id: ResourceId,
    body: BarberStatusUpdate,
    service: QueueServiceDep,
) -> BarberDTO:
    return service.set_barber_status(id, body)


@router.get(
    "/barbers/{id}/leave",
    tags=["barbers"],
    summary="List a barber's leave days (default from today onwards)",
    response_model=list[BarberLeaveDTO],
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR},
)
def list_barber_leave(
    id: ResourceId,
    service: QueueServiceDep,
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
) -> list[BarberLeaveDTO]:
    return service.list_leave(barber_id=id, from_date=from_date, to_date=to_date)


@router.post(
    "/barbers/{id}/leave",
    tags=["barbers"],
    summary="Mark a barber on leave for one day",
    status_code=status.HTTP_201_CREATED,
    response_model=BarberLeaveResult,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_CONFLICT_ERROR, **_VALIDATION_ERROR},
)
def add_barber_leave(
    id: ResourceId, body: BarberLeaveCreate, service: QueueServiceDep
) -> BarberLeaveResult:
    return service.add_leave(id, body)


@router.delete(
    "/barbers/{id}/leave/{date}",
    tags=["barbers"],
    summary="Remove a barber's leave day",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_VALIDATION_ERROR},
)
def remove_barber_leave(id: ResourceId, date: date, service: QueueServiceDep) -> Response:
    service.remove_leave(id, date)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Services ---


@router.get(
    "/services",
    tags=["services"],
    summary="List shop services with duration and price",
    response_model=list[ServiceDTO],
    responses={**_COMMON_AUTH_ERROR},
)
def list_services(
    service: QueueServiceDep,
    include_inactive: Annotated[bool, Query()] = False,
) -> list[ServiceDTO]:
    return service.list_services(include_inactive=include_inactive)


@router.post(
    "/services",
    tags=["services"],
    summary="Add a new service with duration and price",
    status_code=status.HTTP_201_CREATED,
    response_model=ServiceDTO,
    responses={**_COMMON_AUTH_ERROR, **_CONFLICT_ERROR, **_VALIDATION_ERROR},
)
def create_service(body: ServiceCreate, service: QueueServiceDep) -> ServiceDTO:
    return service.create_service(body)


@router.patch(
    "/services/{id}",
    tags=["services"],
    summary="Dynamically update a service's name, duration, price, or active flag",
    response_model=ServiceDTO,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_CONFLICT_ERROR, **_VALIDATION_ERROR},
)
def update_service(
    id: ResourceId,
    body: ServiceUpdate,
    service: QueueServiceDep,
) -> ServiceDTO:
    return service.update_service(id, body)


# --- Queue ---


@router.get(
    "/queue",
    tags=["queue"],
    summary="List today's active queue entries (waiting and in_progress)",
    response_model=list[QueueEntryDTO],
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR},
)
def list_queue(
    service: QueueServiceDep,
    barber_id: Annotated[int | None, Query(ge=1)] = None,
) -> list[QueueEntryDTO]:
    return service.list_queue(barber_id=barber_id)


@router.get(
    "/queue/wait-time",
    tags=["queue"],
    summary="Get estimated wait time for a specific barber or across the shop",
    response_model=WaitTimeDTO,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR},
)
def get_wait_time(
    service: QueueServiceDep,
    barber_id: Annotated[int | None, Query(ge=1)] = None,
    service_id: Annotated[int | None, Query(ge=1)] = None,
) -> WaitTimeDTO:
    return service.get_wait_time(barber_id=barber_id, service_id=service_id)


@router.get(
    "/queue/bookings",
    tags=["queue"],
    summary="List active bookings (waiting and in_progress) for one day",
    response_model=list[BookingDTO],
    responses={**_COMMON_AUTH_ERROR, **_VALIDATION_ERROR},
)
def list_bookings(
    service: QueueServiceDep,
    date: Annotated[date | None, Query()] = None,
) -> list[BookingDTO]:
    return service.list_bookings_on(date)


@router.post(
    "/queue/bookings",
    tags=["queue"],
    summary="Create a booking for today or up to max_booking_days_ahead days ahead "
    "(or return existing active booking if duplicate)",
    status_code=status.HTTP_201_CREATED,
    response_model=BookingDTO,
    responses={
        200: {
            "model": BookingDTO,
            "description": "Existing active booking returned (duplicate)",
        },
        **_COMMON_AUTH_ERROR,
        **_NOT_FOUND_ERROR,
        **_CONFLICT_ERROR,
        **_VALIDATION_ERROR,
    },
)
def create_booking(
    body: BookingCreate,
    response: Response,
    service: QueueServiceDep,
) -> BookingDTO:
    booking = service.create_booking(body)
    if booking.duplicate:
        response.status_code = status.HTTP_200_OK
    return booking


@router.get(
    "/queue/bookings/by-phone/{phone}",
    tags=["queue"],
    summary="Look up today's and upcoming active booking(s) for a phone number",
    response_model=list[BookingDTO],
    responses={**_COMMON_AUTH_ERROR, **_VALIDATION_ERROR},
)
def get_bookings_by_phone(
    phone: Annotated[str, Path(pattern=E164_PHONE_PATTERN)],
    service: QueueServiceDep,
) -> list[BookingDTO]:
    return service.get_bookings_by_phone(phone)


@router.post(
    "/queue/bookings/{id}/cancel",
    tags=["queue"],
    summary="Cancel a waiting booking",
    response_model=BookingDTO,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_CONFLICT_ERROR},
)
def cancel_booking(id: ResourceId, service: QueueServiceDep) -> BookingDTO:
    return service.cancel_booking(id)


@router.post(
    "/queue/bookings/{id}/no-show",
    tags=["queue"],
    summary="Mark a waiting or in-progress booking as no-show",
    response_model=BookingDTO,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_CONFLICT_ERROR},
)
def mark_no_show(id: ResourceId, service: QueueServiceDep) -> BookingDTO:
    return service.mark_no_show(id)


@router.post(
    "/queue/walk-ins",
    tags=["queue"],
    summary="Add a walk-in customer to today's queue",
    status_code=status.HTTP_201_CREATED,
    response_model=QueueEntryDTO,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_CONFLICT_ERROR, **_VALIDATION_ERROR},
)
def create_walk_in(body: WalkInCreate, service: QueueServiceDep) -> QueueEntryDTO:
    return service.create_walk_in(body)


@router.post(
    "/queue/next",
    tags=["queue"],
    summary="Complete current customer (if any) and start the next eligible customer for a barber",
    response_model=NextCustomerResponse,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_CONFLICT_ERROR, **_VALIDATION_ERROR},
)
def next_customer(body: NextCustomerRequest, service: QueueServiceDep) -> NextCustomerResponse:
    return service.next_customer(body)


# --- Callbacks ---


@router.get(
    "/callbacks",
    tags=["callbacks"],
    summary="List callback requests",
    response_model=list[CallbackDTO],
    responses={**_COMMON_AUTH_ERROR},
)
def list_callbacks(
    service: QueueServiceDep,
    resolved: Annotated[bool | None, Query()] = None,
) -> list[CallbackDTO]:
    return service.list_callbacks(resolved=resolved)


@router.post(
    "/callbacks",
    tags=["callbacks"],
    summary="Create a callback request for a customer",
    status_code=status.HTTP_201_CREATED,
    response_model=CallbackDTO,
    responses={**_COMMON_AUTH_ERROR, **_VALIDATION_ERROR},
)
def create_callback(body: CallbackCreate, service: QueueServiceDep) -> CallbackDTO:
    return service.create_callback(body)


@router.post(
    "/callbacks/{id}/resolve",
    tags=["callbacks"],
    summary="Mark a callback request as resolved",
    response_model=CallbackDTO,
    responses={**_COMMON_AUTH_ERROR, **_NOT_FOUND_ERROR, **_CONFLICT_ERROR},
)
def resolve_callback(id: ResourceId, service: QueueServiceDep) -> CallbackDTO:
    return service.resolve_callback(id)
