#!/bin/bash
set -euo pipefail

RO_USER="${DEMO_RO_USER:-querycoach}"
RO_PASS="${DEMO_RO_PASSWORD:-querycoach_demo_pass}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
    CREATE EXTENSION IF NOT EXISTS hypopg;

    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${RO_USER}') THEN
            EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L', '${RO_USER}', '${RO_PASS}');
        END IF;
    END
    \$\$;

    GRANT pg_read_all_stats TO "${RO_USER}";
    GRANT pg_read_all_data TO "${RO_USER}";
    ALTER ROLE "${RO_USER}" SET default_transaction_read_only = on;
    ALTER ROLE "${RO_USER}" SET statement_timeout = '30s';
EOSQL
