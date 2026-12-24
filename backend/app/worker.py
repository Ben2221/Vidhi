"""Standalone ingestion worker: `python -m app.worker` (use with VIDHI_INLINE_WORKER=false)."""

from __future__ import annotations

import logging
import time

from .config import get_settings
from .db import init_db
from .ingestion.pipeline import drain_queue

log = logging.getLogger("vidhi.worker")


def main(poll_seconds: float = 2.0) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if get_settings().auto_migrate:
        init_db()
    from .ingestion.scan import warn_if_unscanned

    warn_if_unscanned(log)
    log.info("worker started")
    while True:
        n = drain_queue()
        if n:
            log.info("processed %d document(s)", n)
        else:
            time.sleep(poll_seconds)


if __name__ == "__main__":
    main()
