import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.core.auth import AuthConfig, create_access_token
from app.core.config import Settings
from app.core.logging import PhoneMaskingFilter, mask_phone_numbers
from app.main import create_app
from app.queue.db import create_db_engine, create_session_factory
from app.queue.seed import seed_dev_data

IST = ZoneInfo("Asia/Kolkata")


def _ist_iso(hour: int, minute: int, *, day: int = 13) -> str:
    return datetime(2026, 12, day, hour, minute, tzinfo=IST).astimezone(UTC).isoformat()


class _Clock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current


@pytest.fixture()
def api_client(tmp_path: Path) -> Iterator[tuple[TestClient, dict[str, str], _Clock]]:
    db_path = tmp_path / "api.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    engine = create_db_engine(db_url)
    try:
        seed_dev_data(create_session_factory(engine))
    finally:
        engine.dispose()

    clock = _Clock(datetime(2026, 12, 13, 10, 0, tzinfo=IST).astimezone(UTC))
    app = create_app(
        Settings(
            app_env="local",
            log_level="INFO",
            database_url=db_url,
            barber_pin="1234",
            auth_secret="test-secret-key",
        ),
        clock=clock,
    )

    with TestClient(app) as client:
        login_res = client.post("/auth/login", json={"pin": "1234"})
        assert login_res.status_code == 200
        token = login_res.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        yield client, headers, clock


def test_auth_login_and_401_enforcement(
    api_client: tuple[TestClient, dict[str, str], _Clock],
) -> None:
    client, _, _ = api_client

    # Health is public
    assert client.get("/health").status_code == 200

    # Protected routes reject missing/invalid token with uniform Error shape
    for method, path in (
        ("GET", "/shop/status"),
        ("GET", "/shop/settings"),
        ("GET", "/barbers"),
        ("GET", "/services"),
        ("GET", "/queue"),
        ("GET", "/callbacks"),
    ):
        res = client.request(method, path)
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "unauthorized"

    bad_token = client.get("/shop/status", headers={"Authorization": "Bearer wrong-token"})
    assert bad_token.status_code == 401
    assert bad_token.json()["error"]["code"] == "unauthorized"

    bad_pin = client.post("/auth/login", json={"pin": "9999"})
    assert bad_pin.status_code == 401
    assert bad_pin.json()["error"]["code"] == "unauthorized"

    expired_token = create_access_token(
        AuthConfig(barber_pin="1234", auth_secret="test-secret-key", token_ttl_seconds=-10)
    )
    expired_res = client.get("/shop/status", headers={"Authorization": f"Bearer {expired_token}"})
    assert expired_res.status_code == 401


def test_unconfigured_pin_disables_login(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'nopin.db').as_posix()}"
    app = create_app(
        Settings(app_env="local", log_level="INFO", database_url=db_url, barber_pin="")
    )
    with TestClient(app) as client:
        res = client.post("/auth/login", json={"pin": "0000"})
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "unauthorized"


