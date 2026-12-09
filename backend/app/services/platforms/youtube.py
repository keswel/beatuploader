from __future__ import annotations

import asyncio
import logging
import secrets
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from jose import jwt as jose_jwt

from app.config import get_settings
from app.models.platform import PlatformConnection, PlatformProvider
from app.security import decrypt_token, encrypt_token
from app.services.platforms.base import (
    AuthMethod,
    BeatMetadata,
    OAuthRedirect,
    PlatformConnector,
    ProgressCallback,
    UploadHandle,
    UploadProgress,
    human_size,
)
from app.services.video import make_still_video

log = logging.getLogger(__name__)

YOUTUBE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
YOUTUBE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def _callback_url() -> str:
    settings = get_settings()
    return f"{settings.backend_base_url.rstrip('/')}/api/platforms/youtube/callback"


def make_state(user_id: int) -> str:
    settings = get_settings()
    payload = {
        "uid": user_id,
        "provider": "youtube",
        "nonce": secrets.token_urlsafe(16),
        "exp": datetime.now(UTC) + timedelta(seconds=settings.oauth_state_expire_seconds),
    }
    return jose_jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def verify_state(state: str) -> int:
    settings = get_settings()
    payload = jose_jwt.decode(state, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    return int(payload["uid"])


class YouTubeConnector(PlatformConnector):
    provider = PlatformProvider.youtube
    method = AuthMethod.oauth
    display_name = "YouTube"

    def is_configured(self) -> bool:
        return bool(get_settings().youtube_client_id)

    async def start_authorize(self, *, user_id: int, redirect_uri: str) -> OAuthRedirect:
        settings = get_settings()
        if not settings.youtube_client_id:
            raise RuntimeError(
                "YOUTUBE_CLIENT_ID not set. See README for Google Cloud setup steps."
            )
        state = make_state(user_id)
        # Always use OUR callback URL — Google must match the one registered in console.
        # The redirect_uri argument is ignored for OAuth providers; we control the URL.
        params = {
            "client_id": settings.youtube_client_id,
            "redirect_uri": _callback_url(),
            "response_type": "code",
            "scope": " ".join(YOUTUBE_SCOPES),
            "access_type": "offline",
            "prompt": "consent",  # force refresh_token issuance every time
            "state": state,
        }
        from urllib.parse import urlencode

        authorize_url = f"{YOUTUBE_AUTH_URL}?{urlencode(params)}"
        return OAuthRedirect(authorize_url=authorize_url, state=state)

    async def complete_authorize(
        self, *, code: str, state: str, redirect_uri: str
    ) -> dict[str, Any]:
        import httpx

        settings = get_settings()
        async with httpx.AsyncClient() as client:
            res = await client.post(
                YOUTUBE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": settings.youtube_client_id,
                    "client_secret": settings.youtube_client_secret,
                    "redirect_uri": _callback_url(),
                    "grant_type": "authorization_code",
                },
                timeout=30.0,
            )
        res.raise_for_status()
        tokens = res.json()

        # Fetch channel info for a friendlier account label
        access_token = tokens["access_token"]
        async with httpx.AsyncClient() as client:
            ch = await client.get(
                "https://www.googleapis.com/youtube/v3/channels",
                params={"part": "snippet", "mine": "true"},
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=30.0,
            )
        label: str | None = None
        if ch.is_success:
            items = ch.json().get("items") or []
            if items:
                label = items[0].get("snippet", {}).get("title")

        expires_at = datetime.now(UTC) + timedelta(seconds=int(tokens.get("expires_in", 3600)))
        return {
            "access_token_encrypted": encrypt_token(access_token),
            "refresh_token_encrypted": (
                encrypt_token(tokens["refresh_token"]) if tokens.get("refresh_token") else None
            ),
            "expires_at": expires_at,
            "account_label": label or "YouTube channel",
        }

    async def disconnect(self, connection: PlatformConnection) -> None:
        # Optional: call https://oauth2.googleapis.com/revoke. Skipping to keep this MVP simple.
        return None

    def _credentials(self, connection: PlatformConnection) -> Credentials:
        settings = get_settings()
        if not connection.access_token_encrypted:
            raise RuntimeError("No access token on connection")
        access = decrypt_token(connection.access_token_encrypted)
        refresh = (
            decrypt_token(connection.refresh_token_encrypted)
            if connection.refresh_token_encrypted
            else None
        )
        return Credentials(
            token=access,
            refresh_token=refresh,
            token_uri=YOUTUBE_TOKEN_URL,
            client_id=settings.youtube_client_id,
            client_secret=settings.youtube_client_secret,
            scopes=YOUTUBE_SCOPES,
        )

    def _persist_refreshed_credentials(
        self,
        connection: PlatformConnection,
        creds: Credentials,
        original_access: str,
        original_refresh: str | None,
    ) -> None:
        # google-auth mutates the Credentials object in place when it refreshes.
        # Write any new values back so the DB doesn't keep a stale access token.
        if creds.token and creds.token != original_access:
            connection.access_token_encrypted = encrypt_token(creds.token)
            expiry = creds.expiry
            if expiry is not None:
                # creds.expiry is naive UTC; the column is timezone-aware
                connection.expires_at = (
                    expiry.replace(tzinfo=UTC) if expiry.tzinfo is None else expiry
                )
        if creds.refresh_token and creds.refresh_token != original_refresh:
            connection.refresh_token_encrypted = encrypt_token(creds.refresh_token)

    async def upload(
        self,
        connection: PlatformConnection,
        *,
        file_path: Path,
        meta: BeatMetadata,
        progress_cb: ProgressCallback | None = None,
    ) -> UploadHandle:
        if meta.video_path is not None:
            return await self._upload_video(connection, meta.video_path, meta, progress_cb)

        # YouTube only takes video files, so make one: the cover art (or black)
        # over the WAV, falling back to the tagged MP3.
        audio = meta.master_path or meta.tagged_path
        if audio is None:
            raise RuntimeError("YouTube needs the WAV or MP3 to make the video")
        with tempfile.TemporaryDirectory(prefix="beatuploader-video-") as tmp:
            if progress_cb is not None:
                progress_cb(0, "Making the video")
            video = await asyncio.to_thread(
                make_still_video, meta.artwork_path, audio, Path(tmp) / f"{audio.stem}.mp4"
            )
            return await self._upload_video(connection, video, meta, progress_cb)

    async def _upload_video(
        self,
        connection: PlatformConnection,
        upload_file: Path,
        meta: BeatMetadata,
        progress_cb: ProgressCallback | None,
    ) -> UploadHandle:
        creds = self._credentials(connection)
        original_access = creds.token
        original_refresh = creds.refresh_token

        mimetype = _mimetype_for(upload_file)
        if progress_cb is not None:
            progress_cb(0, f"Uploading video ({human_size(upload_file.stat().st_size)})")

        def _do_upload() -> dict:
            # Build the YouTube client and perform a resumable upload.
            youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
            body = {
                "snippet": {
                    "title": _title(meta.title),
                    "description": _description(meta),
                    "tags": _tags(meta.tags),
                    "categoryId": "10",  # Music
                },
                "status": {
                    "privacyStatus": "private",  # safer default — user can publish later
                    "selfDeclaredMadeForKids": False,
                },
            }
            media = MediaFileUpload(
                str(upload_file),
                chunksize=1024 * 1024 * 4,
                resumable=True,
                mimetype=mimetype,
            )
            request = youtube.videos().insert(
                part="snippet,status",
                body=body,
                media_body=media,
            )
            response = None
            try:
                # next_chunk returns (MediaUploadProgress, response). status is
                # None until the upload finishes the chunk; we surface progress
                # to the caller-supplied callback (clamped to 0–99 until YouTube
                # returns the final response, then 100 from the outer flow).
                while response is None:
                    status, response = request.next_chunk()
                    if progress_cb is not None and status is not None:
                        try:
                            pct = int(status.progress() * 100)
                        except Exception:
                            pct = 0
                        # Save room for the post-publish step in the caller's
                        # view of "done"; the outer job processor flips to 100
                        # once the whole connector returns.
                        progress_cb(min(pct, 99))
            finally:
                # MediaFileUpload keeps the file open until it's garbage
                # collected, and a failed upload's traceback keeps it alive.
                # Windows can't delete an open file, so the temp video's
                # cleanup would fail and hide the real error.
                media.stream().close()
            return response

        # google-api-python-client is sync, so offload to a thread
        try:
            response = await asyncio.to_thread(_do_upload)
        except HttpError as exc:
            log.exception("YouTube upload failed")
            raise RuntimeError(
                f"YouTube rejected the upload (HTTP {exc.status_code}): {exc.reason}"
            ) from None
        finally:
            # Persist on failure too: the refresh itself may have succeeded
            # before the upload errored, and we don't want to lose that token.
            self._persist_refreshed_credentials(
                connection, creds, original_access, original_refresh
            )

        video_id = response["id"]
        return UploadHandle(
            external_id=video_id,
            public_url=f"https://www.youtube.com/watch?v={video_id}",
        )

    async def poll(self, connection: PlatformConnection, handle: UploadHandle) -> UploadProgress:
        creds = self._credentials(connection)
        original_access = creds.token
        original_refresh = creds.refresh_token

        def _check() -> dict:
            youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
            res = (
                youtube.videos()
                .list(part="processingDetails,status", id=handle.external_id)
                .execute()
            )
            items = res.get("items", [])
            return items[0] if items else {}

        try:
            item = await asyncio.to_thread(_check)
        except HttpError as exc:
            return UploadProgress(progress=0, status="failed", error=str(exc))
        finally:
            self._persist_refreshed_credentials(
                connection, creds, original_access, original_refresh
            )

        if not item:
            return UploadProgress(progress=0, status="failed", error="Video not found")

        processing = item.get("processingDetails", {}).get("processingStatus", "")
        if processing in ("succeeded", "terminated"):
            upload_status = item.get("status", {}).get("uploadStatus", "")
            if upload_status == "processed":
                return UploadProgress(
                    progress=100, status="done", public_url=handle.public_url
                )
        if processing == "failed":
            return UploadProgress(
                progress=0,
                status="failed",
                error=item.get("processingDetails", {}).get("processingFailureReason"),
            )
        return UploadProgress(progress=50, status="uploading")


