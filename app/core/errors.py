"""Uniform JSON error schema and FastAPI exception handlers."""

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.queue.errors import (
    NotFoundError,
    QueueError,
    ValidationError,
)


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    """Build a JSONResponse matching the OpenAPI `Error` schema."""
    payload = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(status_code=status_code, content=payload.model_dump())


def _status_for_queue_error(exc: QueueError) -> int:
    if isinstance(exc, NotFoundError):
        return status.HTTP_404_NOT_FOUND
    if isinstance(exc, ValidationError):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    return status.HTTP_409_CONFLICT


def _code_for_http_status(status_code: int) -> str:
    if status_code == status.HTTP_401_UNAUTHORIZED:
        return "unauthorized"
    if status_code == status.HTTP_404_NOT_FOUND:
        return "not_found"
    if status_code == status.HTTP_422_UNPROCESSABLE_CONTENT:
        return "validation_error"
    return "conflict"


def register_exception_handlers(app: FastAPI) -> None:
    """Register uniform `ErrorResponse` handlers for domain, validation, and HTTP errors."""

    @app.exception_handler(QueueError)
    async def _handle_queue_error(_request: Request, exc: QueueError) -> JSONResponse:
        return error_response(_status_for_queue_error(exc), exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else None
        message = str(first.get("msg", "Validation failed")) if first else "Validation failed"
        return error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "validation_error",
            message,
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict) and "code" in detail and "message" in detail:
            return error_response(exc.status_code, str(detail["code"]), str(detail["message"]))
        message = str(detail) if detail else "Request error"
        return error_response(exc.status_code, _code_for_http_status(exc.status_code), message)
