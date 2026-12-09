from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.models.platform import PlatformConnection, PlatformProvider


class ProgressCallback(Protocol):
    """Optional callback connectors call during long uploads.

    ``pct`` is 0–100. ``detail`` is a short user-facing line for what's
    happening now ("Uploading stems (325 MB)"); ``None`` keeps the previous
    one. Sync on purpose — most platform SDKs are sync
    (google-api-python-client, Playwright) and call this from a worker thread;
    the callback's implementation handles any thread → asyncio hop.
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
    api_key = "api_key"
    headless = "headless"  # username/password via browser automation


@dataclass
class OAuthRedirect:
    authorize_url: str
    state: str


@dataclass
class UploadHandle:
    """Returned after kicking off an upload — used to poll status.

    For headless connectors, `session_data` carries the post-upload storage_state
    so the caller can write it back to the PlatformConnection. This means the
    next upload reuses warm cookies (skips BeatStars's onboarding carousel,
    keeps the session "trusted" for longer, etc.). Opaque to the API layer.
    """

    external_id: str
    public_url: str | None = None
    session_data: dict | None = None


@dataclass
class UploadProgress:
    progress: int  # 0–100
    status: str  # 'uploading' | 'done' | 'failed'
    error: str | None = None
    public_url: str | None = None


@dataclass
class BeatMetadata:
    title: str
    tags: list[str]
    bpm: int | None
    music_key: str | None
    price_cents: int | None
    # Original file paths by role — ALL optional, set by the job processor
    # based on what the user uploaded. Connectors should use these to decide
    # which slots/licenses are eligible. `file_path` (positional arg on
    # PlatformConnector.upload) is the "primary" file chosen by the processor
    # for connectors that only handle a single audio file. YouTube ignores it
    # and makes a video from master/tagged and artwork (services/video.py).
    master_path: "Path | None" = None  # noqa: F821
    tagged_path: "Path | None" = None  # noqa: F821
    stems_path: "Path | None" = None  # noqa: F821
    artwork_path: "Path | None" = None  # noqa: F821 — cover art (PNG/JPG)
    video_path: "Path | None" = None  # noqa: F821 — MP4/MOV/WEBM, YouTube only
    # 'AUTO' | 'EXCLUSIVE' | 'PREMIUM_PLUS' | 'PREMIUM' | 'UNLIMITED' | None
    license_type: str | None = None
    # User-picked genre label (e.g. "Hip Hop", "Trap"). Must match BeatStars's enum.
    genre: str | None = None
    # Pre-rendered YouTube description. Job processor handles template substitution
    # (including {beatstars_link}) and sets it for YouTube only; None elsewhere.
    description: str | None = None


class PlatformConnector(ABC):
    """Each upload target implements this contract. The API layer is provider-agnostic."""

    provider: PlatformProvider
    method: AuthMethod
    display_name: str

    def is_configured(self) -> bool:
        """Whether this connector has everything it needs to actually connect.

        Default True. OAuth connectors that require app-level credentials (a
        client_id/secret the operator must provision) override this, so the UI
        can show the platform as "Coming soon" until those creds are set instead
        of offering a Connect button that errors.
        """
        return True

    @abstractmethod
    async def start_authorize(self, *, user_id: int, redirect_uri: str) -> OAuthRedirect:
        """Begin connection flow. For OAuth: return authorize URL + state."""

    @abstractmethod
    async def complete_authorize(
        self, *, code: str, state: str, redirect_uri: str
    ) -> dict:
        """Exchange code for tokens. Returns dict to persist on PlatformConnection."""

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
        """Kick off an upload. Should not block on completion — return a handle.

        ``progress_cb`` (see ``ProgressCallback``) is optional; connectors may
        call it as the upload makes forward progress. Safe to ignore
        for connectors that can't surface progress (e.g. headless flows that
        run inside Playwright). Always called from a worker thread for the sync
        platform SDKs we use — the supplied callback handles the hop back to
        the asyncio loop.

        ``session_cb`` (see ``SessionCallback``): a connector that rotates its
        session during the upload awaits it with the new session right away.
        Others ignore it. The end-of-upload hand-back (``session_data``) still
        applies either way.
        """

    @abstractmethod
    async def poll(self, connection: PlatformConnection, handle: UploadHandle) -> UploadProgress:
        """Poll status of an in-flight upload."""
