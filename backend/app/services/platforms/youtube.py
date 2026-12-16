from __future__ import annotations

import asyncio
import http.client
import json
import logging
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import google_auth_httplib2
import httplib2
from cryptography.fernet import InvalidToken
from google.auth.exceptions import RefreshError, TransportError
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from app.config import get_settings
from app.models.platform import PlatformConnection, PlatformProvider
from app.schemas.limits import (
    YOUTUBE_DESCRIPTION_MAX_BYTES,
    YOUTUBE_TAGS_MAX_CHARS,
    YOUTUBE_TITLE_MAX_CHARS,
    youtube_safe,
    youtube_tag_cost,
)
from app.security import decrypt_token, encrypt_token
from app.services.platforms import _oauth_state
from app.services.platforms.base import (
    AuthMethod,
    BeatMetadata,
    OAuthRedirect,
    PlatformConnector,
    PlatformSessionExpired,
    ProgressCallback,
    SessionCallback,
    UploadHandle,
    human_size,
)
from app.services.video import make_still_video

log = logging.getLogger(__name__)

# Retries per upload chunk on a 5xx/429, and resumes in a row after a dropped
# connection (both with backoff).
_CHUNK_RETRIES = 5
# A connection that drops or times out mid-request (httplib2 raises these).
_TRANSPORT_ERRORS = (OSError, httplib2.HttpLib2Error, http.client.HTTPException)

_SIGN_IN_EXPIRED = "Your YouTube sign-in expired. Reconnect YouTube on the Platforms page."
_REFRESH_UNREACHABLE = (
    "Couldn't reach Google to renew your YouTube sign-in. Check your connection, then retry."
)
_SESSION_UNCHECKED = (
    "Couldn't ask YouTube whether the last attempt finished. "
    "Check your connection, then retry."
)


def _grant_refused(exc: RefreshError) -> bool:
    """Google refused the refresh token itself (expired or revoked).

    While the Google app is in Testing, every refresh token expires after 7
    days, so this is routine. Anything else (5xx, a bad response) isn't a
    reason to make the producer reconnect."""
    for arg in exc.args:
        if isinstance(arg, dict) and arg.get("error") == "invalid_grant":
            return True
        if isinstance(arg, str) and arg.startswith("invalid_grant"):
            return True
    return False


def _refresh_failure(exc: Exception) -> Exception:
    """What a failed token refresh becomes for the job runner."""
    if isinstance(exc, RefreshError) and _grant_refused(exc):
        # Flags the connection, so the Platforms page asks for a reconnect.
        return PlatformSessionExpired(_SIGN_IN_EXPIRED)
    return RuntimeError(_REFRESH_UNREACHABLE)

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
    return _oauth_state.make_state(user_id, PlatformProvider.youtube)


