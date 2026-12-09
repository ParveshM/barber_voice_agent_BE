"""FastAPI app factory. Each module (core, queue, voice) contributes its own routers."""

import logging

from fastapi import FastAPI

from app import __version__
from app.core import health
from app.core.config import Settings, get_settings
from app.core.logging import setup_logging

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    app = FastAPI(
        title="Barber AI Receptionist",
        version=__version__,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.include_router(health.router)

    logger.info("App created (env=%s, version=%s)", settings.app_env, __version__)
    return app


app = create_app()
