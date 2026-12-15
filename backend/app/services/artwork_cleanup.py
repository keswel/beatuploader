"""Clear the stored cover art of uploads that finished long ago.

Once every platform has a beat, its audio, stems and video are deleted but the
cover art is kept so the upload list can show it. Kept forever, that adds up,
so at startup the art of jobs every platform finished more than
`MAX_AGE_DAYS` ago is deleted too; the lists then show their placeholder.
A job with any platform not done keeps its art: Retry needs it.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models.upload import UploadJob
from app.services.storage import remove_upload

log = logging.getLogger(__name__)

MAX_AGE_DAYS = 90


def _fully_done(job: UploadJob) -> bool:
    targets = job.targets or {}
    return bool(targets) and all(
        (t or {}).get("status") == "done" for t in targets.values()
    )


async def clear_old_artwork() -> None:
    cutoff = datetime.now(UTC) - timedelta(days=MAX_AGE_DAYS)
    cleared = 0
    async with AsyncSessionLocal() as db:
        jobs = (
            await db.scalars(
                select(UploadJob).where(UploadJob.artwork_storage_path.is_not(None))
            )
        ).all()
        for job in jobs:
            finished = job.updated_at
            # SQLite drops tzinfo on the round-trip.
            if finished.tzinfo is None:
                finished = finished.replace(tzinfo=UTC)
            if finished >= cutoff or not _fully_done(job):
                continue
            try:
                remove_upload(job.artwork_storage_path)
            except OSError:
                # Locked (open in another app, say); try again next start.
                log.warning("Couldn't remove the old cover art of job %s", job.id)
                continue
            job.artwork_storage_path = None
            cleared += 1
        await db.commit()
    if cleared:
        log.info("artwork cleanup: cleared the cover art of %d upload(s) older than %d days",
                 cleared, MAX_AGE_DAYS)
