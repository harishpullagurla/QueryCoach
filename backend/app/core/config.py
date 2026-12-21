"""Application configuration loaded from environment variables (docs section 8.3)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Core infrastructure
    app_database_url: str = Field(
        default="postgresql+psycopg://querycoach_app:querycoach_app_dev@localhost:5432/querycoach_app",
        description="SQLAlchemy DSN for QueryCoach's own metadata database.",
    )
    redis_url: str = Field(default="redis://localhost:6379/0")
    rq_queue_name: str = Field(default="querycoach")

    # Security
    secret_key: str = Field(
        default="",
        description="Fernet key (32-byte urlsafe base64) used to encrypt target DB credentials.",
    )
    api_key: str = Field(
        default="",
        description="Optional API key for single-user local mode. Enforced only when non-empty.",
    )

    # Safety & pipeline parameters (docs section 8.3)
    statement_timeout_ms: int = Field(default=30_000, ge=100, le=600_000)
    hypo_min_improvement: float = Field(default=0.20, ge=0.0, le=1.0)
    max_candidates: int = Field(default=10, ge=1, le=50)
    max_index_columns: int = Field(default=4, ge=1, le=8)
    shortlist_size: int = Field(default=3, ge=1, le=10)

    # Benchmark defaults
    bench_runs: int = Field(default=20, ge=5, le=200)
    bench_warmup: int = Field(default=3, ge=0, le=50)
    write_bench_seconds: int = Field(default=60, ge=5, le=600)
    write_bench_clients: int = Field(default=8, ge=1, le=64)
    write_bench_reps: int = Field(default=3, ge=1, le=10)

    # Scoring weights (docs section 5.6)
    score_weight_write: float = Field(default=1.0, ge=0.0)
    score_weight_storage: float = Field(default=0.1, ge=0.0)

    # Sandbox resource limits & lifecycle
    sandbox_image: str = Field(default="querycoach-sandbox:pg16")
    sandbox_network: str | None = Field(default=None)
    sandbox_cpus: float = Field(default=2.0, gt=0.0)
    sandbox_memory: str = Field(default="4g")
    sandbox_max_age_min: int = Field(default=120, ge=5, le=1440)
    random_seed: int = Field(default=42)

    # Observability
    log_level: str = Field(default="INFO")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