class YouTubeConnector(PlatformConnector):
    provider = PlatformProvider.youtube
    method = AuthMethod.oauth
    display_name = "YouTube"

    def is_configured(self) -> bool:
        return bool(get_settings().youtube_client_id)

    async def start_authorize(self, *, user_id: int) -> OAuthRedirect:
        settings = get_settings()
        if not settings.youtube_client_id:
            raise RuntimeError(
                "YOUTUBE_CLIENT_ID not set. See README for Google Cloud setup steps."
            )
        state = make_state(user_id)
        # Google only accepts the redirect URI registered in the Cloud console.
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
        self, *, code: str, state: str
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

        # The channel name makes a friendlier account label.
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
        # Revoking at https://oauth2.googleapis.com/revoke isn't implemented.
        return None

    def _credentials(self, connection: PlatformConnection) -> Credentials:
        settings = get_settings()
        if not connection.access_token_encrypted or not connection.refresh_token_encrypted:
            # Nothing to renew the sign-in with: only a reconnect helps.
            raise PlatformSessionExpired(_SIGN_IN_EXPIRED)
        expiry = connection.expires_at
        return Credentials(
            token=decrypt_token(connection.access_token_encrypted),
            refresh_token=decrypt_token(connection.refresh_token_encrypted),
            token_uri=YOUTUBE_TOKEN_URL,
            client_id=settings.youtube_client_id,
            client_secret=settings.youtube_client_secret,
            scopes=YOUTUBE_SCOPES,
            # google-auth compares naive UTC. Without it, a stale access token
            # is always tried first.
            expiry=(
                expiry.astimezone(UTC).replace(tzinfo=None)
                if expiry is not None and expiry.tzinfo is not None
                else expiry
            ),
        )

    async def _fresh_credentials(self, connection: PlatformConnection) -> Credentials:
        """Credentials good to upload with, renewed now if they're expired.

        Done before the video is made, so a dead sign-in fails in a second
        instead of after the render.
        """
        creds = self._credentials(connection)
        if creds.valid:
            return creds
        original_access, original_refresh = creds.token, creds.refresh_token
        try:
            await asyncio.to_thread(
                creds.refresh, google_auth_httplib2.Request(httplib2.Http())
            )
        except (RefreshError, TransportError) as exc:
            log.warning("YouTube token refresh failed: %s", exc)
            raise _refresh_failure(exc) from None
        self._persist_refreshed_credentials(
            connection, creds, original_access, original_refresh
        )
        return creds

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
        session_cb: SessionCallback | None = None,
    ) -> UploadHandle:
        creds = await self._fresh_credentials(connection)
        finished = await self._finished_earlier(creds, meta.draft_id)
        if finished is not None:
            return finished
        if meta.video_path is not None:
            return await self._upload_video(
                connection, creds, meta.video_path, meta, progress_cb
            )

        # YouTube only takes video files, so make one: the cover art (or black)
        # over the WAV, falling back to the tagged MP3.
        audio = meta.master_path or meta.tagged_path
        if audio is None:
            raise RuntimeError("YouTube needs the WAV or MP3 to make the video")
        with tempfile.TemporaryDirectory(
            # Windows may still hold the new MP4 (antivirus scanning it) when
            # this closes. A leftover temp folder is harmless; failing the
            # finished upload would make Retry post the video twice.
            prefix="beatuploader-video-", ignore_cleanup_errors=True
        ) as tmp:
            if progress_cb is not None:
                progress_cb(0, "Making the video")
            video = await asyncio.to_thread(
                make_still_video, meta.artwork_path, audio, Path(tmp) / f"{audio.stem}.mp4"
            )
            return await self._upload_video(connection, creds, video, meta, progress_cb)

    async def _finished_earlier(
        self, creds: Credentials, stored: str | None
    ) -> UploadHandle | None:
        """The video an earlier attempt's upload session finished, if any.

        The app can quit after YouTube has the whole file but before the job
        hears back; uploading again would post the video twice. Any session
        YouTube didn't finish (incomplete, expired) means a fresh upload, not a
        resume: the video is made again and may not match the bytes the
        session already holds."""
        session = _open_session(stored)
        if session is None:
            return None

        def _query() -> tuple[Any, bytes]:
            # The resumable protocol's status query.
            return _authorized_http(creds).request(
                session["uri"],
                "PUT",
                headers={"Content-Range": f"bytes */{session['size']}", "content-length": "0"},
            )

        try:
            resp, content = await asyncio.to_thread(_query)
        except (RefreshError, TransportError) as exc:
            log.warning("YouTube token refresh failed checking the last attempt: %s", exc)
            raise _refresh_failure(exc) from None
        except _TRANSPORT_ERRORS as exc:
            log.warning("Couldn't check the earlier YouTube upload: %s", type(exc).__name__)
            raise RuntimeError(_SESSION_UNCHECKED) from None
        if resp.status in (200, 201):
            try:
                video_id = json.loads(content)["id"]
            except (ValueError, KeyError, TypeError):
                raise RuntimeError(_SESSION_UNCHECKED) from None
            log.info("YouTube already had this upload; not uploading it again")
            return _handle(video_id)
        if resp.status == 429 or resp.status >= 500:
            # YouTube may have the video: don't risk posting a second one.
            log.warning("YouTube upload session check answered HTTP %s", resp.status)
            raise RuntimeError(_SESSION_UNCHECKED)
        # 308 (unfinished), 404/410 (expired) or another refusal: start over.
        log.info("The earlier YouTube upload didn't finish (HTTP %s); uploading again", resp.status)
        return None

    async def _upload_video(
        self,
        connection: PlatformConnection,
        creds: Credentials,
        upload_file: Path,
        meta: BeatMetadata,
        progress_cb: ProgressCallback | None,
    ) -> UploadHandle:
        original_access = creds.token
        original_refresh = creds.refresh_token

        mimetype = _mimetype_for(upload_file)
        if progress_cb is not None:
            progress_cb(0, f"Uploading video ({human_size(upload_file.stat().st_size)})")
        loop = asyncio.get_running_loop()

        def _save_session(uri: str, size: int) -> None:
            # Before the file goes up: a quit mid-upload runs no cleanup, and
            # Retry needs this link to ask YouTube whether the video landed.
            # The link alone can finish the upload, so it's stored encrypted.
            stored = encrypt_token(json.dumps({"uri": uri, "size": size}))
            try:
                asyncio.run_coroutine_threadsafe(meta.draft_cb(stored), loop).result()
            except Exception:
                log.warning("Couldn't save the YouTube upload session")

        def _do_upload() -> dict:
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
            if meta.draft_cb is not None:
                request.http = _SessionWatch(
                    request.http, lambda uri: _save_session(uri, media.size())
                )
            response = None
            try:
                # status is None until a chunk finishes. Progress caps at 99:
                # the job processor sets 100 once the connector returns.
                drops = 0
                while response is None:
                    # The client re-raises a dropped connection at once
                    # (num_retries only covers 5xx/429). Calling next_chunk
                    # again first asks the upload session how much YouTube
                    # already has: if the last chunk landed but its answer was
                    # lost, that returns the finished video instead of
                    # failing, so Retry can't post it twice.
                    try:
                        status, response = request.next_chunk(num_retries=_CHUNK_RETRIES)
                    except _TRANSPORT_ERRORS:
                        drops += 1
                        if drops > _CHUNK_RETRIES:
                            raise
                        log.warning("YouTube upload connection dropped; resuming")
                        time.sleep(2**drops)
                        continue
                    drops = 0
                    if progress_cb is not None and status is not None:
                        try:
                            pct = int(status.progress() * 100)
                        except Exception:
                            pct = 0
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
        except (RefreshError, TransportError) as exc:
            # A long upload can outlive the access token; google-auth renews
            # it mid-upload, and that renewal can be refused too.
            log.warning("YouTube token refresh failed mid-upload: %s", exc)
            raise _refresh_failure(exc) from None
        finally:
            # Also on failure: the token refresh may have succeeded before the
            # upload errored.
            self._persist_refreshed_credentials(
                connection, creds, original_access, original_refresh
            )

        return _handle(response["id"])


