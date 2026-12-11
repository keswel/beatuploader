"""Desktop only: the Upload draft and UI prefs, kept in the data folder so they
survive closing the app (see services/local_state.py for why not the page)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import ValidationError

from app.schemas.local_state import (
    DraftFileOut,
    DraftMeta,
    DraftOut,
    DraftRole,
    PrefsOut,
    PrefsUpdate,
)
from app.api import companion
from app.services import autostart, local_state

log = logging.getLogger(__name__)
router = APIRouter(tags=["local-state"])

# One writer at a time: the page saves a slot while the producer may already be
# replacing it, and clearing the draft must not race a save still in flight.
_draft_lock = asyncio.Lock()


def _file_out(role: DraftRole, path: Path) -> DraftFileOut:
    st = path.stat()
    return DraftFileOut(
        role=role,
        name=path.name,
        size_bytes=st.st_size,
        saved_at=datetime.fromtimestamp(st.st_mtime, tz=UTC),
    )


@router.get("/draft", response_model=DraftOut)
async def get_draft() -> DraftOut:
    raw = local_state.read_meta()
    meta = None
    if raw is not None:
        try:
            meta = DraftMeta.model_validate(raw)
        except ValidationError:
            log.warning("Ignoring an unreadable Upload draft")
    files = [_file_out(role, path) for role, path in local_state.draft_files()]
    return DraftOut(meta=meta, files=files)


@router.put("/draft/meta", status_code=status.HTTP_204_NO_CONTENT)
async def put_draft_meta(meta: DraftMeta) -> None:
    async with _draft_lock:
        local_state.write_meta(meta.model_dump(mode="json"))


@router.put("/draft/files/{role}", response_model=DraftFileOut)
async def put_draft_file(role: DraftRole, file: UploadFile) -> DraftFileOut:
    async with _draft_lock:
        path = await local_state.save_draft_file(role, file)
    return _file_out(role, path)


@router.get("/draft/files/{role}")
async def get_draft_file(role: DraftRole) -> FileResponse:
    path = local_state.draft_file(role)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That slot is empty")
    return FileResponse(path, filename=path.name)


@router.delete("/draft/files/{role}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_draft_file(role: DraftRole) -> None:
    async with _draft_lock:
        local_state.remove_draft_file(role)


@router.delete("/draft", status_code=status.HTTP_204_NO_CONTENT)
async def delete_draft() -> None:
    async with _draft_lock:
        local_state.clear_draft()


@router.get("/prefs", response_model=PrefsOut)
async def get_prefs() -> PrefsOut:
    return local_state.read_prefs()


@router.patch("/prefs", response_model=PrefsOut)
async def patch_prefs(update: PrefsUpdate) -> PrefsOut:
    changes = update.model_dump(exclude_unset=True)
    for name in ("companion_enabled", "start_with_windows"):
        if changes.get(name, False) is None:
            del changes[name]  # these are on/off; null isn't a third state
    if "start_with_windows" in changes:
        try:
            autostart.set_enabled(changes["start_with_windows"])
        except autostart.AutostartUnavailable:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Starting with Windows works in the installed app only"
            ) from None
        except OSError:
            log.exception("Couldn't change the startup entry")
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR, "Couldn't change the startup setting"
            ) from None
    before = local_state.read_prefs()
    prefs = local_state.update_prefs(**changes)
    # The companion's windows read these from the long-poll.
    if (prefs.companion_enabled, prefs.theme) != (before.companion_enabled, before.theme):
        companion.notify_window()
    return prefs
