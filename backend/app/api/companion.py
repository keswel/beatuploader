"""The FL Studio companion: the bubble the shell shows over FL Studio.

Desktop only. The bubble is a page like any other (``/companion``), so it gets
no Tauri IPC; the shell learns how to size or hide its window by long-polling
``GET /companion/window`` with the session secret it already holds.

A run renders the project open in FL (the Upload page's render, shared, so
still one at a time) and turns the files into an ordinary upload job, without
passing them through the webview.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import ValidationError

from app.api import fl_studio
from app.db import AsyncSessionLocal
from app.deps import CurrentUser
from app.models.upload import UploadJob, UploadStatus
from app.schemas.companion import (
    CompanionArtworkOut,
    CompanionForm,
    CompanionFormOut,
    CompanionMode,
    CompanionRunCreate,
    CompanionRunOut,
    CompanionWindowOut,
    CompanionWindowUpdate,
)
from app.schemas.fl_studio import FlRenderCreate
from app.schemas.upload import UploadCreate
from app.services import local_state
from app.services.fl_package import Package
from app.services.jobs import start_job
from app.services.storage import remove_upload, store_local_file

log = logging.getLogger(__name__)
router = APIRouter(prefix="/companion", tags=["companion"])


# ---------------------------------------------------------------- form

@router.get("/form", response_model=CompanionFormOut)
async def get_form() -> CompanionFormOut:
    form = CompanionForm()
    raw = local_state.read_companion_form()
    if raw is not None:
        try:
            form = CompanionForm.model_validate(raw)
        except ValidationError:
            log.warning("Ignoring an unreadable companion form")
    art = local_state.companion_artwork()
    artwork = CompanionArtworkOut(name=art.name, size_bytes=art.stat().st_size) if art else None
    return CompanionFormOut(form=form, artwork=artwork)


@router.put("/form", status_code=status.HTTP_204_NO_CONTENT)
async def put_form(form: CompanionForm) -> None:
    local_state.write_companion_form(form.model_dump(mode="json"))


@router.put("/artwork", response_model=CompanionArtworkOut)
async def put_artwork(file: UploadFile) -> CompanionArtworkOut:
    path = await local_state.save_companion_artwork(file)
    return CompanionArtworkOut(name=path.name, size_bytes=path.stat().st_size)


@router.get("/artwork")
async def get_artwork() -> FileResponse:
    path = local_state.companion_artwork()
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No cover art")
    return FileResponse(path, filename=path.name)


@router.delete("/artwork", status_code=status.HTTP_204_NO_CONTENT)
async def delete_artwork() -> None:
    local_state.remove_companion_artwork()


# -------------------------------------------------------------- window

class _Window:
    """What the bubble's window should look like. Every change bumps
    ``version`` and wakes the shell's long-poll."""

    def __init__(self) -> None:
        self.version = 0
        self.mode: CompanionMode = "collapsed"
        self.driving = False
        self._changed = asyncio.Event()

    def out(self) -> CompanionWindowOut:
        return CompanionWindowOut(
            version=self.version,
            mode=self.mode,
            driving=self.driving,
            enabled=local_state.read_prefs().companion_enabled,
        )

    def set(self, *, mode: CompanionMode | None = None, driving: bool | None = None) -> None:
        if mode is not None:
            self.mode = mode
        if driving is not None:
            self.driving = driving
        self.version += 1
        self._changed.set()
        self._changed = asyncio.Event()

    async def wait(self, since: int, timeout: float) -> None:
        if since != self.version:
            return
        try:
            await asyncio.wait_for(self._changed.wait(), timeout)
        except asyncio.TimeoutError:
            pass


_window = _Window()


def notify_window() -> None:
    """Wake the shell's long-poll: something it reads (a pref) changed."""
    _window.set()


@router.get("/window", response_model=CompanionWindowOut)
async def get_window(
    since: int = Query(default=-1),
    wait: float = Query(default=0, ge=0, le=30),
) -> CompanionWindowOut:
    """The window's state. With ``since`` (the version last seen) and
    ``wait``, answers as soon as it changes, or after ``wait`` seconds."""
    await _window.wait(since, wait)
    return _window.out()


@router.put("/window", response_model=CompanionWindowOut)
async def put_window(body: CompanionWindowUpdate) -> CompanionWindowOut:
    if body.mode != _window.mode:
        _window.set(mode=body.mode)
    return _window.out()