def _handle(video_id: str) -> UploadHandle:
    return UploadHandle(
        external_id=video_id,
        public_url=f"https://www.youtube.com/watch?v={video_id}",
    )


def _authorized_http(creds: Credentials) -> Any:
    return google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http())


def _open_session(stored: str | None) -> dict | None:
    """The upload session an earlier attempt saved (meta.draft_id)."""
    if not stored:
        return None
    try:
        session = json.loads(decrypt_token(stored))
        return {"uri": str(session["uri"]), "size": int(session["size"])}
    except (InvalidToken, ValueError, KeyError, TypeError):
        log.warning("Ignoring an unreadable YouTube upload session")
        return None


class _SessionWatch:
    """The client's http, reporting the upload session's link as soon as
    YouTube creates it, before any of the file goes up."""

    def __init__(self, http: Any, on_session: Any):
        self._http = http
        self._on_session = on_session

    def request(self, *args: Any, **kwargs: Any) -> tuple[Any, bytes]:
        resp, content = self._http.request(*args, **kwargs)
        if self._on_session is not None and resp.status == 200 and "location" in resp:
            on_session, self._on_session = self._on_session, None
            on_session(resp["location"])
        return resp, content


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


def _trim_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    # Cutting mid-character leaves a partial sequence; drop it.
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _title(title: str) -> str:
    # The upload schema already keeps titles within this; trimming is the
    # fallback for payloads stored under older rules (Retry).
    return youtube_safe(title).strip()[:YOUTUBE_TITLE_MAX_CHARS]


def _tags(tags: list[str]) -> list[str]:
    """Keep tags, in order, within YouTube's 500-character total (see
    youtube_tag_cost)."""
    out: list[str] = []
    used = 0
    for raw in tags:
        tag = youtube_safe(raw).strip()
        if not tag:
            continue
        cost = youtube_tag_cost(tag, first=not out)
        if used + cost > YOUTUBE_TAGS_MAX_CHARS:
            continue  # a shorter tag further on may still fit
        out.append(tag)
        used += cost
    return out


def _description(meta: BeatMetadata) -> str:
    # Already rendered by jobs.py (placeholders substituted). Empty stays empty:
    # some producers want no description at all.
    return _trim_utf8(youtube_safe(meta.description or ""), YOUTUBE_DESCRIPTION_MAX_BYTES)
