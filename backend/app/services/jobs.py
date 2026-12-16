from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update

from app.db import AsyncSessionLocal
from app.models.beat import Beat, BeatPlatformStatus
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User
from app.schemas import limits
from app.schemas.upload import UploadCreate
from app.services.platforms import get_connector
from app.services.platforms.base import BeatMetadata, PlatformSessionExpired
from app.services.storage import remove_upload

log = logging.getLogger(__name__)

# Hold references so asyncio doesn't garbage-collect in-flight tasks.
_in_flight: set[asyncio.Task] = set()

# One lock per platform connection: see the upload loop in _process.
_account_locks: dict[int, asyncio.Lock] = {}

# Run order for upload targets. BeatStars must run before YouTube so its
# public_url can be substituted into {beatstars_link} in YouTube descriptions.
# Anything not listed runs after the known ones in alphabetical order.
_TARGET_ORDER = ["beatstars", "soundcloud", "spotify", "audiomack", "bandcamp", "youtube"]


def _target_sort_key(provider: str) -> tuple[int, str]:
    try:
        return (_TARGET_ORDER.index(provider), provider)
    except ValueError:
        return (len(_TARGET_ORDER), provider)


def _overall_progress(targets: dict) -> int:
    """Job-level bar across every target, so it doesn't restart at 0% when
    the next platform begins. Finished targets (done or failed) count as 100."""
    if not targets:
        return 0
    total = sum(
        100 if t.get("status") in ("done", "failed") else int(t.get("progress") or 0)
        for t in targets.values()
    )
    return total // len(targets)


def _render_description(
    template: str | None,
    *,
    meta: BeatMetadata,
    beatstars_url: str | None,
) -> str | None:
    if not template:
        return None
    values = {
        "title": meta.title,
        "bpm": str(meta.bpm) if meta.bpm is not None else "",
        "key": meta.music_key or "",
        "tags": ", ".join(meta.tags) if meta.tags else "",
        "beatstars_link": beatstars_url or "",
    }
    return limits.fill_placeholders(template, values)

# What a target shows when its upload never finished. Neither names the cause
# (that's in the log); both say why to check the platform before retrying.
_CRASHED = "Something went wrong during this upload. Check the platform, then retry."
_INTERRUPTED = (
    "Beatuploader closed before this upload finished. "
    "Check the platform in case it went through, then retry."
)


_UNSUPPORTED = "Beatuploader can't upload to this platform yet."


def _target_error(exc: Exception) -> str:
    """What a failed target shows. Connectors raise RuntimeError (and its
    subclasses) or PlatformSessionExpired with a message written for the
    producer; anything else is internal (network, disk, parsing), so it stays
    in the log and the producer gets the generic message."""
    # NotImplementedError is a RuntimeError, but its messages are for developers.
    if isinstance(exc, (RuntimeError, PlatformSessionExpired)) and not isinstance(
        exc, NotImplementedError
    ):
        return str(exc)[:500]
    return _CRASHED


# A video-only upload, or stored files that went missing (e.g. the hosted
# server's disk was wiped by a redeploy).
_NO_FILES = "No audio files attached. Upload the beat again."


def keep_draft(new: dict, old: dict | None) -> dict:
    """``new`` plus ``old``'s draft_id, if any (see BeatMetadata.draft_id).
    Every reset of an unfinished target goes through this, so a retry finishes
    the platform's draft instead of making another."""
    if old and old.get("draft_id"):
        new["draft_id"] = old["draft_id"]
    return new


def _fail_unfinished(job: UploadJob, error: str) -> None:
    """End a job no worker will finish: every target still queued or
    uploading becomes failed, so the Upload list offers Retry, and Retry
    re-runs only those. A job where a platform already has the beat is a
    partial success, as when a platform fails normally."""
    targets = dict(job.targets or {})
    for provider, target in targets.items():
        if (target or {}).get("status") not in ("done", "failed"):
            targets[provider] = keep_draft(
                {"status": "failed", "progress": 0, "error": error}, target
            )
    job.targets = targets
    job.progress = _overall_progress(targets)
    if any((t or {}).get("status") == "done" for t in targets.values()):
        job.status = UploadStatus.done
        job.error = None
    else:
        job.status = UploadStatus.failed
        job.error = error


