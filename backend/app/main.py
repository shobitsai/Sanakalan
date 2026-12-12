"""
main.py — FastAPI Application Factory
========================================
`create_app(settings)` builds an app for any configuration (used by
tests); the module-level `app` is what uvicorn serves:

    uvicorn app.main:app --reload
"""

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.errors import register_exception_handlers
from app.api.routers import rest_router, ws_router
from app.config import Settings, get_settings
from app.container import Container

logger = logging.getLogger(__name__)


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    """Build the FastAPI application from configuration."""
    settings = settings or get_settings()
    logging.basicConfig(level=settings.app.log_level, format=settings.app.log_format)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        logger.info("Starting %s v%s", settings.app.name, settings.app.version)
        app.state.container = await Container.build(settings)
        yield
        logger.info("Shutting down %s", settings.app.name)
        await app.state.container.aclose()

    app = FastAPI(
        title=settings.app.name,
        description=settings.app.description,
        version=settings.app.version,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.app.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)
    app.include_router(rest_router, prefix=settings.app.api_prefix)
    app.include_router(ws_router, prefix=settings.app.ws_prefix)

    @app.get("/health", tags=["System"])
    async def health_check() -> dict[str, str]:
        """Liveness check with the active configuration summary."""
        return {
            "status": "ok",
            "service": settings.app.name,
            "version": settings.app.version,
            "llm_provider": settings.llm.provider,
            "llm_model": settings.llm_model(),
            # the models really used, in order (main model, then its backups — see LLM__FALLBACKS)
            "llm_chain": app.state.container.llm_provider.describe(),
            "fast_llm_chain": app.state.container.fast_llm_provider.describe(),
        }

    return app


app = create_app()
