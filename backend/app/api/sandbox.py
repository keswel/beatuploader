"""Sandbox mode only (`beatuploader --sandbox`): see what the fake platforms
were asked to publish, and change what they do next. Mounted only in the
sandbox; the page never calls it."""
from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, status

from app.config import get_settings
from app.schemas.sandbox import SandboxMode, SandboxOut
from app.services.collab import instance
from app.services.platforms import sandbox

router = APIRouter(prefix="/sandbox", tags=["sandbox"])


def _state() -> SandboxOut:
    return SandboxOut(
        data_dir=get_settings().data_dir,
        modes=dict(sandbox.STATE.modes),
        published=[asdict(p) for p in sandbox.STATE.published],
        friend_code=instance.sandbox_friend.me if instance.sandbox_friend else "",
    )


@router.get("", response_model=SandboxOut)
async def get_sandbox() -> SandboxOut:
    return _state()


@router.put("/mode", response_model=SandboxOut)
async def set_mode(payload: SandboxMode) -> SandboxOut:
    """What this platform's next uploads do (``ok`` clears it)."""
    if payload.provider not in sandbox.CONNECTABLE:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail="The sandbox fakes only BeatStars and YouTube."
        )
    sandbox.set_mode(payload.provider, payload.mode)
    return _state()


@router.post("/friend/share", status_code=status.HTTP_204_NO_CONTENT)
async def friend_share() -> None:
    """The fake friend shares a version: of the track you have together, or a
    new one."""
    await instance.sandbox_friend_shares()


@router.post("/reset", response_model=SandboxOut)
async def reset() -> SandboxOut:
    """Every platform back to "ok" and connected, and the published list
    cleared. Uploads and the library stay: a launch makes a fresh folder."""
    sandbox.reset()
    await sandbox.connect_all()
    return _state()
