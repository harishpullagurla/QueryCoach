"""Health and readiness endpoint (docs section 6.3, 8.7)."""

from __future__ import annotations

from typing import Any

import redis
from fastapi import APIRouter
from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import get_engine

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check() -> dict[str, Any]:
    """Check API liveness plus app database and Redis connectivity."""
    settings = get_settings()
    checks: dict[str, str] = {}

    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["app_db"] = "ok"
    except Exception as exc:
        checks["app_db"] = f"error: {type(exc).__name__}"

    try:
        client = redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
        client.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {type(exc).__name__}"

    # Docker socket is intentionally NOT mounted on the API container; worker verifies Docker.
    checks["auth_mode"] = "api_key" if settings.api_key else "local_open"
    overall = "ok" if checks["app_db"] == "ok" and checks["redis"] == "ok" else "degraded"
    return {"status": overall, "checks": checks}
