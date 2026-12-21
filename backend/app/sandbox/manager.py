"""Docker sandbox container manager, streamed restore, and stale-container reaper.

Safety controls (docs section 4.3, 8.5, NFR-02, NFR-10, NFR-11):
- Every container is labeled with querycoach.sandbox=true and creation timestamp.
- Resource caps (--cpus, --memory) are always applied.
- Data is copied from the read-only target connection via pg_dump/COPY into the sandbox;
  target credentials never enter the sandbox container.
- Uses the Docker Python SDK (no docker CLI binary dependency), so it runs cleanly inside
  the worker container as well as from local dev hosts.
- Cleanup runs in finally blocks and removes container + anonymous volumes (v=True).
- reap_stale_sandboxes() deletes any container older than max_age_min.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import docker
import psycopg

SANDBOX_LABEL = "querycoach.sandbox"
SANDBOX_JOB_LABEL = "querycoach.job_id"
SANDBOX_CREATED_LABEL = "querycoach.created_at"

_TPS_RE = re.compile(r"tps\s*=\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)


@dataclass(frozen=True)
class SandboxOptions:
    image: str = "querycoach-sandbox:pg16"
    cpus: float = 2.0
    memory: str = "4g"
    dataset_mode: str = "full"  # full | sampled
    sample_pct: int = 20
    max_age_min: int = 120
    random_seed: int = 42
    job_id: str = "manual"
    startup_timeout_s: int = 45
    dbname: str = "sandbox"
    user: str = "postgres"
    bind_host: str = "127.0.0.1"
    network_name: str | None = None


def _parse_pgbench_tps(output: str) -> float:
    matches = _TPS_RE.findall(output)
    if not matches:
        raise RuntimeError(f"Could not parse TPS from pgbench output: {output[-400:]}")
    return float(matches[-1])


def _tar_single_file(filename: str, content: bytes) -> io.BytesIO:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo(name=filename)
        info.size = len(content)
        info.mode = 0o600
        tf.addfile(info, io.BytesIO(content))
    buf.seek(0)
    return buf


class Sandbox:
    """Handle to a running throwaway PostgreSQL sandbox container."""

    def __init__(
        self,
        *,
        container: Any,
        dsn: str,
        dbname: str,
        user: str,
        password: str,
        host: str,
        port: int,
        dataset_mode: str,
        sample_pct: int | None,
    ) -> None:
        self.container = container
        self.container_id: str = str(container.id)
        self.container_name: str = str(container.name)
        self.dsn = dsn
        self.dbname = dbname
        self.user = user
        self.password = password
        self.host = host
        self.port = port
        self.dataset_mode = dataset_mode
        self.sample_pct = sample_pct

    def exec_psql(self, sql: str) -> str:
        """Execute SQL inside the sandbox via Docker SDK exec_run psql."""
        result = self.container.exec_run(
            ["psql", "-v", "ON_ERROR_STOP=1", "-U", self.user, "-d", self.dbname, "-c", sql],
            environment={"PGPASSWORD": self.password},
            demux=False,
        )
        output = result.output.decode("utf-8", errors="replace") if result.output else ""
        if result.exit_code != 0:
            raise RuntimeError(f"Sandbox psql failed ({result.exit_code}): {output}")
        return output

    def run_pgbench(self, script_text: str, clients: int, seconds: int) -> float:
        """Stage custom script via Docker SDK put_archive and run pgbench, returning TPS."""
        filename = f"qc_bench_{secrets.token_hex(4)}.sql"
        script_path = f"/tmp/{filename}"
        archive = _tar_single_file(filename, script_text.encode("utf-8"))
        self.container.put_archive("/tmp", archive)

        try:
            res = self.container.exec_run(
                [
                    "pgbench",
                    "-n",
                    "-U",
                    self.user,
                    "-d",
                    self.dbname,
                    "-c",
                    str(max(1, clients)),
                    "-j",
                    str(min(4, max(1, clients))),
                    "-T",
                    str(max(1, seconds)),
                    "-f",
                    script_path,
                ],
                environment={"PGPASSWORD": self.password},
                demux=False,
            )
            output = res.output.decode("utf-8", errors="replace") if res.output else ""
            if res.exit_code != 0:
                raise RuntimeError(f"pgbench failed ({res.exit_code}): {output[-600:]}")
            return _parse_pgbench_tps(output)
        finally:
            self.container.exec_run(["rm", "-f", script_path])

    def disconnect_networks(self) -> None:
        """Disconnect sandbox from all Docker networks so it has no outbound route."""
        self.container.reload()
        networks = (self.container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
        client = docker.from_env()
        for net_name in list(networks.keys()):
            if net_name == "none":
                continue
            with contextlib.suppress(Exception):
                client.networks.get(net_name).disconnect(self.container, force=True)

    def destroy(self) -> None:
        """Force-remove the sandbox container and its anonymous volumes."""
        with contextlib.suppress(docker.errors.NotFound):
            self.container.remove(force=True, v=True)


def _wait_for_postgres(dsn: str, timeout_s: int) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with psycopg.connect(dsn, connect_timeout=2) as conn, conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            return
        except Exception as exc:
            last_err = exc
            time.sleep(0.5)
    raise RuntimeError(f"Sandbox PostgreSQL did not become ready within {timeout_s}s: {last_err}")


def _restore_via_pg_dump(
    target_dsn: str,
    sandbox: Sandbox,
    tables: list[str] | None,
    *,
    dataset_mode: str,
    sample_pct: int,
) -> None:
    """Stream schema (and full/sampled data) from read-only target into sandbox via pg_dump/psql."""
    pg_dump_bin = shutil.which("pg_dump")
    psql_bin = shutil.which("psql")
    if pg_dump_bin is None or psql_bin is None:
        raise RuntimeError(
            "pg_dump and psql binaries are required on PATH; run inside the worker container "
            "or install postgresql-client."
        )

    table_args: list[str] = []
    for tbl in tables or []:
        table_args.extend(["-t", tbl])

    mode_args = ["--schema-only"] if dataset_mode == "sampled" else []
    dump_cmd = [
        pg_dump_bin,
        "--no-owner",
        "--no-privileges",
        *mode_args,
        *table_args,
        target_dsn,
    ]
    restore_cmd = [
        psql_bin,
        "-v",
        "ON_ERROR_STOP=1",
        "-h",
        sandbox.host,
        "-p",
        str(sandbox.port),
        "-U",
        sandbox.user,
        "-d",
        sandbox.dbname,
    ]

    # Stream directly: pg_dump (target RO) -> filter PG17-only SET lines -> psql (sandbox).
    dump_proc = subprocess.Popen(
        dump_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ},
    )
    restore_proc = subprocess.Popen(
        restore_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env={**os.environ, "PGPASSWORD": sandbox.password},
    )
    try:
        if dump_proc.stdout is not None and restore_proc.stdin is not None:
            for raw_line in dump_proc.stdout:
                # pg_dump 17 emits SET transaction_timeout = 0, which PG 14-16 reject.
                if raw_line.startswith(b"SET transaction_timeout"):
                    continue
                try:
                    restore_proc.stdin.write(raw_line)
                except BrokenPipeError:
                    break
    finally:
        if dump_proc.stdout is not None:
            dump_proc.stdout.close()
        if restore_proc.stdin is not None:
            with contextlib.suppress(BrokenPipeError, OSError):
                restore_proc.stdin.close()

    restore_err = restore_proc.stderr.read() if restore_proc.stderr else b""
    restore_rc = restore_proc.wait()
    dump_err = dump_proc.stderr.read() if dump_proc.stderr else b""
    dump_rc = dump_proc.wait()

    # Check restore error FIRST so psql's root-cause message isn't masked by pg_dump SIGPIPE (-13).
    if restore_rc != 0:
        raise RuntimeError(
            f"Sandbox restore failed ({restore_rc}): "
            f"{restore_err.decode('utf-8', 'replace')}"
        )
    if dump_rc != 0:
        raise RuntimeError(f"pg_dump failed ({dump_rc}): {dump_err.decode('utf-8', 'replace')}")

    if dataset_mode == "sampled":
        _copy_sampled_data(target_dsn, sandbox, tables, sample_pct=sample_pct)


def _copy_sampled_data(
    target_dsn: str,
    sandbox: Sandbox,
    tables: list[str] | None,
    *,
    sample_pct: int,
) -> None:
    """Copy a bounded percentage of rows per table via psycopg COPY TO STDOUT -> COPY FROM STDIN."""
    pct = max(1, min(100, int(sample_pct)))
    with psycopg.connect(target_dsn) as src_conn, psycopg.connect(sandbox.dsn) as dst_conn:
        with src_conn.cursor() as src_cur:
            if tables:
                tbl_list = [t.lower() for t in tables]
            else:
                src_cur.execute(
                    """
                    SELECT tablename FROM pg_tables
                    WHERE schemaname = ANY(current_schemas(false))
                    ORDER BY tablename
                    """
                )
                tbl_list = [str(r[0]) for r in src_cur.fetchall()]

        with dst_conn.cursor() as dst_cur:
            dst_cur.execute("SET session_replication_role = 'replica'")
            for tbl in tbl_list:
                with src_conn.cursor() as sc:
                    sc.execute(
                        "SELECT GREATEST(reltuples, 0)::bigint FROM pg_class WHERE relname = %s",
                        (tbl,),
                    )
                    est_row = sc.fetchone()
                    est = int(est_row[0]) if est_row else 0
                if est > 20_000 and pct < 100:
                    copy_query = (
                        f'COPY (SELECT * FROM "{tbl}" TABLESAMPLE SYSTEM ({pct}) '
                        "REPEATABLE (42)) TO STDOUT"
                    )
                else:
                    copy_query = f'COPY "{tbl}" TO STDOUT'

                with (
                    src_conn.cursor().copy(copy_query) as src_copy,
                    dst_cur.copy(f'COPY "{tbl}" FROM STDIN') as dst_copy,
                ):
                    for chunk in src_copy:
                        dst_copy.write(chunk)
            dst_cur.execute("SET session_replication_role = 'origin'")
        dst_conn.commit()


def create_sandbox(
    target_dsn: str,
    opts: SandboxOptions | None = None,
    *,
    tables: list[str] | None = None,
    copy_via_target_dump: bool = True,
) -> Sandbox:
    """Start an isolated Docker sandbox container and load target schema + data."""
    cfg = opts or SandboxOptions()
    client = docker.from_env()
    password = secrets.token_urlsafe(16)
    created_iso = datetime.now(UTC).isoformat()
    container_name = f"qc-sandbox-{cfg.job_id[:8]}-{secrets.token_hex(4)}"

    run_kwargs: dict[str, Any] = {
        "image": cfg.image,
        "name": container_name,
        "detach": True,
        "environment": {
            "POSTGRES_USER": cfg.user,
            "POSTGRES_PASSWORD": password,
            "POSTGRES_DB": cfg.dbname,
        },
        "nano_cpus": int(cfg.cpus * 1_000_000_000),
        "mem_limit": cfg.memory,
        "labels": {
            SANDBOX_LABEL: "true",
            SANDBOX_JOB_LABEL: cfg.job_id,
            SANDBOX_CREATED_LABEL: created_iso,
        },
        "command": [
            "postgres",
            "-c",
            "shared_preload_libraries=pg_stat_statements",
            "-c",
            "max_wal_size=2GB",
            "-c",
            "checkpoint_timeout=15min",
        ],
    }
    if cfg.network_name:
        run_kwargs["network"] = cfg.network_name
    else:
        run_kwargs["ports"] = {"5432/tcp": (cfg.bind_host, None)}

    container = client.containers.run(**run_kwargs)

    try:
        container.reload()
        if cfg.network_name:
            nets = (container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
            net_info = nets.get(cfg.network_name) or {}
            connect_host = str(net_info.get("IPAddress") or container_name)
            connect_port = 5432
        else:
            port_bindings = container.attrs["NetworkSettings"]["Ports"]["5432/tcp"]
            connect_host = cfg.bind_host
            connect_port = int(port_bindings[0]["HostPort"])

        dsn = f"postgresql://{cfg.user}:{password}@{connect_host}:{connect_port}/{cfg.dbname}"
        _wait_for_postgres(dsn, timeout_s=cfg.startup_timeout_s)

        sandbox = Sandbox(
            container=container,
            dsn=dsn,
            dbname=cfg.dbname,
            user=cfg.user,
            password=password,
            host=connect_host,
            port=connect_port,
            dataset_mode=cfg.dataset_mode,
            sample_pct=cfg.sample_pct if cfg.dataset_mode == "sampled" else None,
        )
        sandbox.exec_psql("CREATE EXTENSION IF NOT EXISTS hypopg;")
        sandbox.exec_psql("CREATE EXTENSION IF NOT EXISTS pg_stat_statements;")

        if copy_via_target_dump:
            _restore_via_pg_dump(
                target_dsn,
                sandbox,
                tables,
                dataset_mode=cfg.dataset_mode,
                sample_pct=cfg.sample_pct,
            )
            sandbox.exec_psql("ANALYZE;")

        return sandbox
    except Exception:
        with contextlib.suppress(Exception):
            container.remove(force=True, v=True)
        raise


def reap_stale_sandboxes(max_age_min: int = 120) -> list[str]:
    """Delete any sandbox container labeled querycoach.sandbox=true older than max_age_min."""
    client = docker.from_env()
    now = datetime.now(UTC)
    removed: list[str] = []
    containers = client.containers.list(all=True, filters={"label": f"{SANDBOX_LABEL}=true"})
    for container in containers:
        created_raw = (container.labels or {}).get(SANDBOX_CREATED_LABEL)
        if not created_raw:
            continue
        try:
            created_at = datetime.fromisoformat(created_raw)
        except ValueError:
            continue
        age_min = (now - created_at).total_seconds() / 60.0
        if age_min >= max_age_min:
            removed.append(str(container.name))
            container.remove(force=True, v=True)
    return removed
