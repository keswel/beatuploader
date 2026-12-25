"""Sharing tracks with friends. Desktop only; the work is in services/collab.

A share renders the project open in FL (the Upload page's render, shared, so
still one at a time) and sends the files to friends instead of a platform."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.api import fl_studio
from app.deps import DbSession
from app.models.collab import (
    CollabMark,
    CollabPeer,
    CollabProfile,
    CollabTrack,
    CollabVersion,
)
from app.schemas.collab import (
    CollabFriendAdd,
    CollabFriendOut,
    CollabMemberOut,
    CollabMembersUpdate,
    CollabOut,
    CollabProfileUpdate,
    CollabShareCreate,
    CollabShareOut,
    CollabTrackOut,
    CollabVersionOut,
    CollabWorkingUpdate,
)
from app.schemas.fl_studio import FlRenderCreate
from app.services.collab.instance import get_collab
from app.services.collab.node import Collab, CollabError, has_files, track_body, version_body
from app.services.collab.transport import PeerUnreachable

log = logging.getLogger(__name__)
router = APIRouter(prefix="/collab", tags=["collab"])


def _refused(exc: CollabError) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(exc))


def _when(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, UTC)


# ---------------------------------------------------------------- state


@router.get("", response_model=CollabOut)
async def get_state(db: DbSession) -> CollabOut:
    collab = get_collab()
    profile = await db.get(CollabProfile, 1)
    if profile is None or not profile.enabled:
        return CollabOut(
            enabled=False, failed=False, name=profile.name if profile else "", code="",
            friends=[], tracks=[],
        )  # fmt: skip
    peers = (await db.scalars(select(CollabPeer).order_by(CollabPeer.name))).all()
    tracks = await db.scalars(select(CollabTrack).where(~CollabTrack.left))
    marks: dict[str, dict[str, dict]] = {}
    for mark in await db.scalars(select(CollabMark)):
        marks.setdefault(mark.track_id, {})[mark.member] = mark.record["body"]
    versions: dict[str, list[CollabVersion]] = {}
    for version in await db.scalars(select(CollabVersion)):
        versions.setdefault(version.track_id, []).append(version)
    out = [
        _track_out(collab, t, versions.get(t.id, []), marks.get(t.id, {}))
        for t in tracks
        if versions.get(t.id)
    ]
    out.sort(key=lambda t: t.versions[0].created_at, reverse=True)
    return CollabOut(
        enabled=True,
        failed=not collab.running,
        name=profile.name,
        code=collab.me,
        friends=[
            CollabFriendOut(id=p.id, name=p.name, status=p.status, online=collab.online(p.id))
            for p in peers
            if p.status != "blocked"
        ],
        tracks=out,
    )


def _track_out(
    collab: Collab, track: CollabTrack, versions: list[CollabVersion], marks: dict[str, dict]
) -> CollabTrackOut:
    body = track_body(track)
    members = []
    for m in body.members:
        mark = marks.get(m.id)
        you = m.id == collab.me
        members.append(
            CollabMemberOut(
                id=m.id,
                name=m.name,
                you=you,
                online=you or collab.online(m.id),
                working_since=_when(mark["at"]) if mark and mark["on"] else None,
            )
        )
    shown = [_version_out(collab, v) for v in versions]
    shown.sort(key=lambda v: (v.number, v.created_at), reverse=True)
    return CollabTrackOut(
        id=track.id,
        title=body.title,
        yours=track.record["by"] == collab.me,
        project=track.project,
        members=members,
        versions=shown,
    )


def _version_out(collab: Collab, version: CollabVersion) -> CollabVersionOut:
    body = version_body(version)
    download = collab.downloads.get(version.id)
    return CollabVersionOut(
        id=version.id,
        number=body.number,
        author=body.author_name,
        yours=version.record["by"] == collab.me,
        created_at=_when(body.created_at),
        note=body.note,
        bpm=body.bpm,
        music_key=body.music_key,
        size_bytes=body.size,
        stems=sum(f.kind == "stem" for f in body.files),
        seen=version.seen,
        state="remote" if version.state == "ready" and not has_files(version) else version.state,
        done_bytes=download.done if download else 0,
        waiting=download.waiting if download else None,
    )


@router.put("/profile", status_code=status.HTTP_204_NO_CONTENT)
async def put_profile(body: CollabProfileUpdate) -> None:
    try:
        await get_collab().set_profile(body.name, body.enabled)
    except CollabError as exc:
        raise _refused(exc) from exc
    except PeerUnreachable:
        log.exception("Couldn't turn sharing on")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Couldn't connect. Check your internet connection and try again.",
        ) from None


@router.post("/seen", status_code=status.HTTP_204_NO_CONTENT)
async def put_seen() -> None:
    await get_collab().mark_seen()


# -------------------------------------------------------------- friends


@router.post("/friends", status_code=status.HTTP_204_NO_CONTENT)
async def add_friend(body: CollabFriendAdd) -> None:
    """Ask someone to be friends, or accept their request."""
    try:
        await get_collab().add_friend(body.code)
    except CollabError as exc:
        raise _refused(exc) from exc


@router.delete("/friends/{friend_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_friend(friend_id: str) -> None:
    await get_collab().remove_friend(friend_id)


# --------------------------------------------------------------- tracks


@router.put("/tracks/{track_id}/members", status_code=status.HTTP_204_NO_CONTENT)
async def put_members(track_id: str, body: CollabMembersUpdate) -> None:
    try:
        await get_collab().set_members(track_id, body.friends)
    except CollabError as exc:
        raise _refused(exc) from exc


@router.put("/tracks/{track_id}/working", status_code=status.HTTP_204_NO_CONTENT)
async def put_working(track_id: str, body: CollabWorkingUpdate) -> None:
    try:
        await get_collab().mark_working(track_id, body.working)
    except CollabError as exc:
        raise _refused(exc) from exc


@router.delete("/tracks/{track_id}", status_code=status.HTTP_204_NO_CONTENT)
async def leave_track(track_id: str) -> None:
    try:
        await get_collab().leave(track_id)
    except CollabError as exc:
        raise _refused(exc) from exc


# ------------------------------------------------------------- versions


@router.post("/versions/{version_id}/download", status_code=status.HTTP_204_NO_CONTENT)
async def download_version(version_id: str) -> None:
    try:
        await get_collab().download(version_id)
    except CollabError as exc:
        raise _refused(exc) from exc
    except OSError:
        log.exception("Couldn't make the folder for shared files")
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Couldn't make a folder in your Documents. Check the drive it's on and try again.",
        ) from None


@router.delete("/versions/{version_id}/download", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_download(version_id: str) -> None:
    await get_collab().cancel_download(version_id)


@router.post("/versions/{version_id}/open", status_code=status.HTTP_204_NO_CONTENT)
async def open_version(version_id: str, db: DbSession) -> None:
    """Show the files in Explorer, ready to drag into FL Studio."""
    version = await db.get(CollabVersion, version_id)
    if version is None or not has_files(version):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That folder was moved or deleted.")
    stems = Path(version.folder) / "Stems"
    subprocess.Popen(["explorer.exe", str(stems if stems.is_dir() else version.folder)])


# --------------------------------------------------------------- shares


@dataclass
class _Share:
    id: str
    render: fl_studio._Render
    phase: str = "rendering"
    message: str = ""
    # Held so the event loop can't drop the task mid-run.
    task: asyncio.Task | None = field(default=None, repr=False)

    def out(self) -> CollabShareOut:
        message = self.render.message if self.phase == "rendering" else self.message
        return CollabShareOut(id=self.id, phase=self.phase, message=message)


_shares: dict[str, _Share] = {}


@router.post("/shares", response_model=CollabShareOut, status_code=status.HTTP_202_ACCEPTED)
async def start_share(body: CollabShareCreate) -> CollabShareOut:
    try:
        await get_collab().check_share(body.track_id, body.friends)
    except CollabError as exc:
        raise _refused(exc) from exc
    render = await fl_studio.begin_render(
        FlRenderCreate(title=body.title, bpm=body.bpm, music_key=body.music_key)
    )
    _shares.clear()
    share = _Share(id=uuid.uuid4().hex, render=render)
    _shares[share.id] = share
    share.task = asyncio.create_task(_finish(share, body))
    return share.out()


@router.get("/shares/{share_id}", response_model=CollabShareOut)
async def get_share(share_id: str) -> CollabShareOut:
    share = _shares.get(share_id)
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Share not found")
    return share.out()


async def _finish(share: _Share, body: CollabShareCreate) -> None:
    render = share.render
    try:
        await render.task
        if render.status != "done" or render.package is None:
            share.phase, share.message = "failed", render.message
            return
        share.phase, share.message = "sharing", "Getting the files ready"
        await get_collab().share(
            render.package,
            track_id=body.track_id,
            title=body.title,
            friends=body.friends,
            bpm=body.bpm,
            music_key=body.music_key,
            note=body.note,
            project=body.project,
        )
        share.phase, share.message = "done", "Shared"
    except CollabError as exc:
        share.phase, share.message = "failed", str(exc)
    except (OSError, ValueError, zipfile.BadZipFile, SQLAlchemyError):
        log.exception("Sharing a track failed")
        share.phase, share.message = "failed", "Couldn't share it. See the log for details."
