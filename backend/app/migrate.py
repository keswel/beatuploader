"""Standalone migration runner.

Run as `python -m app.migrate` from `backend/`. Exits non-zero on failure so
deploy gates can check it. For deploys with RUN_MIGRATIONS_ON_BOOT=false, where
several workers migrating on boot would race the alembic version lock.

Uses the app's own DB-URL normalization (driver, sslmode), so any URL the app
accepts works here.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from app.db import init_db

log = logging.getLogger("app.migrate")


async def _main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log.info("Running alembic upgrade head...")
    await init_db()
    log.info("Migrations complete.")


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except Exception:
        log.exception("Migration failed")
        sys.exit(1)
