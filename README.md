# QueryCoach

PostgreSQL query performance advisor that inspects slow queries, proposes B-tree indexes, screens them with HypoPG, and **proves** with real measurements (latency gain, disk size, build time, and `pgbench` write throughput impact) which indexes help inside throwaway Docker sandboxes.

> **Read-only safety guarantee:** QueryCoach never executes DDL or data-modifying statements against your target database. All real index builds and write benchmarks run strictly inside isolated, resource-capped sandbox containers that are destroyed automatically when each job finishes, fails, or is cancelled.

> **Security notice:** v1 runs in local single-user mode and binds to `127.0.0.1` by default. **Do not expose the API beyond localhost without setting `API_KEY` in `.env` and terminating TLS in front of it.**

## Features

- **Read-only target enforcement:** SQLGlot single-`SELECT` allow-list, `default_transaction_read_only = on`, per-statement `statement_timeout`, and Fernet-encrypted write-only credentials.
- **Sensitive parameter privacy:** Parameterized queries (`$1`, `$2`, …) accept multiple representative value sets for realistic skew testing; raw literals are redacted in API responses, omitted from `benchmark_runs`, and scrubbed from `analysis_jobs` across every terminal state (succeeded, failed, cancelled, enqueue failure, and queued cancellation).
- **Nine-stage verifiable pipeline:** Collect → Plan → Candidates → Hypothetical (HypoPG) → Sandbox Setup → Benchmark Read → Benchmark Write → Score → Cleanup, streamed live via SSE with polling fallback.
- **Multi-parameter screening & benchmarking:** HypoPG screening, actual `EXPLAIN (ANALYZE)` index-use verification, and warm-cache read benchmarking evaluate all supplied parameter sets rather than only Set 1.
- **Transparent workload trade-offs:** Configurable workload write share (`write_ratio`, default `20%`), write repetitions (`1–5`), duration (`5–120s`), and one-click rigor presets (`Quick 1×10s`, `Standard 2×30s`, `Rigorous 3×60s` matching the specification). Short write runs surface an explicit variance note.
- **Production-safe DDL & reporting:** Every recommendation includes `CREATE INDEX CONCURRENTLY` apply DDL, matching `DROP INDEX CONCURRENTLY` rollback DDL, explicit reasons for rejected/pruned candidates (including the 10,000-row tiny-table threshold), side-by-side run comparison, and shareable Markdown export.

## Quick Start

### Prerequisites

- Docker Desktop (or Docker Engine with Compose v2)
- Optional for local checks: Python 3.12+ and Node.js 22+

### 1. Configure environment

```bash
cp .env.example .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Paste the generated value into `SECRET_KEY` in `.env`.

### 2. Build the sandbox image

Builds the throwaway PostgreSQL 16 + HypoPG + `pgbench` image used by the worker:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile build-sandbox build sandbox-image-build
```

### 3. Start the stack

Starts PostgreSQL (`app-db`), Redis (`queue`), the skewed ~100k-order `demo-target` database, `api`, `worker`, and `web`:

```bash
docker compose --env-file .env -f infra/docker-compose.yml up -d --build --wait
```

### 4. Open QueryCoach

- **Web UI:** `http://127.0.0.1:5173`
- **API Docs (Swagger):** `http://127.0.0.1:8000/docs`
- **API Health:** `http://127.0.0.1:8000/api/v1/health`

### Demo target credentials (dev only)

- **Host (from inside Docker Compose):** `demo-target` / port `5432`
- **Host (from your machine):** `127.0.0.1` / port `5433`
- **Database:** `demo_ecommerce`
- **Read-only role:** `querycoach` / `querycoach_demo_pass`

Expected recommendation for Scenario S1 (`SELECT * FROM orders WHERE customer_id = 105 ORDER BY created_at DESC LIMIT 20`):

```sql
CREATE INDEX CONCURRENTLY idx_orders_customer_id_created_at ON orders (customer_id, created_at DESC);
```

## Preparing a Target PostgreSQL Database (14–17)

Run once as an administrator on the database you want to analyze:

```sql
-- 1. Enable pg_stat_statements (requires shared_preload_libraries = 'pg_stat_statements')
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- 2. Create a dedicated read-only role
CREATE ROLE querycoach LOGIN PASSWORD 'replace-with-strong-password';
GRANT pg_read_all_stats TO querycoach;
GRANT pg_read_all_data TO querycoach; -- PostgreSQL 14+
ALTER ROLE querycoach SET default_transaction_read_only = on;
ALTER ROLE querycoach SET statement_timeout = '30s';

-- 3. Optional: install HypoPG on target (otherwise screening runs in sandbox)
CREATE EXTENSION IF NOT EXISTS hypopg;
```

## Nine-Stage Analysis Pipeline

| Stage | What It Does |
| --- | --- |
| 1. Collect | Reads `pg_stat_statements`, normalizes literals to `$1`/`$2`, and ranks queries by total time impact. |
| 2. Plan | Runs read-only `EXPLAIN (FORMAT JSON)` under a statement timeout and surfaces plain-language findings. |
| 3. Candidates | Parses SQL with SQLGlot, ranks columns by `pg_stats` selectivity, builds composite B-trees, and prunes redundant prefixes. |
| 4. Hypothetical | Tests virtual HypoPG indexes across all parameter sets and rejects tiny tables (`< 10,000` rows) or candidates under threshold. |
| 5. Sandbox Setup | Clones schema and data (full or sampled) into an isolated, resource-capped Docker PostgreSQL container. |
| 6. Benchmark Read | Measures warm-cache read latency (`p50`/`p95`) rotating across supplied parameter sets before and after index creation. |
| 7. Benchmark Write | Runs `pgbench` write workloads in the sandbox to measure write throughput (`TPS`) impact across configured repetitions. |
| 8. Score | Combines read gain, write penalty weighted by `write_ratio`, and index size ratio into a verdict and DDL. |
| 9. Cleanup | Destroys the temporary sandbox container and scrubs raw parameter values from the job record. |

