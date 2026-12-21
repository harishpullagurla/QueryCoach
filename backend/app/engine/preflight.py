"""Target database preflight checks (FR-02, NFR-14, docs section 3.3 UC-01)."""

from __future__ import annotations

from typing import Any

from app.engine.models import PreflightCheck, PreflightReport
from app.engine.safety import verify_read_only_session


def get_pg_version_info(conn: Any) -> tuple[str, int]:
    """Return (full_version_string, major_version_int)."""
    with conn.cursor() as cur:
        cur.execute("SHOW server_version")
        ver_row = cur.fetchone()
        cur.execute("SHOW server_version_num")
        num_row = cur.fetchone()
    version_str = str(ver_row[0]) if ver_row else "unknown"
    version_num = int(num_row[0]) if num_row else 0
    return version_str, version_num // 10_000


def run_preflight(conn: Any) -> PreflightReport:
    """Run read-only preflight checks against a registered target PostgreSQL database."""
    checks: list[PreflightCheck] = []

    # 1. PostgreSQL version (NFR-14: 14 to 17 supported)
    pg_version: str | None = None
    pg_major: int | None = None
    try:
        pg_version, pg_major = get_pg_version_info(conn)
        if 14 <= pg_major <= 17:
            checks.append(
                PreflightCheck(
                    name="postgres_version",
                    passed=True,
                    severity="ok",
                    detail=f"PostgreSQL {pg_version} (supported: 14–17).",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    name="postgres_version",
                    passed=False,
                    severity="warning",
                    detail=f"PostgreSQL {pg_version} is outside the tested 14–17 range.",
                    fix_hint="QueryCoach is tested against PostgreSQL 14 through 17.",
                )
            )
    except Exception as exc:
        checks.append(
            PreflightCheck(
                name="postgres_version",
                passed=False,
                severity="error",
                detail=f"Could not read server version: {exc}",
            )
        )

    # 2. Read-only role enforcement (NFR-01)
    read_only = False
    try:
        read_only = verify_read_only_session(conn)
        if read_only:
            checks.append(
                PreflightCheck(
                    name="read_only_role",
                    passed=True,
                    severity="ok",
                    detail="default_transaction_read_only is enabled for this role.",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    name="read_only_role",
                    passed=False,
                    severity="warning",
                    detail="Role does not enforce default_transaction_read_only = on.",
                    fix_hint=(
                        "ALTER ROLE querycoach SET default_transaction_read_only = on; "
                        "Use a dedicated read-only role."
                    ),
                )
            )
    except Exception as exc:
        checks.append(
            PreflightCheck(
                name="read_only_role",
                passed=False,
                severity="error",
                detail=f"Could not verify read-only setting: {exc}",
            )
        )

    # 3. pg_stat_statements availability (FR-02, FR-03)
    pss_ready = False
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'"
            )
            ext_row = cur.fetchone()
            if ext_row is None:
                checks.append(
                    PreflightCheck(
                        name="pg_stat_statements",
                        passed=False,
                        severity="warning",
                        detail="pg_stat_statements extension is not installed.",
                        fix_hint=(
                            "Add pg_stat_statements to shared_preload_libraries in "
                            "postgresql.conf, restart PostgreSQL, then run: "
                            "CREATE EXTENSION IF NOT EXISTS pg_stat_statements;"
                        ),
                    )
                )
            else:
                cur.execute("SELECT 1 FROM pg_stat_statements LIMIT 1")
                cur.fetchone()
                pss_ready = True
                checks.append(
                    PreflightCheck(
                        name="pg_stat_statements",
                        passed=True,
                        severity="ok",
                        detail="pg_stat_statements is installed and readable.",
                    )
                )
    except Exception as exc:
        checks.append(
            PreflightCheck(
                name="pg_stat_statements",
                passed=False,
                severity="warning",
                detail=f"pg_stat_statements could not be queried: {exc}",
                fix_hint=(
                    "Ensure shared_preload_libraries = 'pg_stat_statements' and "
                    "GRANT pg_read_all_stats TO querycoach;"
                ),
            )
        )

    # 4. Data read privileges for sandbox copy (pg_read_all_data on PG 14+)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_has_role(current_user, 'pg_read_all_data', 'MEMBER') "
                "OR (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)"
            )
            row = cur.fetchone()
        has_read_all = bool(row and row[0])
        if has_read_all:
            checks.append(
                PreflightCheck(
                    name="read_data_privilege",
                    passed=True,
                    severity="ok",
                    detail="Role has pg_read_all_data (or superuser) for sandbox copies.",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    name="read_data_privilege",
                    passed=False,
                    severity="warning",
                    detail="Role lacks pg_read_all_data; sandbox dump may miss tables.",
                    fix_hint="GRANT pg_read_all_data TO querycoach;",
                )
            )
    except Exception as exc:
        checks.append(
            PreflightCheck(
                name="read_data_privilege",
                passed=False,
                severity="warning",
                detail=f"Could not check pg_read_all_data privilege: {exc}",
            )
        )

    # 5. HypoPG availability (optional on target because sandbox supports HypoPG too)
    hypopg_ok = False
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'hypopg'")
            hypopg_ok = cur.fetchone() is not None
        if hypopg_ok:
            checks.append(
                PreflightCheck(
                    name="hypopg",
                    passed=True,
                    severity="ok",
                    detail="HypoPG is installed on the target for fast screening.",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    name="hypopg",
                    passed=False,
                    severity="warning",
                    detail=(
                        "HypoPG is not installed on target; screening will run inside "
                        "the sandbox copy instead."
                    ),
                    fix_hint="Optionally run: CREATE EXTENSION hypopg;",
                )
            )
    except Exception as exc:
        checks.append(
            PreflightCheck(
                name="hypopg",
                passed=False,
                severity="warning",
                detail=f"Could not check HypoPG extension: {exc}",
            )
        )

    return PreflightReport(
        pg_version=pg_version,
        pg_major=pg_major,
        read_only_enforced=read_only,
        pg_stat_statements_ready=pss_ready,
        hypopg_available=hypopg_ok,
        checks=tuple(checks),
    )