def test_dynamic_shop_settings_barbers_and_services_endpoints(
    api_client: tuple[TestClient, dict[str, str], _Clock],
) -> None:
    client, headers, _ = api_client

    status_res = client.get("/shop/status", headers=headers)
    assert status_res.status_code == 200
    assert status_res.json()["is_open"] is True

    settings_res = client.get("/shop/settings", headers=headers)
    assert settings_res.status_code == 200
    assert settings_res.json()["open_time"] == "09:00"

    patch_res = client.patch(
        "/shop/settings",
        headers=headers,
        json={"open_time": "08:30", "lunch_start": None, "lunch_end": None},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["open_time"] == "08:30"
    assert patch_res.json()["lunch_start"] is None

    bad_patch = client.patch(
        "/shop/settings",
        headers=headers,
        json={"open_time": "22:00", "close_time": "09:00"},
    )
    assert bad_patch.status_code == 422
    assert bad_patch.json()["error"]["code"] == "validation_error"

    new_barber = client.post(
        "/barbers", headers=headers, json={"name": "Barber Dynamic", "status": "open"}
    )
    assert new_barber.status_code == 201
    barber_id = new_barber.json()["id"]

    renamed = client.patch(
        f"/barbers/{barber_id}", headers=headers, json={"name": "Barber Renamed"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Barber Renamed"

    on_break = client.patch(
        f"/barbers/{barber_id}/status", headers=headers, json={"status": "break"}
    )
    assert on_break.status_code == 200
    assert on_break.json()["status"] == "break"

    new_service = client.post(
        "/services",
        headers=headers,
        json={"name": "Facial", "duration_minutes": 25, "price_inr": 300},
    )
    assert new_service.status_code == 201
    service_id = new_service.json()["id"]

    updated_service = client.patch(
        f"/services/{service_id}",
        headers=headers,
        json={"duration_minutes": 30, "price_inr": 350},
    )
    assert updated_service.status_code == 200
    assert updated_service.json()["price_inr"] == 350


def test_bookings_walkins_next_no_show_and_callbacks_endpoints(
    api_client: tuple[TestClient, dict[str, str], _Clock],
) -> None:
    client, headers, _ = api_client

    # Create booking -> 201
    booking_res = client.post(
        "/queue/bookings",
        headers=headers,
        json={
            "customer_phone": "+910000000001",
            "customer_name": "Caller One",
            "barber_id": 1,
            "service_id": 1,
            "booked_time": _ist_iso(11, 0),
        },
    )
    assert booking_res.status_code == 201
    booking_id = booking_res.json()["id"]
    assert booking_res.json()["duplicate"] is False

    # Duplicate booking -> 200
    dup_res = client.post(
        "/queue/bookings",
        headers=headers,
        json={
            "customer_phone": "+910000000001",
            "barber_id": 1,
            "service_id": 1,
            "booked_time": _ist_iso(11, 0),
        },
    )
    assert dup_res.status_code == 200
    assert dup_res.json()["id"] == booking_id
    assert dup_res.json()["duplicate"] is True

    # Conflicting slot -> 409 slot_taken
    conflict_res = client.post(
        "/queue/bookings",
        headers=headers,
        json={
            "customer_phone": "+910000000002",
            "barber_id": 1,
            "service_id": 1,
            "booked_time": _ist_iso(11, 15),
        },
    )
    assert conflict_res.status_code == 409
    assert conflict_res.json()["error"]["code"] == "slot_taken"

    # Lookup by phone & wait-time
    by_phone = client.get("/queue/bookings/by-phone/+910000000001", headers=headers)
    assert by_phone.status_code == 200
    assert len(by_phone.json()) == 1

    wait_res = client.get("/queue/wait-time", headers=headers, params={"barber_id": 1})
    assert wait_res.status_code == 200
    assert wait_res.json()["estimated_wait_minutes"] >= 30

    # Walk-in -> 201, Next -> 200
    walkin_res = client.post(
        "/queue/walk-ins",
        headers=headers,
        json={"customer_name": "Walkin Guest", "barber_id": 1, "service_id": 1},
    )
    assert walkin_res.status_code == 201

    next_res = client.post("/queue/next", headers=headers, json={"barber_id": 1})
    assert next_res.status_code == 200
    assert next_res.json()["started_entry"]["id"] == walkin_res.json()["id"]

    # Explicit no-show on waiting booking
    no_show_res = client.post(f"/queue/bookings/{booking_id}/no-show", headers=headers)
    assert no_show_res.status_code == 200
    assert no_show_res.json()["state"] == "no_show"

    # Cancel already no-show -> 409 conflict
    cancel_res = client.post(f"/queue/bookings/{booking_id}/cancel", headers=headers)
    assert cancel_res.status_code == 409
    assert cancel_res.json()["error"]["code"] == "conflict"

    # Callbacks
    cb_create = client.post(
        "/callbacks",
        headers=headers,
        json={"customer_phone": "+910000000009", "reason": "asked_for_barber"},
    )
    assert cb_create.status_code == 201
    cb_id = cb_create.json()["id"]

    cb_list = client.get("/callbacks", headers=headers, params={"resolved": "false"})
    assert cb_list.status_code == 200
    assert len(cb_list.json()) == 1

    cb_resolve = client.post(f"/callbacks/{cb_id}/resolve", headers=headers)
    assert cb_resolve.status_code == 200
    assert cb_resolve.json()["resolved"] is True


def test_phone_masking_filter_redacts_access_logs() -> None:
    assert "987654" not in mask_phone_numbers("/queue/bookings/by-phone/+919876543210")
    assert mask_phone_numbers("/queue/bookings/by-phone/+919876543210").endswith("3210")

    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:1234", "GET", "/queue/bookings/by-phone/%2B919876543210", "1.1", 200),
        exc_info=None,
    )
    PhoneMaskingFilter().filter(record)
    rendered = record.getMessage()
    assert "9876543210" not in rendered
    assert "3210" in rendered


def test_future_booking_leave_and_bookings_by_date_api(
    api_client: tuple[TestClient, dict[str, str], _Clock],
) -> None:
    client, headers, _clock = api_client  # today is Sunday 2026-12-13
    friday = "2026-12-18"

    assert client.get("/barbers/1/leave").status_code == 401
    assert client.post("/barbers/1/leave", json={"date": friday}).status_code == 401
    assert client.delete(f"/barbers/1/leave/{friday}").status_code == 401
    assert client.get("/queue/bookings").status_code == 401

    tomorrow = client.post(
        "/queue/bookings",
        headers=headers,
        json={
            "customer_phone": "+910000000001",
            "barber_id": 2,
            "service_id": 1,
            "booked_time": _ist_iso(16, 0, day=14),
        },
    )
    assert tomorrow.status_code == 201

    too_far = client.post(
        "/queue/bookings",
        headers=headers,
        json={
            "customer_phone": "+910000000001",
            "barber_id": 1,
            "service_id": 1,
            "booked_time": _ist_iso(10, 0, day=21),
        },
    )
    assert too_far.status_code == 409
    assert too_far.json()["error"]["code"] == "too_far_ahead"

    assert client.get("/queue", headers=headers).json() == []
    by_date = client.get("/queue/bookings", headers=headers, params={"date": "2026-12-14"})
    assert [b["id"] for b in by_date.json()] == [tomorrow.json()["id"]]
    assert client.get("/queue/bookings", headers=headers).json() == []

    on_friday = client.post(
        "/queue/bookings",
        headers=headers,
        json={
            "customer_phone": "+910000000002",
            "barber_id": 1,
            "service_id": 1,
            "booked_time": _ist_iso(11, 0, day=18),
        },
    )
    leave = client.post("/barbers/1/leave", headers=headers, json={"date": friday})
    assert leave.status_code == 201
    body = leave.json()
    assert body["leave"]["date"] == friday
    assert [b["id"] for b in body["affected_bookings"]] == [on_friday.json()["id"]]

    blocked = client.post(
        "/queue/bookings",
        headers=headers,
        json={
            "customer_phone": "+910000000003",
            "barber_id": 1,
            "service_id": 1,
            "booked_time": _ist_iso(15, 0, day=18),
        },
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "barber_on_leave"

    listed = client.get("/barbers/1/leave", headers=headers)
    assert [item["date"] for item in listed.json()] == [friday]
    assert client.delete(f"/barbers/1/leave/{friday}", headers=headers).status_code == 204
    assert client.delete(f"/barbers/1/leave/{friday}", headers=headers).status_code == 404
    assert client.get("/barbers/1/leave", headers=headers).json() == []
    assert (
        client.get("/queue/bookings", headers=headers, params={"date": "nope"}).status_code == 422
    )
