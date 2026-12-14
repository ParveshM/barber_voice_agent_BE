"""Barber PIN login and HMAC-signed Bearer token verification."""

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import ErrorResponse

router = APIRouter(tags=["auth"])

_bearer_scheme = HTTPBearer(
    scheme_name="BearerAuth",
    description="Session token returned by `POST /auth/login`",
    auto_error=False,
)


@dataclass(frozen=True)
class AuthConfig:
    barber_pin: str
    auth_secret: str
    token_ttl_seconds: int

    @classmethod
    def from_values(
        cls,
        *,
        barber_pin: str,
        auth_secret: str,
        token_ttl_seconds: int,
    ) -> "AuthConfig":
        secret = auth_secret or secrets.token_urlsafe(32)
        return cls(
            barber_pin=barber_pin,
            auth_secret=secret,
            token_ttl_seconds=token_ttl_seconds,
        )


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pin: str = Field(min_length=4, max_length=12)


class LoginResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_token: str
    token_type: Literal["bearer"] = "bearer"


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(f"{data}{padding}".encode("ascii"))


def _sign(payload_b64: str, secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return _b64url_encode(digest)


def verify_pin(pin: str, config: AuthConfig) -> bool:
    """Verify the barber PIN in constant time; returns False if BARBER_PIN is unset."""
    if not config.barber_pin:
        return False
    return hmac.compare_digest(pin.encode("utf-8"), config.barber_pin.encode("utf-8"))


def create_access_token(config: AuthConfig, *, now: int | None = None) -> str:
    """Issue a signed Bearer token expiring after `config.token_ttl_seconds`."""
    current = int(time.time()) if now is None else now
    payload = {"sub": "barber", "exp": current + config.token_ttl_seconds}
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = _sign(payload_b64, config.auth_secret)
    return f"{payload_b64}.{signature}"


def verify_access_token(token: str, config: AuthConfig, *, now: int | None = None) -> bool:
    """Return True if token signature is valid and unexpired."""
    if "." not in token:
        return False
    payload_b64, provided_sig = token.split(".", maxsplit=1)
    expected_sig = _sign(payload_b64, config.auth_secret)
    if not hmac.compare_digest(provided_sig, expected_sig):
        return False
    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(payload, dict) or payload.get("sub") != "barber":
        return False
    exp = payload.get("exp")
    current = int(time.time()) if now is None else now
    return isinstance(exp, int) and exp > current


def _get_auth_config(request: Request) -> AuthConfig:
    return request.app.state.auth_config  # type: ignore[no-any-return]


def require_barber_auth(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> str:
    """FastAPI dependency enforcing valid Bearer auth on protected endpoints."""
    config = _get_auth_config(request)
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not verify_access_token(credentials.credentials, config)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "unauthorized", "message": "Invalid or missing credentials"},
        )
    return credentials.credentials


@router.post(
    "/auth/login",
    summary="Authenticate barber with PIN and receive a bearer session token",
    response_model=LoginResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Missing or invalid bearer token or PIN"},
        422: {"model": ErrorResponse, "description": "Validation error"},
    },
)
def login(body: LoginRequest, request: Request) -> LoginResponse:
    config = _get_auth_config(request)
    if not verify_pin(body.pin, config):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "unauthorized", "message": "Invalid or missing credentials"},
        )
    return LoginResponse(access_token=create_access_token(config))
