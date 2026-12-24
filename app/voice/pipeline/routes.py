"""Browser test call (CLAUDE.md section 16). Local and staging only: never mounted in
production. Pipecat is imported when a call starts, so the rest of the app starts fast."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from app.voice.llm import LLMError

if TYPE_CHECKING:
    from app.voice.pipeline.call import VoiceServices

log = logging.getLogger(__name__)

PAGE = Path(__file__).parent / "static" / "test_call.html"
START_TIMEOUT_SECONDS = 10

E164 = Annotated[str, StringConstraints(pattern=r"^\+[1-9]\d{7,14}$")]


class StartMessage(BaseModel):
    """First message on the socket. The number is not in the URL, which would be logged."""

    model_config = ConfigDict(extra="forbid")
    caller: E164 | None  # None = hidden caller ID


def _same_origin(websocket: WebSocket) -> bool:
    """Another website open in the same browser must not be able to start calls."""
    origin = urlsplit(websocket.headers.get("origin", ""))
    return bool(origin.netloc) and origin.netloc == websocket.headers.get("host")


def create_test_call_router(build_services: Callable[[], VoiceServices]) -> APIRouter:
    router = APIRouter(prefix="/test-call", include_in_schema=False)
    line = asyncio.Lock()  # one SIM, one call
    services: list[VoiceServices] = []  # built by the first call, then reused

    @router.get("")
    def page() -> FileResponse:
        return FileResponse(PAGE, headers={"Cache-Control": "no-store"})

    @router.websocket("/ws")
    async def call(websocket: WebSocket) -> None:
        if not _same_origin(websocket):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        try:
            async with asyncio.timeout(START_TIMEOUT_SECONDS):
                start = StartMessage.model_validate_json(await websocket.receive_text())
        except (ValidationError, TimeoutError, KeyError):
            await _refuse(websocket, "Caller ID must look like +910000000001, or be hidden.")
            return
        except WebSocketDisconnect:
            return
        if line.locked():
            await _refuse(websocket, "Busy: another test call is running.")
            return
        async with line:
            try:
                if not services:
                    services.append(await asyncio.to_thread(build_services))
            except LLMError as exc:
                await _refuse(websocket, f"Cannot start the agent: {exc}")
                return
            await _run(websocket, services[0], start.caller)

    return router


async def _refuse(websocket: WebSocket, reason: str) -> None:
    await websocket.send_json({"type": "refused", "reason": reason})
    await websocket.close(code=1000)


async def _run(websocket: WebSocket, services: VoiceServices, caller: str | None) -> None:
    from pipecat.transports.websocket.fastapi import (
        FastAPIWebsocketParams,
        FastAPIWebsocketTransport,
    )

    from app.voice.pipeline.call import run_call
    from app.voice.pipeline.serializer import BrowserSerializer

    await services.warm_up()
    try:
        await websocket.send_json({"type": "ready", "sample_rate": services.tts.sample_rate})
    except (WebSocketDisconnect, RuntimeError):  # hung up while the models were loading
        return
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            serializer=BrowserSerializer(),
        ),
    )
    await run_call(transport, services, caller_phone=caller)