async def recover_interrupted_jobs() -> None:
    """At startup, end jobs the last run left queued or uploading.

    Jobs run as tasks in this process, so a quit, crash or update kills them
    and nothing resumes them. Left as they were, Retry refuses them ("already
    in progress") and the Upload list shows a bar that never moves."""
    async with AsyncSessionLocal() as db:
        stuck = (
            await db.scalars(
                select(UploadJob).where(
                    UploadJob.status.in_([UploadStatus.queued, UploadStatus.uploading])
                )
            )
        ).all()
        for job in stuck:
            _fail_unfinished(job, _INTERRUPTED)
        await db.commit()
    if stuck:
        log.warning("Marked %d interrupted upload job(s) as failed", len(stuck))


def running() -> int:
    """How many jobs are running in this process."""
    return len(_in_flight)


def start_job(job_id: int, user_id: int, payload: UploadCreate) -> None:
    """Spawn the job in the running event loop. Returns immediately."""
    task = asyncio.create_task(_run_job(job_id, user_id, payload))
    _in_flight.add(task)
    task.add_done_callback(_in_flight.discard)


async def _run_job(job_id: int, user_id: int, payload: UploadCreate) -> None:
    try:
        await _process(job_id, user_id, payload)
    except Exception:
        log.exception("Job %s failed unexpectedly", job_id)
        # A fresh session: the worker's own may be the thing that broke.
        try:
            async with AsyncSessionLocal() as db:
                job = await db.get(UploadJob, job_id)
                if job is not None:
                    _fail_unfinished(job, _CRASHED)
                    await db.commit()
        except Exception:
            log.exception("Couldn't record the failure of job %s", job_id)


