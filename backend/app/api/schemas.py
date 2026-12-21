"""Pydantic v2 REST API schemas (docs section 6.3, 6.4). Passwords are write-only."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=5432, ge=1, le=65535)
    dbname: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1)  # write-only; never returned
    sslmode: str = Field(default="prefer", max_length=32)


class PreflightCheckOut(BaseModel):
    name: str
    passed: bool
    severity: str
    detail: str
    fix_hint: str | None = None


class ConnectionOut(BaseModel):
    id: uuid.UUID
    name: str
    host: str
    port: int
    dbname: str
    username: str
    sslmode: str
    pg_version: str | None
    status: str
    preflight: dict[str, Any] | None
    created_at: datetime


class QueryFingerprintOut(BaseModel):
    id: uuid.UUID
    connection_id: uuid.UUID
    fingerprint: str
    normalized_sql: str
    source: str
    calls: int
    total_ms: float
    mean_ms: float
    max_ms: float
    rows: int
    shared_blks_hit: int
    shared_blks_read: int
    impact_pct: float
    collected_at: datetime


class AnalysisOptions(BaseModel):
    dataset_mode: str = Field(default="full", pattern="^(full|sampled)$")
    sample_pct: int = Field(default=20, ge=1, le=100)
    runs: int = Field(default=20, ge=5, le=200)
    warmup: int = Field(default=3, ge=0, le=50)
    max_candidates: int = Field(default=10, ge=1, le=50)
    shortlist_size: int = Field(default=3, ge=1, le=10)
    write_benchmark: bool = True
    write_seconds: int = Field(default=15, ge=5, le=120)
    write_clients: int = Field(default=4, ge=1, le=32)
    write_reps: int = Field(default=1, ge=1, le=5)
    write_ratio: float = Field(default=0.2, ge=0.0, le=1.0)
    hypo_min_improvement: float = Field(default=0.20, ge=0.0, le=1.0)


class AnalysisCreate(BaseModel):
    connection_id: uuid.UUID
    fingerprint_id: uuid.UUID | None = None
    sql: str | None = None
    params: list[Any] | None = None
    param_sets: list[list[Any]] | None = Field(default=None, max_length=10)
    options: AnalysisOptions = Field(default_factory=AnalysisOptions)


class AnalysisStatusOut(BaseModel):
    id: uuid.UUID
    connection_id: uuid.UUID
    fingerprint_id: uuid.UUID | None
    sql_text: str
    param_method: str | None
    status: str
    stage: str | None
    progress_pct: int
    config: dict[str, Any]
    stage_timings: dict[str, float]
    error: str | None
    environment: dict[str, Any] | None = None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    top_verdict: str | None = None


class CollectResponse(BaseModel):
    collected: int
    connection_id: uuid.UUID