## Web UI Pages

- **Overview (`/`):** Connection health, collected query count, recent analyses, and top query impact chart.
- **Connections (`/connections`):** Register/test/remove PostgreSQL targets, inspect preflight checks with fix hints, and collect query statistics.
- **Query Explorer (`/queries`):** Search and inspect collected `pg_stat_statements` fingerprints, view plan snapshots, and send queries into analysis.
- **New Analysis (`/analyze`):** S1–S5 presets, PostgreSQL-aware placeholder detection with multiple value sets (`+ Add value set`), `write_ratio`, `write_reps`, and rigor profiles (`Quick`, `Standard`, `Rigorous`).
- **Job Progress (`/jobs`):** Auto-selects the latest run; shows progress bar, 9-stage timeline with split `benchmark_read`/`benchmark_write` timings, cancellation, and live SSE event stream.
- **Recommendations (`/recommendations`):** Auto-selects the latest completed run; hero verdict, apply/rollback DDL, latency/storage/write cards, noise/write-share disclosures, candidate audit table, collapsible plan comparison, diagnostic charts, and Markdown export.
- **Reports & History (`/reports`):** Searchable/filterable run history with quick Markdown downloads and link to side-by-side comparison.
- **Compare Runs (`/compare`):** Side-by-side comparison of any two completed analyses.
- **Setup & Safety Guide (`/docs`):** Read-only role SQL, safety boundaries, nine-stage pipeline reference, and rollout checklist.
- **Settings (`/settings`):** Theme (Dark/Light), live system health checks, optional `X-API-Key` header, and persistent default analysis options.

## Product Screenshots

The screenshots below show the local demo flow from the overview through a completed index recommendation.

<table>
  <tr>
    <td><img src="docs/screenshots/overview.png" alt="QueryCoach overview with database status and recent analyses" width="100%"><br><sub>Overview</sub></td>
    <td><img src="docs/screenshots/new-analysis.png" alt="New analysis form with SQL and benchmark settings" width="100%"><br><sub>New analysis</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/job-progress.png" alt="Completed analysis pipeline stages and event stream" width="100%"><br><sub>Job progress</sub></td>
    <td><img src="docs/screenshots/recommendation.png" alt="Index recommendation with latency, storage, and write impact" width="100%"><br><sub>Recommendation</sub></td>
  </tr>
</table>

## Project Structure

```text
QueryCoach/
├── .github/workflows/ci.yml        # GitHub Actions: ruff, mypy, pytest >=80%, frontend build
├── backend/
│   ├── app/
│   │   ├── api/                    # FastAPI routes, Pydantic schemas, SSE streaming
│   │   ├── core/                   # Settings, Fernet credential box, JSON logging, error envelope
│   │   ├── db/                     # SQLAlchemy models, sessions, Alembic migrations
│   │   ├── engine/                 # Pure-Python advisor library (no web/Docker imports)
│   │   ├── jobs/                   # RQ worker & 9-stage analysis runner + param scrubber
│   │   └── sandbox/                # Docker Python SDK sandbox lifecycle & reaper
│   └── tests/                      # unit, safety, integration, and S1–S10 correctness tests
├── datasets/                       # Skewed dev/full dataset generator & S1–S10 scenarios
├── docs/                           # Architecture Decision Records (ADRs)
├── frontend/                       # React 18 + TypeScript + Vite + Recharts UI
├── infra/                          # Docker Compose, demo-target init, sandbox Dockerfile
├── .env.example                    # Safe environment configuration template
└── README.md
```

## Full Benchmark Dataset (5M orders / 15M items)

The default `dev` seed (~100k orders) keeps startup fast with realistic customer skew and row width so S1 selects `(customer_id, created_at DESC)`. For full-scale benchmarks:

```bash
python datasets/generate.py --scale full --output tmp/full_seed.sql
# Or set DEMO_DATASET_SCALE=full in .env before creating the demo-target volume
```

## Local Verification & Quality Gates

### Backend

```bash
cd backend
# Using the project virtual environment (Windows: .\.venv\Scripts\pytest.exe)
ruff check .
mypy app
pytest tests/unit --cov=app/engine --cov-fail-under=80
# With demo-target running on 127.0.0.1:5433:
pytest tests/safety tests/integration tests/correctness -v
```

### Frontend

```bash
cd frontend
npm run build
```

Note: Vite splits `vendor`, `icons`, `charts` (`recharts`), and app code via `manualChunks`; `index` is ~112 kB (~29 kB gzip). Vite still prints a size advisory for the standalone `charts` chunk (~604 kB / ~178 kB gzip).

## Architecture Decisions & Scope Notes

See [docs/architecture-decisions.md](docs/architecture-decisions.md) for ADRs covering RQ, local single-user auth, skewed dev seeds, Docker socket isolation, and the pure-Python engine boundary.

**Deferred / out of scope for v1:** PostgreSQL slow-query log ingestion, cross-query index merging, PDF export (Markdown export is included), full workload replay, unused/duplicate index hygiene, and partial/covering/expression indexes.
