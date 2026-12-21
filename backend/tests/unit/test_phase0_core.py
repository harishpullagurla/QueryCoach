"""Phase 0 unit tests verifying configuration, security, logging, errors, and ORM schema."""

from __future__ import annotations

from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.core.config import Settings, get_settings
from app.core.errors import AppError, register_exception_handlers
from app.core.logging import redact_secrets
from app.core.security import CredentialBox, SecretConfigurationError, mask_dsn, require_api_key
from app.db.base import Base
from app.db.models import (  # noqa: F401
    AnalysisJob,
    BenchmarkRun,
    BenchmarkSummary,
    CandidateIndex,
    Connection,
    Environment,
    HypoResult,
    JobEvent,
    PlanFinding,
    PlanSnapshot,
    QueryFingerprint,
    Recommendation,
)


def test_fernet_roundtrip_and_invalid_key() -> None:
    key = Fernet.generate_key().decode("utf-8")
    box = CredentialBox(key)
    ciphertext = box.encrypt("super-secret-password")
    assert "super-secret-password" not in ciphertext
    assert box.decrypt(ciphertext) == "super-secret-password"

    try:
        CredentialBox("")
        raise AssertionError("Expected SecretConfigurationError for empty key")
    except SecretConfigurationError:
        pass

    try:
        CredentialBox("not-a-valid-key")
        raise AssertionError("Expected SecretConfigurationError for invalid key")
    except SecretConfigurationError:
        pass


def test_mask_dsn_redacts_password() -> None:
    raw = "postgresql://querycoach:my_secret_pass@db.internal:5432/prod?sslmode=require"
    masked = mask_dsn(raw)
    assert "my_secret_pass" not in masked
    assert "***" in masked
    assert "querycoach:***@db.internal:5432/prod" in masked

    no_pw = "postgresql://localhost:5432/mydb"
    assert mask_dsn(no_pw) == no_pw


def test_redact_secrets_processor() -> None:
    event = {
        "event": "connecting",
        "job_id": "abc-123",
        "password": "secret",
        "password_enc": "gAAAA...",
        "API_KEY": "tok",
        "host": "localhost",
    }
    cleaned = redact_secrets(None, "info", event)
    assert cleaned["password"] == "***REDACTED***"
    assert cleaned["password_enc"] == "***REDACTED***"
    assert cleaned["API_KEY"] == "***REDACTED***"
    assert cleaned["host"] == "localhost"
    assert cleaned["job_id"] == "abc-123"


def test_optional_api_key_guard() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/protected", dependencies=[Depends(require_api_key)])
    def protected() -> dict[str, str]:
        return {"ok": "yes"}

    # Open when api_key is empty (local single-user mode)
    app.dependency_overrides[get_settings] = lambda: Settings(api_key="")
    client = TestClient(app)
    assert client.get("/protected").status_code == 200

    # Enforced when api_key is configured
    app.dependency_overrides[get_settings] = lambda: Settings(api_key="local-secret-123")
    res_missing = client.get("/protected")
    assert res_missing.status_code == 401
    assert res_missing.json()["error"]["code"] == "http_401"

    assert client.get("/protected", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/protected", headers={"X-API-Key": "local-secret-123"}).status_code == 200
    assert (
        client.get(
            "/protected",
            headers={"Authorization": "Bearer local-secret-123"},
        ).status_code
        == 200
    )


def test_app_error_envelope() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/boom")
    def boom() -> None:
        raise AppError(
            "unsafe_sql",
            "Only SELECT is allowed.",
            status_code=400,
            details={"line": 1},
        )

    res = TestClient(app).get("/boom")
    assert res.status_code == 400
    assert res.json() == {
        "error": {
            "code": "unsafe_sql",
            "message": "Only SELECT is allowed.",
            "details": {"line": 1},
        }
    }


def test_orm_metadata_creates_all_tables() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    table_names = set(Base.metadata.tables.keys())
    expected = {
        "connections",
        "query_fingerprints",
        "analysis_jobs",
        "job_events",
        "plan_snapshots",
        "plan_findings",
        "candidate_indexes",
        "hypo_results",
        "benchmark_runs",
        "benchmark_summaries",
        "recommendations",
        "environments",
    }
    assert expected == table_names
