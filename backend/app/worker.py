"""Standalone worker: `python -m app.worker` (use with VIDHI_INLINE_WORKER=false).

One thread reads documents, VIDHI_AI_WORKERS threads run AI jobs, and one sends reminders, so a long
AI job never holds up uploads.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from . import audit_seal, courtwatch, indexing, jobs, ops, plans, retention
from .config import get_settings
from .db import init_db
from .ingestion.pipeline import drain_queue
from .job_handlers import AI_KINDS

log = logging.getLogger("vidhi.worker")


def _loop(name: str, work: Callable[[], int], pause: float, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            n = work()
        except Exception:  # noqa: BLE001 - a database restart must not end the worker
            log.exception("%s loop failed; trying again", name)
            n = 0
            stop.wait(10)
        if not n:
            stop.wait(pause)


def main(poll_seconds: float = 2.0) -> None:
    ops.configure_logging()
    if get_settings().auto_migrate:
        init_db()
    from .ingestion.scan import warn_if_unscanned
    from .reminders import send_due

    warn_if_unscanned(log)
    ops.warn_if_row_security_is_off()
    stop = threading.Event()
    loops = [("documents", drain_queue, poll_seconds), ("authorities", lambda: jobs.drain(kinds=("ingest_authority",)), poll_seconds),
             ("reminders", send_due, 300.0), ("court source", courtwatch.check_due, 300.0), ("index", indexing.refresh, 300.0),
             ("plans", plans.sweep, 60.0),
             ("audit seals", audit_seal.seal_due, 60.0), ("retention", retention.run_due, 3600.0)]
    loops += [(f"ai-{i + 1}", lambda: jobs.drain(kinds=AI_KINDS, limit=1), poll_seconds) for i in range(get_settings().ai_workers)]
    ops.serve_worker_metrics()
    threads = [threading.Thread(target=_loop, args=(name, work, pause, stop), name=name, daemon=True) for name, work, pause in loops]
    for t in threads:
        t.start()
    log.info("worker started")
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        stop.set()
        for t in threads:
            t.join(timeout=30)


if __name__ == "__main__":
    main()
