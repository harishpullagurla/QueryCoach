ARG PG_MAJOR=16
FROM postgres:${PG_MAJOR}

ARG PG_MAJOR=16
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        "postgresql-${PG_MAJOR}-hypopg" \
        "postgresql-client-${PG_MAJOR}" \
    && rm -rf /var/lib/apt/lists/*