_VIDEO_MIMETYPES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
}


def _mimetype_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _VIDEO_MIMETYPES:
        return _VIDEO_MIMETYPES[ext]
    return "video/mp4"


# YouTube's snippet limits. The API rejects the whole upload (HTTP 400,
# "invalid video description") for any of these, so trim here rather than fail.
_TITLE_MAX_CHARS = 100
_DESCRIPTION_MAX_BYTES = 5000  # bytes of UTF-8, not characters
_TAGS_MAX_CHARS = 500


def _youtube_safe(text: str) -> str:
    """Swap the angle brackets YouTube refuses in titles, descriptions and tags
    for look-alikes, so ">midnight<" still reads the same on the video."""
    return text.replace("<", "‹").replace(">", "›")


def _trim_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    # Cutting mid-character leaves a partial sequence; drop it.
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _title(title: str) -> str:
    return _youtube_safe(title).strip()[:_TITLE_MAX_CHARS]


def _tags(tags: list[str]) -> list[str]:
    """Keep tags, in order, within YouTube's 500-character total.

    YouTube counts the comma between tags, and the quotes it puts around a tag
    that contains a space.
    """
    out: list[str] = []
    used = 0
    for raw in tags:
        tag = _youtube_safe(raw).strip()
        if not tag:
            continue
        cost = len(tag) + (2 if " " in tag else 0) + (1 if out else 0)
        if used + cost > _TAGS_MAX_CHARS:
            continue  # a shorter tag further on may still fit
        out.append(tag)
        used += cost
    return out


def _description(meta: BeatMetadata) -> str:
    # Per-upload override (already rendered by jobs.py — placeholders substituted)
    if meta.description:
        text = meta.description
    else:
        # Fallback: legacy BPM/Key/Tags blurb so empty descriptions don't look bare.
        parts: list[str] = []
        if meta.bpm:
            parts.append(f"BPM: {meta.bpm}")
        if meta.music_key:
            parts.append(f"Key: {meta.music_key}")
        if meta.tags:
            parts.append("Tags: " + ", ".join(meta.tags))
        text = "\n".join(parts)
    return _trim_utf8(_youtube_safe(text), _DESCRIPTION_MAX_BYTES)
