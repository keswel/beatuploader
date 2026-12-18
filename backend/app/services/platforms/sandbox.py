"""Fake platforms for sandbox mode (`beatuploader --sandbox`, app/sandbox.py).

In the sandbox the registry holds only these. They keep the connector contract
(`base.py`): progress through `progress_cb`, the draft reported through
`meta.draft_cb` before the files "go up", a retry finishing `meta.draft_id`.
They send nothing anywhere, so the whole pipeline runs without an account.

Each platform has a mode that decides what its next uploads do, and each mode
takes one of the paths the job runner has for an outcome:

- ok: publishes.
- slow: publishes, over ~12 s, for watching progress or cancelling.
- expired: the sign-in no longer works. The connection is flagged "reconnect".
- unreachable: a network blip. The target fails, the connection stays.
- refused: the platform rejects the beat after its draft exists. A retry
  finishes that draft.
- crash: an internal error. The producer sees the generic message.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.deps import get_local_user
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.security import encrypt_token
from app.services.platforms.base import (
    BeatMetadata,
    PlatformConnector,
    PlatformSessionExpired,
    ProgressCallback,
    SessionCallback,
    UploadHandle,
)

MODES = ("ok", "slow", "expired", "unreachable", "refused", "crash")

# What the Platforms page lists on desktop; these start out connected.
CONNECTABLE = (PlatformProvider.youtube, PlatformProvider.beatstars)

_STEPS = (
    (10, "Preparing"),
    (40, "Uploading files"),
    (80, "Processing"),
    (99, "Publishing"),
)


@dataclass
class Published:
    """What a fake platform was asked to publish, for agents to check."""

    provider: str
    external_id: str
    title: str
    tags: list[str]
    description: str | None
    # File role -> size in bytes, for the files the job really handed over.
    files: dict[str, int]
    at: str


@dataclass
class _State:
    modes: dict[str, str] = field(default_factory=dict)
    published: list[Published] = field(default_factory=list)

    def mode(self, provider: PlatformProvider) -> str:
        return self.modes.get(provider.value, "ok")


STATE = _State()


def set_mode(provider: PlatformProvider, mode: str) -> None:
    if provider not in CONNECTABLE:
        raise ValueError(f"The sandbox has no fake {provider.value}.")
    if mode not in MODES:
        raise ValueError(f"Unknown sandbox mode {mode!r}. Use one of: {', '.join(MODES)}.")
    if mode == "ok":
        STATE.modes.pop(provider.value, None)
    else:
        STATE.modes[provider.value] = mode


def load_modes(spec: str) -> None:
    """Apply "beatstars=expired,youtube=slow" (the launch flag)."""
    for part in (p.strip() for p in spec.split(",") if p.strip()):
        name, sep, mode = part.partition("=")
        try:
            if not sep:
                raise ValueError(f"{part!r} should look like platform=mode.")
            set_mode(PlatformProvider(name.strip()), mode.strip())
        except ValueError as exc:
            raise ValueError(f"Bad sandbox failure setting: {exc}") from None


def reset() -> None:
    STATE.modes.clear()
    STATE.published.clear()


class SandboxConnector(PlatformConnector):
    """Stands in for a real connector: same provider and name, no network."""

    def __init__(self, real: PlatformConnector) -> None:
        self.provider = real.provider
        self.method = real.method
        self.display_name = real.display_name
        self._real = real

    def is_configured(self) -> bool:
        # The platforms the sandbox fakes need no credentials; the rest show
        # as the real app shows them.
        return self.provider in CONNECTABLE or self._real.is_configured()

    async def start_authorize(self, *, user_id: int):
        # The connect routes sign in at once in the sandbox and never get here.
        raise NotImplementedError("The sandbox connects without a sign-in page.")

    async def complete_authorize(self, *, code: str, state: str) -> dict:
        raise NotImplementedError("The sandbox connects without a sign-in page.")

    async def disconnect(self, connection: PlatformConnection) -> None:
        return None

    async def upload(
        self,
        connection: PlatformConnection,
        *,
        file_path: Path,
        meta: BeatMetadata,
        progress_cb: ProgressCallback | None = None,
        session_cb: SessionCallback | None = None,
    ) -> UploadHandle:
        name = self.display_name
        mode = STATE.mode(self.provider)
        if mode == "expired":
            raise PlatformSessionExpired(f"Your {name} sign-in expired. Reconnect {name}.")

        files = {
            role: path.stat().st_size
            for role, path in (
                ("master", meta.master_path),
                ("tagged", meta.tagged_path),
                ("stems", meta.stems_path),
                ("artwork", meta.artwork_path),
                ("video", meta.video_path),
            )
            if path is not None and path.is_file()
        }
        if not files and file_path.is_file():
            files["file"] = file_path.stat().st_size

        draft = meta.draft_id
        if draft is None:
            # Unique across launches: a reused folder keeps old jobs, and a
            # repeated id would hide a new beat from `published`.
            draft = f"sandbox-{self.provider.value}-{uuid.uuid4().hex[:8]}"
            if meta.draft_cb is not None:
                await meta.draft_cb(draft)

        delay = 3.0 if mode == "slow" else 0.2
        for pct, detail in _STEPS:
            if mode == "unreachable" and pct >= 40:
                raise RuntimeError(f"Couldn't reach {name}. Check your connection and try again.")
            if mode == "refused" and pct >= 80:
                raise RuntimeError(
                    f"{name} refused this beat. Check its title, tags and files, then retry."
                )
            if mode == "crash" and pct >= 40:
                raise ValueError("sandbox crash")
            if progress_cb is not None:
                progress_cb(pct, detail)
            await asyncio.sleep(delay)

        # A retry that finishes a draft that already published adds nothing.
        if not any(p.external_id == draft for p in STATE.published):
            STATE.published.append(
                Published(
                    provider=self.provider.value,
                    external_id=draft,
                    title=meta.title,
                    tags=list(meta.tags),
                    description=meta.description,
                    files=files,
                    at=datetime.now(UTC).isoformat(),
                )
            )
        # .invalid never resolves, so the link can't reach a real site.
        return UploadHandle(
            external_id=draft, public_url=f"https://sandbox.invalid/{self.provider.value}/{draft}"
        )


async def connect(provider: PlatformProvider) -> None:
    """Make ``provider`` connected, as signing in would. Also what resets a
    flagged or disconnected one."""
    async with AsyncSessionLocal() as db:
        user = await get_local_user(db)
        row = await db.scalar(
            select(PlatformConnection).where(
                PlatformConnection.user_id == user.id,
                PlatformConnection.provider == provider,
            )
        )
        if row is None:
            row = PlatformConnection(user_id=user.id, provider=provider)
            db.add(row)
        row.status = PlatformStatus.connected
        row.last_error = None
        row.account_label = f"sandbox {provider.value}"
        row.connected_at = datetime.now(UTC)
        # Opaque stand-ins. Nothing reads them, and no real token is stored.
        row.access_token_encrypted = encrypt_token("sandbox")
        row.session_data_encrypted = encrypt_token("{}")
        await db.commit()


async def connect_all() -> None:
    for provider in CONNECTABLE:
        await connect(provider)
