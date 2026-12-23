"""The browser test call page and its websocket, with fake voice services."""

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from loguru import logger as loguru_logger
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.core.logging import setup_logging
from app.main import create_app
from app.voice import replies
from app.voice.agent import Agent
from app.voice.llm import LLMError
from app.voice.pipeline.routes import create_test_call_router
from app.voice.speech.base import Transcript
from tests.voice.conftest import CALLER, Shop
from tests.voice.fake_llm import FakeLLM
from tests.voice.test_pipeline import FakeTTS

ORIGIN = {"origin": "http://testserver"}


class FakeSTT:
    def warm_up(self) -> None: ...

    def transcribe(self, pcm: bytes, sample_rate: int) -> Transcript:
        return Transcript(text="", latency_ms=1.0)


@pytest.fixture()
def client(shop: Shop) -> Iterator[TestClient]:
    from app.voice.pipeline.call import VoiceServices

    app = FastAPI()
    services = VoiceServices(
        agent=Agent(FakeLLM([]), shop.tools, clock=shop.clock), stt=FakeSTT(), tts=FakeTTS()
    )
    app.include_router(create_test_call_router(lambda: services))
    with TestClient(app) as test_client:
        yield test_client


def test_page_is_served(client: TestClient) -> None:
    page = client.get("/test-call")
    assert page.status_code == 200 and "Hang up" in page.text


def test_call_opens_with_the_notice_and_audio(client: TestClient) -> None:
    with client.websocket_connect("/test-call/ws", headers=ORIGIN) as ws:
        ws.send_text(json.dumps({"caller": CALLER}))
        assert json.loads(ws.receive_text()) == {"type": "ready", "sample_rate": 24000}
        line, audio = None, b""
        while line is None or not audio:
            message = ws.receive()
            if message.get("bytes"):
                audio = message["bytes"]
            else:
                line = json.loads(message["text"])
        assert line["text"].startswith(replies.PRIVACY_NOTICE)

        with client.websocket_connect("/test-call/ws", headers=ORIGIN) as second:
            second.send_text(json.dumps({"caller": None}))
            assert "Busy" in json.loads(second.receive_text())["reason"]


@pytest.mark.parametrize("headers", [{}, {"origin": "https://evil.example"}])
def test_other_origins_are_refused(client: TestClient, headers: dict[str, str]) -> None:
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/test-call/ws", headers=headers),
    ):
        pass


@pytest.mark.parametrize("message", ["{}", "nope", '{"caller": "12345"}'])
def test_bad_start_message_is_refused(client: TestClient, message: str) -> None:
    with client.websocket_connect("/test-call/ws", headers=ORIGIN) as ws:
        ws.send_text(message)
        assert json.loads(ws.receive_text())["type"] == "refused"


def test_missing_llm_key_is_explained() -> None:
    def broken() -> None:
        raise LLMError("LLM_API_KEY is not set")

    app = FastAPI()
    app.include_router(create_test_call_router(broken))
    with TestClient(app).websocket_connect("/test-call/ws", headers=ORIGIN) as ws:
        ws.send_text('{"caller": null}')
        assert "LLM_API_KEY" in json.loads(ws.receive_text())["reason"]


@pytest.mark.parametrize(("env", "status"), [("local", 200), ("production", 404)])
def test_page_is_off_in_production(tmp_path: Path, env: str, status: int) -> None:
    settings = Settings(
        _env_file=None,
        app_env=env,
        log_level="INFO",
        database_url=f"sqlite:///{(tmp_path / 'x.db').as_posix()}",
    )
    with TestClient(create_app(settings)) as app_client:
        assert app_client.get("/test-call").status_code == status
        if status == 404:
            with (
                pytest.raises(WebSocketDisconnect),
                app_client.websocket_connect("/test-call/ws", headers=ORIGIN),
            ):
                pass


def test_pipecat_debug_logs_are_dropped(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging("DEBUG")
    loguru_logger.debug("spoken text")
    loguru_logger.info("call from +910000000001")
    err = capsys.readouterr().err
    assert "spoken text" not in err
    assert "call from" in err and "+910000000001" not in err
    logging.getLogger().handlers.clear()
