"""FastAPI app factory. Each module (core, queue, voice) contributes its own routers."""

import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI

from app import __version__
from app.core import auth, health
from app.core.auth import AuthConfig
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import setup_logging
from app.queue import routes as queue_routes
from app.queue.service import create_queue_service

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    queue_service, close_queue_db = (
        create_queue_service(settings.database_url, clock=clock)
        if clock is not None
        else create_queue_service(settings.database_url)
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        try:
            yield
        finally:
            close_queue_db()

    app = FastAPI(
        title="Barber AI Receptionist",
        version=__version__,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.auth_config = AuthConfig.from_values(
        barber_pin=settings.barber_pin,
        auth_secret=settings.auth_secret,
        token_ttl_seconds=settings.token_ttl_seconds,
    )
    app.state.queue_service = queue_service

    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(queue_routes.router)

    logger.info("App created (env=%s, version=%s)", settings.app_env, __version__)
    return app


app = create_app()