async def _process(job_id: int, user_id: int, payload: UploadCreate) -> None:
    async with AsyncSessionLocal() as db:
        job = await db.get(UploadJob, job_id)
        if job is None:
            log.warning("Job %s not found", job_id)
            return
        if not (
            job.storage_path or job.tagged_storage_path or job.stems_storage_path
        ):
            log.warning("Job %s has no files attached", job_id)
            _fail_unfinished(job, _NO_FILES)
            await db.commit()
            return

        job.status = UploadStatus.uploading
        await db.commit()

        # Master is optional — primary file falls through master → tagged → stems
        master_path = Path(job.storage_path) if job.storage_path else None
        tagged_path = Path(job.tagged_storage_path) if job.tagged_storage_path else None
        stems_path = Path(job.stems_storage_path) if job.stems_storage_path else None

        # Never None: a job with none of these files ended above.
        primary_path = master_path or tagged_path or stems_path

        artwork_path = (
            Path(job.artwork_storage_path) if job.artwork_storage_path else None
        )
        video_path = (
            Path(job.video_storage_path) if job.video_storage_path else None
        )
        meta = BeatMetadata(
            title=payload.title or job.filename,
            tags=payload.tags or [],
            bpm=payload.bpm,
            music_key=payload.music_key,
            price_cents=payload.price_cents,
            master_path=master_path,
            tagged_path=tagged_path,
            stems_path=stems_path,
            artwork_path=artwork_path,
            video_path=video_path,
            license_type=job.license_type,
            genre=job.genre,
        )

        # The Upload page fills the field with the producer's template and sends
        # what's in it, so an empty description is a choice: keep it empty.
        # None means no description was sent (jobs from before the page did
        # this), and those still get the template.
        if job.description is not None:
            description_template = job.description
        else:
            user = await db.get(User, user_id)
            description_template = user.youtube_description_template if user else None

        # A copy: the JSON column is only saved when reassigned.
        targets: dict = dict(job.targets or {})
        any_succeeded = False
        any_failed = False
        platform_statuses: dict[str, str] = {}
        first_public_url: str | None = None
        beatstars_url: str | None = None

        ordered_providers = sorted(targets.keys(), key=_target_sort_key)
        for provider_str in ordered_providers:
            provider = PlatformProvider(provider_str)
            # A retry only re-runs what failed: a platform that already has the
            # beat keeps its result (uploading again would publish it twice),
            # and its link still fills {beatstars_link}.
            previous = targets.get(provider_str) or {}
            if previous.get("status") == "done":
                platform_statuses[provider_str] = BeatPlatformStatus.live
                any_succeeded = True
                if provider == PlatformProvider.beatstars and previous.get("public_url"):
                    beatstars_url = previous["public_url"]
                continue

            try:
                connector = get_connector(provider)
            except ValueError:
                # A target the API accepts but no connector handles yet.
                targets[provider_str] = {
                    "status": "failed",
                    "progress": 0,
                    "error": _UNSUPPORTED,
                }
                platform_statuses[provider_str] = BeatPlatformStatus.failed
                any_failed = True
                continue

            connection = await db.scalar(
                select(PlatformConnection).where(
                    PlatformConnection.user_id == user_id,
                    PlatformConnection.provider == provider,
                    PlatformConnection.status == PlatformStatus.connected,
                )
            )
            if connection is None:
                targets[provider_str] = keep_draft(
                    {"status": "failed", "progress": 0, "error": "Platform not connected"},
                    previous,
                )
                platform_statuses[provider_str] = BeatPlatformStatus.failed
                any_failed = True
                continue

            # One upload per account at a time. Two at once each refresh the
            # session, and BeatStars refresh tokens are single-use, so the
            # second refresh fails and the account needs an SMS reconnect.
            account_lock = _account_locks.setdefault(connection.id, asyncio.Lock())
            if account_lock.locked():
                targets[provider_str] = keep_draft(
                    {"status": "uploading", "progress": 0,
                     "detail": "Waiting for this account's other upload to finish"},
                    previous,
                )
                job.targets = dict(targets)
                await db.commit()
            async with account_lock:
                # The upload before this one may have rotated the session or
                # flagged the account for a reconnect, and the producer may have
                # disconnected it meanwhile (the row is gone: None).
                fresh = await db.get(PlatformConnection, connection.id, populate_existing=True)
                if fresh is None or fresh.status != PlatformStatus.connected:
                    targets[provider_str] = keep_draft(
                        {"status": "failed", "progress": 0, "error": "Platform not connected"},
                        previous,
                    )
                    platform_statuses[provider_str] = BeatPlatformStatus.failed
                    any_failed = True
                    job.targets = dict(targets)
                    job.progress = _overall_progress(targets)
                    await db.commit()
                    continue
                targets[provider_str] = keep_draft({"status": "uploading", "progress": 0}, previous)
                job.targets = dict(targets)
                await db.commit()

                # The description is the producer's *YouTube* description, so only
                # YouTube gets it; other platforms would publish it as their own.
                # Rendered here because {beatstars_link} only exists once BeatStars
                # (run first) has succeeded.
                meta.description = (
                    _render_description(description_template, meta=meta, beatstars_url=beatstars_url)
                    if provider == PlatformProvider.youtube
                    else None
                )

                loop = asyncio.get_running_loop()
                last: dict = {"pct": 0, "detail": None}
                write_lock = asyncio.Lock()
                pending: list = []

                async def _write_live(write_lock=write_lock) -> None:
                    # Mid-upload writes (progress, the draft id) use their own
                    # session and a targeted UPDATE: a failed write must never
                    # leave the job's session needing a rollback, or the final
                    # commit fails and a published beat is recorded as failed.
                    async with write_lock:
                        snapshot = dict(targets)
                        try:
                            async with AsyncSessionLocal() as s:
                                await s.execute(
                                    update(UploadJob)
                                    .where(UploadJob.id == job_id)
                                    .values(targets=snapshot, progress=_overall_progress(snapshot))
                                )
                                await s.commit()
                        except Exception:
                            log.exception("Couldn't save progress for job %s", job_id)

                def _on_progress(
                    pct: int,
                    detail: str | None = None,
                    p=provider_str,
                    last=last,
                    pending=pending,
                    loop=loop,
                ) -> None:
                    # Connectors call this from a worker thread or the loop; only
                    # write when the bar moves a whole point or the line changes.
                    moved = pct > last["pct"]
                    changed = detail is not None and detail != last["detail"]
                    if not (moved or changed):
                        return
                    last["pct"] = max(pct, last["pct"])
                    if changed:
                        last["detail"] = detail

                    async def _update() -> None:
                        current = dict(targets.get(p) or {})
                        current["progress"] = last["pct"]
                        if last["detail"] is not None:
                            current["detail"] = last["detail"]
                        current.setdefault("status", "uploading")
                        targets[p] = current
                        await _write_live()

                    pending.append(asyncio.run_coroutine_threadsafe(_update(), loop))

                async def _save_draft(draft_id: str, p=provider_str) -> None:
                    targets[p] = {**(targets.get(p) or {}), "draft_id": draft_id}
                    await _write_live()

                meta.draft_id = previous.get("draft_id")
                meta.draft_cb = _save_draft

                async def _save_session(session_data: dict, connection_id=connection.id) -> None:
                    # Its own session and a targeted UPDATE: this lands mid-upload,
                    # and must neither wait on nor break the job's session.
                    from app.security import encrypt_token
                    from app.services.platforms._browser import serialize_storage_state

                    async with AsyncSessionLocal() as s:
                        await s.execute(
                            update(PlatformConnection)
                            .where(PlatformConnection.id == connection_id)
                            .values(
                                session_data_encrypted=encrypt_token(
                                    serialize_storage_state(session_data)
                                )
                            )
                        )
                        await s.commit()

                # The session the connector ended with: BeatStars rotates its refresh
                # token, and a failed upload attaches it to the error.
                ended_with: dict | None = None
                try:
                    try:
                        handle = await connector.upload(
                            connection,
                            file_path=primary_path,
                            meta=meta,
                            progress_cb=_on_progress,
                            session_cb=_save_session,
                        )
                    finally:
                        await asyncio.gather(
                            *(asyncio.wrap_future(f) for f in pending), return_exceptions=True
                        )
                    ended_with = handle.session_data
                    targets[provider_str] = {
                        "status": "done",
                        "progress": 100,
                        "external_id": handle.external_id,
                        "public_url": handle.public_url,
                    }
                    platform_statuses[provider_str] = BeatPlatformStatus.live
                    first_public_url = first_public_url or handle.public_url
                    any_succeeded = True
                    if provider == PlatformProvider.beatstars and handle.public_url:
                        beatstars_url = handle.public_url
                except Exception as exc:  # noqa: BLE001
                    log.exception("Upload to %s failed for job %s", provider, job_id)
                    if isinstance(exc, PlatformSessionExpired):
                        # Flag the connection so the Platforms page asks for a
                        # reconnect, instead of every upload failing the same way.
                        connection.status = PlatformStatus.error
                        connection.last_error = str(exc)[:500]
                    else:
                        ended_with = getattr(exc, "session_data", None)
                    targets[provider_str] = keep_draft(
                        {"status": "failed", "progress": 0, "error": _target_error(exc)},
                        targets.get(provider_str),
                    )
                    platform_statuses[provider_str] = BeatPlatformStatus.failed
                    any_failed = True

                # Outside the try above: failing to save the session mustn't turn a
                # published beat into a failed target that Retry publishes again.
                if ended_with is not None:
                    try:
                        await _save_session(ended_with)
                    except Exception:
                        log.exception("Couldn't save the %s session for job %s", provider, job_id)

                # Inside the lock, so the next upload sees a reconnect flag.
                job.targets = dict(targets)
                job.progress = _overall_progress(targets)
                await db.commit()

        job.targets = dict(targets)
        if any_succeeded:
            # A partial success is still done; Retry re-runs only what failed.
            job.status = UploadStatus.done
            job.progress = 100
        else:
            job.status = UploadStatus.failed
            job.error = "All targets failed"

        # Every platform has the beat, so nothing will retry it: drop the job's
        # stored copies (stems and masters add up fast across re-exports).
        # The cover art stays; it's small and the upload list shows it
        # (artwork_cleanup clears it after MAX_AGE_DAYS).
        if any_succeeded and not any_failed:
            for role, column in UploadJob.FILE_COLUMNS.items():
                if role == "artwork":
                    continue
                try:
                    remove_upload(getattr(job, column))
                except OSError:
                    log.warning("Couldn't remove a stored file for job %s", job_id)
                    continue
                setattr(job, column, None)

        # A retry updates the Beat the first run made, so the Library doesn't
        # list the beat twice.
        existing_beat = await db.get(Beat, job.beat_id) if job.beat_id else None
        if existing_beat is not None:
            existing_beat.platform_statuses = dict(platform_statuses)
        elif any_succeeded:
            beat = Beat(
                user_id=user_id,
                title=meta.title,
                bpm=meta.bpm,
                music_key=meta.music_key,
                tags=meta.tags,
                price_cents=meta.price_cents,
                plays=0,
                platform_statuses=platform_statuses,
                released_at=datetime.now(UTC),
            )
            db.add(beat)
            await db.flush()
            job.beat_id = beat.id

        await db.commit()
