from fastapi.testclient import TestClient

from app import __version__
from app.core.config import Settings
from app.main import create_app


def make_client(**settings: str) -> TestClient:
    return TestClient(create_app(Settings(**settings)))


def test_health_returns_ok() -> None:
    response = make_client(app_env="local").get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "env": "local", "version": __version__}


def test_docs_enabled_outside_production() -> None:
    client = make_client(app_env="staging")

    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_docs_disabled_in_production() -> None:
    client = make_client(app_env="production")

    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
