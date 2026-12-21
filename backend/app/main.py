"""FastAPI application entrypoint for QueryCoach."""

from __future__ import annotations

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.analyses import router as analyses_router
from app.api.connections import router as connections_router
from app.api.health import router as health_router
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.security import require_api_key


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="QueryCoach API",
        version="0.1.0",
        description="PostgreSQL performance advisor with sandbox-verified index recommendations.",
    )
    register_exception_handlers(app)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # /health stays unauthenticated for container probes.
    app.include_router(health_router, prefix="/api/v1")

    # Protected API routes (enforced only when API_KEY is set).
    auth_deps = [Depends(require_api_key)]
    app.include_router(connections_router, prefix="/api/v1", dependencies=auth_deps)
    app.include_router(analyses_router, prefix="/api/v1", dependencies=auth_deps)
    return app


app = create_app()
