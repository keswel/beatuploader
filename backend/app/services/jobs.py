from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models.beat import Beat, BeatPlatformStatus
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User
from app.schemas.upload import UploadCreate
from app.services.platforms import get_connector
from app.services.platforms.base import BeatMetadata, PlatformSessionExpired
from app.services.storage import remove_upload

log = logging.getLogger(__name__)

# Hold references so asyncio doesn't garbage-collect in-flight tasks.
_in_flight: set[asyncio.Task] = set()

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
    return template.format_map(
        _SafeFormatDict(
            title=meta.title,
            bpm=str(meta.bpm) if meta.bpm is not None else "",
            key=meta.music_key or "",
            tags=", ".join(meta.tags) if meta.tags else "",
            beatstars_link=beatstars_url or "",
        )
    )


class _SafeFormatDict(dict):
    """Leaves unknown {placeholders} in the rendered string instead of raising."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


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
        # Mark failed in DB
        async with AsyncSessionLocal() as db:
            job = await db.get(UploadJob, job_id)
            if job is not None:
                job.status = UploadStatus.failed
                job.error = "Internal worker error"
                await db.commit()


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
            job.status = UploadStatus.failed
            job.error = "No files attached"
            await db.commit()
            return

        job.status = UploadStatus.uploading
        await db.commit()

        # Master is optional — primary file falls through master → tagged → stems
        master_path = Path(job.storage_path) if job.storage_path else None
        tagged_path = Path(job.tagged_storage_path) if job.tagged_storage_path else None
        stems_path = Path(job.stems_storage_path) if job.stems_storage_path else None

        primary_path = master_path or tagged_path or stems_path
        if primary_path is None:
            job.status = UploadStatus.failed
            job.error = "No files attached"
            await db.commit()
            return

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

        # Snapshot targets — we'll mutate this and write back
        targets: dict = dict(job.targets or {})
        any_succeeded = False
        any_failed = False
        platform_statuses: dict[str, str] = {}
        first_public_url: str | None = None
        beatstars_url: str | None = None

        # Sort: BeatStars before YouTube so its URL can fill {beatstars_link}.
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

            connector = get_connector(provider)

            # Find the user's connection for this provider
            connection = await db.scalar(
                select(PlatformConnection).where(
                    PlatformConnection.user_id == user_id,
                    PlatformConnection.provider == provider,
                    PlatformConnection.status == PlatformStatus.connected,
                )
            )
            if connection is None:
                targets[provider_str] = {
                    "status": "failed",
                    "progress": 0,
                    "error": "Platform not connected",
                }
                platform_statuses[provider_str] = BeatPlatformStatus.failed
                any_failed = True
                continue

            targets[provider_str] = {"status": "uploading", "progress": 0}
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

            # Per-target progress callback. The connector calls this from a
            # worker thread; we hop back to the asyncio loop to flush the
            # progress to the DB so the polling client can see it advance.
            loop = asyncio.get_running_loop()
            last: dict = {"pct": 0, "detail": None}
            # One AsyncSession can't run two commits at once. Async connectors
            # (BeatStars HTTP) report progress from the loop itself, so updates
            # can overlap — serialize them, and drain them before the job's own
            # commits below.
            commit_lock = asyncio.Lock()
            pending: list = []

            def _on_progress(pct: int, detail: str | None = None, p=provider_str) -> None:
                # Throttle: connectors may report every chunk, so only commit
                # when the bar moves a whole point or the status line changes.
                moved = pct > last["pct"]
                changed = detail is not None and detail != last["detail"]
                if not (moved or changed):
                    return
                last["pct"] = max(pct, last["pct"])
                if changed:
                    last["detail"] = detail

                async def _update() -> None:
                    snapshot = dict(job.targets or {})
                    current = dict(snapshot.get(p) or {})
                    current["progress"] = last["pct"]
                    if last["detail"] is not None:
                        current["detail"] = last["detail"]
                    current.setdefault("status", "uploading")
                    snapshot[p] = current
                    job.targets = snapshot
                    job.progress = _overall_progress(snapshot)
                    async with commit_lock:
                        try:
                            await db.commit()
                        except Exception:
                            log.exception("progress commit failed for job %s", job_id)

                pending.append(asyncio.run_coroutine_threadsafe(_update(), loop))

            try:
                try:
                    handle = await connector.upload(
                        connection,
                        file_path=primary_path,
                        meta=meta,
                        progress_cb=_on_progress,
                    )
                finally:
                    await asyncio.gather(
                        *(asyncio.wrap_future(f) for f in pending), return_exceptions=True
                    )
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

                # Persist any fresh session/cookie state the connector captured
                # (BeatStars rotates cookies; keeping them current means next
                # upload skips re-login and the onboarding carousel).
                if handle.session_data is not None:
                    from app.security import encrypt_token
                    from app.services.platforms._browser import (
                        serialize_storage_state,
                    )

                    connection.session_data_encrypted = encrypt_token(
                        serialize_storage_state(handle.session_data)
                    )
                    await db.commit()
            except Exception as exc:  # noqa: BLE001
                log.exception("Upload to %s failed for job %s", provider, job_id)
                if isinstance(exc, PlatformSessionExpired):
                    # Flag the connection so the Platforms page asks for a
                    # reconnect, instead of every upload failing the same way.
                    connection.status = PlatformStatus.error
                    connection.last_error = str(exc)[:500]
                # Connectors may attach a refreshed session to the error (BeatStars
                # rotates refresh tokens) — persist it so the next upload works.
                failed_session = getattr(exc, "session_data", None)
                if failed_session is not None and not isinstance(exc, PlatformSessionExpired):
                    from app.security import encrypt_token
                    from app.services.platforms._browser import serialize_storage_state

                    connection.session_data_encrypted = encrypt_token(
                        serialize_storage_state(failed_session)
                    )
                targets[provider_str] = {
                    "status": "failed",
                    "progress": 0,
                    "error": str(exc)[:500],
                }
                platform_statuses[provider_str] = BeatPlatformStatus.failed
                any_failed = True

            job.targets = dict(targets)
            job.progress = _overall_progress(targets)
            await db.commit()

        # Final status — make sure latest target snapshot is persisted
        job.targets = dict(targets)
        if any_succeeded and not any_failed:
            job.status = UploadStatus.done
            job.progress = 100
        elif any_succeeded:
            job.status = UploadStatus.done  # partial success — still done overall
            job.progress = 100
        else:
            job.status = UploadStatus.failed
            job.error = "All targets failed"

        # Every platform has the beat, so nothing will retry it: drop the job's
        # stored copies (stems and masters add up fast across re-exports).
        # The cover art stays; it's small and the upload list shows it.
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

        # Create a Beat record so it shows in Library. A retry updates the one
        # the first run made instead of adding the beat to the Library twice.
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
