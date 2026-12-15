"""Render a beat from FL Studio into the files the Upload page needs.

Desktop only. One render at a time (it drives FL's window). Renders live in
``storage/fl-renders/<id>/``; starting a new one deletes the old ones, since
the Upload page copies the files into the upload itself.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import uuid
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

from app.schemas.fl_studio import (
    FlFileRole,
    FlOpenOut,
    FlPickOut,
    FlRenderCreate,
    FlRenderFile,
    FlRenderOut,
    FlStudioOut,
)
from app.services import companion_window, fl_render
from app.services.fl_package import Package, PackageError, package_render, safe_name
from app.services.storage import storage_root

log = logging.getLogger(__name__)
router = APIRouter(prefix="/fl-studio", tags=["fl-studio"])


@dataclass
class _Render:
    id: str
    dir: Path
    status: str = "rendering"
    message: str = "Starting"
    package: Package | None = None
    task: asyncio.Task | None = field(default=None, repr=False)

    def out(self) -> FlRenderOut:
        files: list[FlRenderFile] = []
        if self.package:
            for role, path in _files(self.package).items():
                files.append(FlRenderFile(role=role, name=path.name, size_bytes=path.stat().st_size))
        return FlRenderOut(id=self.id, status=self.status, message=self.message, files=files)


_renders: dict[str, _Render] = {}
_pick_lock = asyncio.Lock()
_start_lock = asyncio.Lock()


def _files(package: Package) -> dict[FlFileRole, Path]:
    return {"tagged": package.mp3, "master": package.wav, "stems": package.stems_zip}


def _renders_root() -> Path:
    return storage_root() / "fl-renders"


@router.get("", response_model=FlStudioOut)
async def get_fl_studio() -> FlStudioOut:
    install = fl_render.find_install()
    return FlStudioOut(installed=install is not None, name=install.name if install else None)


@router.get("/open", response_model=FlOpenOut)
async def get_open_project() -> FlOpenOut:
    open_project = await asyncio.to_thread(fl_render.find_open_project)
    if open_project is None:
        return FlOpenOut(running=False)
    return FlOpenOut(running=True, project=open_project.name)


@router.post("/pick", response_model=FlPickOut)
async def pick_project() -> FlPickOut:
    if _pick_lock.locked():
        raise HTTPException(status.HTTP_409_CONFLICT, "The file picker is already open")
    async with _pick_lock:
        path = await asyncio.to_thread(fl_render.pick_project)
    return FlPickOut(path=str(path) if path else None)


@router.post("/renders", response_model=FlRenderOut, status_code=status.HTTP_202_ACCEPTED)
async def start_render(body: FlRenderCreate) -> FlRenderOut:
    return (await begin_render(body)).out()


async def begin_render(body: FlRenderCreate) -> _Render:
    """Start a render (one at a time; the FL companion shares this). The
    returned render's ``task`` finishes when it's done or failed.

    While it drives FL's windows, the companion's bubble is moved aside: the
    render clicks and reads pixels in FL's dialogs, so nothing may cover them
    or take focus."""
    # From the "already running?" check until the render is registered: the
    # checks await (FL running?), and a second start in that gap would pass
    # them too, then wipe the first render's folder and drive FL alongside it.
    async with _start_lock:
        return await _begin(body)


def rendering() -> bool:
    return any(r.status == "rendering" for r in _renders.values())


async def _begin(body: FlRenderCreate) -> _Render:
    if rendering():
        raise HTTPException(status.HTTP_409_CONFLICT, "A render is already running")
    # Rendering the open project drives the running FL, so only opening a
    # project needs the install.
    install: fl_render.FlInstall | None = None
    project: Path | None = None
    if body.project_path is None:
        if not await asyncio.to_thread(fl_render.is_fl_running):
            raise HTTPException(status.HTTP_409_CONFLICT, "FL Studio isn't open")
    else:
        install = fl_render.find_install()
        if install is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "FL Studio isn't installed")
        project = Path(body.project_path)
        if project.suffix.lower() != ".flp" or not project.is_file():
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose an FL Studio project (.flp)"
            )
    try:
        fallback_name = safe_name(body.title)
    except PackageError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    root = _renders_root()
    shutil.rmtree(root, ignore_errors=True)
    _renders.clear()
    render_id = uuid.uuid4().hex
    render = _Render(id=render_id, dir=root / render_id)
    (render.dir / "fl").mkdir(parents=True)
    _renders[render.id] = render
    if project is not None:
        name = project.stem
    else:
        open_project = await asyncio.to_thread(fl_render.find_open_project)
        name = (open_project.name if open_project else None) or body.title
    companion_window.window.start_export(name)
    render.task = asyncio.create_task(_run(render, install, project, fallback_name, body))
    return render


async def _run(
    render: _Render,
    install: fl_render.FlInstall | None,
    project: Path | None,
    fallback_name: str,
    body: FlRenderCreate,
) -> None:
    def on_status(message: str) -> None:
        render.message = message

    loop = asyncio.get_running_loop()

    def on_driven() -> None:  # called from the render's thread
        loop.call_soon_threadsafe(companion_window.window.driven)

    try:
        if project is None:
            stem = await asyncio.to_thread(
                partial(fl_render.render_open_project, on_driven=on_driven),
                render.dir / "fl",
                fallback_name,
                on_status,
            )
        else:
            stem = await asyncio.to_thread(
                fl_render.render_project, install, project, render.dir / "fl", on_status
            )
        render.message = "Packaging the files"
        render.package = await asyncio.to_thread(
            package_render,
            render.dir / "fl",
            stem,
            render.dir / "out",
            name=body.title,
            bpm=body.bpm,
            key=body.music_key,
        )
        shutil.rmtree(render.dir / "fl", ignore_errors=True)
        render.status, render.message = "done", "Rendered"
    except (fl_render.FlRenderError, PackageError) as exc:
        log.warning("FL Studio render failed: %s", exc)
        render.status, render.message = "failed", str(exc)
    except Exception:
        log.exception("FL Studio render crashed")
        render.status, render.message = "failed", "The render failed. See the log for details."
    finally:
        # Also ends the driving: opening a project (FL closed) never reports
        # "driven", and a render can fail before it does.
        companion_window.window.finish_export(ok=render.status == "done")


def _get(render_id: str) -> _Render:
    render = _renders.get(render_id)
    if render is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Render not found")
    return render


@router.get("/renders/{render_id}", response_model=FlRenderOut)
async def get_render(render_id: str) -> FlRenderOut:
    return _get(render_id).out()


@router.get("/renders/{render_id}/files/{role}")
async def get_render_file(render_id: str, role: FlFileRole) -> FileResponse:
    render = _get(render_id)
    if render.package is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The render hasn't finished")
    path = _files(render.package)[role]
    return FileResponse(path, filename=path.name)
