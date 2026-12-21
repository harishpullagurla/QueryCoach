# Architecture Decision Records (Phase 0)

## ADR-001: RQ as Job Queue Trigger
- **Decision:** Use **RQ** (Redis-backed) rather than Celery for MVP background jobs.
- **Why:** QueryCoach runs one worker executing long, sequential analysis jobs; Celery's routing, retries, and scheduling add operational overhead without helping MVP goals.
- **Guardrail:** Keep authoritative job state (`status`, `stage`, `progress_pct`, `cancel_requested`, `stage_timings_json`) and durable event logs (`job_events`) in the app PostgreSQL database. Treat Redis/RQ strictly as a trigger so switching to Celery or adding a scheduler later requires zero changes to `app/engine/`.

## ADR-002: Local Single-User Mode with Optional API Key
- **Decision:** No user accounts/login tables in MVP. Bind `api` and `web` to `127.0.0.1` by default, and enforce `API_KEY` (`X-API-Key` or `Authorization: Bearer ...`) whenever the env var is non-empty.
- **Why:** Matches Section 3.1's single `User` actor and keeps focus on the core indexing and benchmarking pipeline while preserving a simple security gate if exposed beyond localhost.

## ADR-003: Skewed Dev Seed with CLI Flag for Full Dataset
- **Decision:** `demo-target` defaults to `DEMO_DATASET_SCALE=dev` (20k customers, 100k orders, 300k order_items) with heavy customer skew and realistic row width so Scenario S1 still clearly prefers `(customer_id, created_at DESC)` over a sequential scan. `datasets/generate.py --scale full` produces the full 1M / 5M / 15M dataset for final benchmarks.

## ADR-004: Docker Socket Isolation
- **Decision:** Mount `/var/run/docker.sock` **only** on the `worker` container—never on `api` or `web`. Sandboxes are restored via streamed `pg_dump | psql` and isolated from external networks during benchmarking.

## ADR-005: Pure-Python Engine Library Boundary
- **Decision:** `backend/app/engine/` must never import FastAPI, RQ, or web framework packages so every stage stays unit-testable and reusable from a future CLI.
