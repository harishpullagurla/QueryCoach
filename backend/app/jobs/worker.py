"""RQ worker entrypoint.

RQ is intentionally used only as a lightweight Redis trigger; authoritative job
state, stage progress, and cancellation flags live in the app database.
"""

from __future__ import annotations

import redis
from rq import Worker

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger


def run_worker() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    log = get_logger(__name__)

    conn = redis.from_url(settings.redis_url)
    log.info("worker_starting", queue=settings.rq_queue_name)
    worker = Worker([settings.rq_queue_name], connection=conn)
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    run_worker()
