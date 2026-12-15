from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.models.platform import PlatformConnection, PlatformProvider


class ProgressCallback(Protocol):
    """Optional callback connectors call during long uploads.

    ``pct`` is 0–100. ``detail`` is a short user-facing line for what's
    happening now ("Uploading stems (325 MB)"); ``None`` keeps the previous
    one. Sync on purpose: the sync SDKs (google-api-python-client,
    Playwright) call it from a worker thread, and the implementation handles
    the hop back to the event loop.
    """

    def __call__(self, pct: int, detail: str | None = None) -> None: ...


class SessionCallback(Protocol):
    """Saves a connector's session the moment it rotates, mid-upload.

    For platforms whose refresh tokens are single-use (BeatStars): once a
    refresh succeeds the stored token is dead, and quitting the app runs no
    cleanup, so the new one must be saved before the long part of the upload,
    not only handed back at the end. Async and awaited, unlike
    ``ProgressCallback``: the save has to land before the upload goes on.
    """

    async def __call__(self, session_data: dict) -> None: ...


def human_size(n: int) -> str:
    """File size for progress lines; matches the frontend's formatBytes."""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f}".removesuffix(".0") + f" {unit}"
        size /= 1024
    raise AssertionError("unreachable")


class PlatformSessionExpired(Exception):
    """A connection's stored sign-in no longer works; the user must reconnect.

    The job runner marks the connection as errored so the Platforms page
    prompts for it, instead of every upload failing with a generic error.
    """


class AuthMethod(str, enum.Enum):
    oauth = "oauth"
    headless = "headless"  # username/password login instead of OAuth (BeatStars)


@dataclass
class OAuthRedirect:
    authorize_url: str
    state: str


@dataclass
class UploadHandle:
    """Returned by a finished upload: the platform's id and link for the beat.

    For headless connectors, `session_data` is the session the upload ended
    with (for BeatStars, possibly rotated tokens). The job runner writes it back
    to the PlatformConnection so the next upload uses it. Opaque to the API
    layer.
    """

    external_id: str
    public_url: str | None = None
    session_data: dict | None = None


@dataclass
class BeatMetadata:
    title: str
    tags: list[str]
    bpm: int | None
    music_key: str | None
    price_cents: int | None
    # File paths by role, each set only if the user uploaded it. Connectors use
    # them to decide which slots and licenses apply. `file_path` on
    # PlatformConnector.upload is the "primary" file, for connectors that take a
    # single audio file. YouTube ignores it and makes a video from master/tagged
    # and artwork (services/video.py).
    master_path: "Path | None" = None  # noqa: F821
    tagged_path: "Path | None" = None  # noqa: F821
    stems_path: "Path | None" = None  # noqa: F821
    artwork_path: "Path | None" = None  # noqa: F821 — cover art (PNG/JPG)
    video_path: "Path | None" = None  # noqa: F821 — MP4/MOV/WEBM, YouTube only
    # 'AUTO' | 'EXCLUSIVE' | 'PREMIUM_PLUS' | 'PREMIUM' | 'UNLIMITED' | None
    license_type: str | None = None
    # User-picked genre label (e.g. "Hip Hop", "Trap"); BeatStars maps it to its enum.
    genre: str | None = None
    # YouTube only: the description with placeholders (including
    # {beatstars_link}) already filled in by the job processor. None elsewhere.
    description: str | None = None
    # A draft this platform made on an earlier, failed attempt (BeatStars'
    # track id; YouTube's upload session, encrypted). A retry finishes that
    # draft instead of making another, so a publish that went through without
    # us hearing back is never repeated. Never shown to the page.
    draft_id: str | None = None
    # Awaited once a new draft exists, before any file goes up, so its id is
    # saved even if the app quits mid-upload.
    draft_cb: Callable[[str], Awaitable[None]] | None = None


class PlatformConnector(ABC):
    """The contract every upload target implements, so the API layer stays provider-agnostic."""

    provider: PlatformProvider
    method: AuthMethod
    display_name: str

    def is_configured(self) -> bool:
        """Whether this connector has everything it needs to connect.

        OAuth connectors that need operator credentials (client id/secret)
        override this, so the UI shows "Coming soon" instead of a Connect button
        that errors.
        """
        return True

    @abstractmethod
    async def start_authorize(self, *, user_id: int) -> OAuthRedirect:
        """For OAuth: return the authorize URL and state."""

    @abstractmethod
    async def complete_authorize(
        self, *, code: str, state: str
    ) -> dict:
        """Exchange the code for tokens. Returns the fields to persist on PlatformConnection."""

    @abstractmethod
    async def disconnect(self, connection: PlatformConnection) -> None:
        """Revoke tokens on the platform side if supported."""

    @abstractmethod
    async def upload(
        self,
        connection: PlatformConnection,
        *,
        file_path: Path,
        meta: BeatMetadata,
        progress_cb: ProgressCallback | None = None,
        session_cb: SessionCallback | None = None,
    ) -> UploadHandle:
        """Upload the beat and return a handle once the platform has it.

        ``progress_cb`` (see ``ProgressCallback``): connectors that can report
        progress call it; others ignore it. It works from a worker thread or
        the event loop.

        ``session_cb`` (see ``SessionCallback``): a connector that rotates its
        session during the upload awaits it with the new session right away.
        Others ignore it. The end-of-upload hand-back (``session_data``) still
        applies either way.
        """