# ---------------------------------------------------------------- runs

@dataclass
class _Run:
    id: str
    render: fl_studio._Render
    phase: str = "rendering"
    message: str = "Starting"
    upload_id: int | None = None
    # Held so the event loop can't drop the task mid-run.
    task: asyncio.Task | None = field(default=None, repr=False)

    def out(self) -> CompanionRunOut:
        message = self.render.message if self.phase == "rendering" else self.message
        return CompanionRunOut(
            id=self.id, phase=self.phase, message=message, upload_id=self.upload_id
        )


_runs: dict[str, _Run] = {}


@router.post("/runs", response_model=CompanionRunOut, status_code=status.HTTP_202_ACCEPTED)
async def start_run(body: CompanionRunCreate, user: CurrentUser) -> CompanionRunOut:
    loop = asyncio.get_running_loop()

    def driven() -> None:  # called from the render's thread
        loop.call_soon_threadsafe(lambda: _window.set(driving=False))

    # Out of FL's way before the render touches its windows.
    _window.set(mode="collapsed", driving=True)
    try:
        render = await fl_studio.begin_render(
            FlRenderCreate(title=body.title, bpm=body.bpm, music_key=body.music_key),
            on_driven=driven,
        )
    except Exception:
        _window.set(driving=False)
        raise
    _runs.clear()
    run = _Run(id=uuid.uuid4().hex, render=render)
    _runs[run.id] = run
    run.task = asyncio.create_task(_finish(run, body, user.id))
    return run.out()


@router.get("/runs/{run_id}", response_model=CompanionRunOut)
async def get_run(run_id: str) -> CompanionRunOut:
    run = _runs.get(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    return run.out()


async def _finish(run: _Run, body: CompanionRunCreate, user_id: int) -> None:
    render = run.render
    try:
        await render.task
        if render.status != "done" or render.package is None:
            run.phase, run.message = "failed", render.message
            return
        run.message = "Starting the upload"
        run.upload_id = await _create_job(user_id, render.package, body)
        run.phase, run.message = "uploading", "Uploading"
    except Exception:
        log.exception("Companion run failed")
        run.phase, run.message = "failed", "The upload couldn't start. See the log for details."
    finally:
        # A render that failed before FL was driven never said so.
        if _window.driving:
            _window.set(driving=False)


async def _create_job(user_id: int, package: Package, body: CompanionRunCreate) -> int:
    """An upload job from the rendered files (moved, not copied) and the
    companion's cover art (copied: it's kept for the next beat)."""
    payload = UploadCreate(
        filename=package.mp3.name,
        size_bytes=0,
        targets=body.targets,
        title=body.title,
        tags=body.tags or None,
        bpm=body.bpm,
        music_key=body.music_key,
        genre=body.genre or None,
        description=body.description,
    )
    async with AsyncSessionLocal() as db:
        job = UploadJob(
            user_id=user_id,
            filename=package.mp3.name,
            size_bytes=0,
            status=UploadStatus.queued,
            targets={t.value: {"status": "queued", "progress": 0} for t in payload.targets},
            license_type=payload.license_type,
            genre=payload.genre,
            description=payload.description,
            payload_json=payload.model_dump(mode="json"),
        )
        db.add(job)
        await db.commit()
        await db.refresh(job)
        try:
            files: list[tuple[str, Path, bool]] = [
                ("tagged", package.mp3, True),
                ("master", package.wav, True),
                ("stems", package.stems_zip, True),
            ]
            artwork = local_state.companion_artwork()
            if artwork is not None:
                files.append(("artwork", artwork, False))
            total = 0
            for role, source, move in files:
                path, size = await asyncio.to_thread(
                    store_local_file, user_id, job.id, source, role, move=move
                )
                setattr(job, _COLUMNS[role], str(path))
                total += size
        except Exception:
            for path in job.stored_paths():
                remove_upload(path)
            await db.delete(job)
            await db.commit()
            raise
        job.size_bytes = total
        await db.commit()
        job_id = job.id
    start_job(job_id, user_id, payload)
    return job_id


_COLUMNS = {
    "tagged": "tagged_storage_path",
    "master": "storage_path",
    "stems": "stems_storage_path",
    "artwork": "artwork_storage_path",
}
