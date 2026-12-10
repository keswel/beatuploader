"""Prune old BeatStars diagnostic dumps so they don't fill the disk.

`storage/diagnostics/` gets a screenshot and HTML pair on every BeatStars
browser failure: tens of MB on a busy day, gigabytes over months. Files older
than `MAX_AGE_DAYS` are deleted at startup, which is often enough.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from app.config import get_settings

log = logging.getLogger(__name__)

MAX_AGE_DAYS = 7


def prune_diagnostics() -> None:
    settings = get_settings()
    root = Path(settings.storage_dir) / "diagnostics"
    if not root.exists():
        return

    cutoff = time.time() - (MAX_AGE_DAYS * 86400)
    deleted = 0
    for path in root.iterdir():
        try:
            if not path.is_file():
                continue
            if path.stat().st_mtime < cutoff:
                path.unlink()
                deleted += 1
        except OSError:
            # Gone or locked meanwhile; not worth failing startup over.
            continue
    if deleted:
        log.info("diagnostics cleanup: removed %d files older than %d days",
                 deleted, MAX_AGE_DAYS)
