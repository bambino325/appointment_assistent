"""Pokretanje: `uv run python -m app.worker` (petlja) ili sa `--once` (jedan krug)."""

import argparse
import logging
import time

from app.config import get_settings
from app.db import get_session_factory
from app.worker.jobs import run_once

log = logging.getLogger("app.worker")


def main() -> None:
    parser = argparse.ArgumentParser(description="The Cut worker")
    parser.add_argument("--once", action="store_true", help="jedan krug pa izlaz")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    factory = get_session_factory()
    interval = get_settings().worker_interval_seconds
    log.info("Worker pokrenut (razmak %s s)", interval)
    try:
        while True:
            counts = run_once(factory)
            if any(counts.values()):
                log.info("Urađeno: %s", ", ".join(f"{k}={v}" for k, v in counts.items() if v))
            if args.once:
                return
            time.sleep(interval)
    except KeyboardInterrupt:
        log.info("Worker zaustavljen")


if __name__ == "__main__":
    main()
