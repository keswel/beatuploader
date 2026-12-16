"""BeatStars connector over HTTP, the default transport (no browser).

  Auth   : a password grant returns access + refresh tokens. Refresh tokens
           last about a year and rotate on every refresh. The password is
           never stored: when the session dies, the user reconnects.
  Upload : create a draft track, upload each file to a presigned URL, wait
           until BeatStars has processed it, attach it, then save and
           publish the track.

This works on JSON, not CSS selectors, so it's far more stable than the
Playwright fallback in beatstars.py. If BeatStars changes a field, the error
is a `BeatStarsApiError` naming the operation.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx

from app.schemas.limits import BEATSTARS_TITLE_MAX_CHARS, beatstars_tags
from app.services.platforms.base import (
    BeatMetadata,
    PlatformSessionExpired,
    ProgressCallback,
    SessionCallback,
    UploadHandle,
    human_size,
)

# Helpers and SMS types shared with the Playwright path. No import cycle:
# beatstars.py only imports this module lazily.
from app.services.platforms.beatstars import (
    LICENSE_LABEL,
    SmsCancelled,
    SmsHandler,
    normalize_key,
    pick_licenses,
)

log = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Endpoints + static client credentials
# ─────────────────────────────────────────────────────────────────────────────

API = "https://core.prod.beatstars.net"
TOKEN_URL = f"{API}/auth/oauth/token"
AUTH_GRAPHQL = f"{API}/auth/graphql"
STUDIO_GRAPHQL = f"{API}/studio/graphql"

STUDIO_ORIGIN = "https://studio.beatstars.com"
OAUTH_ORIGIN = "https://oauth.beatstars.com"

# BeatStars' OAuth client (identifies the app, not the user).
CLIENT_ID = "5615656127.beatstars.com"
CLIENT_SECRET = "2a$16$b376aMFTHFXoI1XXa$5xXWHjnyZUP61sGr$GKwZjT$ApolQQW"

# Refresh the access token if it's within this many seconds of expiring.
_TOKEN_SKEW_S = 60

# Free downloads stay off: our UI has no way to turn them on. Sent explicitly
# rather than omitted, in case the field isn't nullable.
_FREE_DOWNLOAD_OFF = {"enabled": False}

_HTTP_TIMEOUT = httpx.Timeout(600.0, connect=30.0)

# Standard browser-style headers. Requests with httpx's default User-Agent got
# GATEWAY_TIMEOUTs from the GraphQL gateway.
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:151.0) "
        "Gecko/20100101 Firefox/151.0"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}

# BeatStars' gateway is flaky, and a server error or rate limit passes. These
# are worth a retry on reads only (a retried mutation could apply twice), and
# the producer is told to try again rather than that BeatStars refused.
_TRANSIENT_GQL_ERRORS = {"GATEWAY_TIMEOUT", "SERVICE_UNAVAILABLE", "INTERNAL_SERVER_ERROR"}
_TRANSIENT_STATUSES = {429, 500, 502, 503, 504}


def _new_client() -> httpx.AsyncClient:
    """Factory for the HTTP client. A seam so tests can inject a MockTransport."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, headers=_BROWSER_HEADERS)


class BeatStarsApiError(RuntimeError):
    """Any BeatStars HTTP/GraphQL failure. Message is safe to surface to users."""


class BeatStarsUnreachable(BeatStarsApiError):
    """BeatStars couldn't be reached or answered 5xx: nothing was refused, so
    trying again later may work."""


# A retry finishes the draft its earlier attempt made (BeatMetadata.draft_id).
# When BeatStars refuses that draft, it may already be published, so making a
# fresh one here could publish the beat twice.
_DRAFT_HINT = (
    "This retry finished the draft from the beat's last attempt, so check your "
    "BeatStars studio: it may already be published."
)


class _MfaRequired(Exception):
    """Internal signal: the password grant needs an SMS code to complete.

    BeatStars asks for one on logins from unfamiliar devices or networks, and
    sends the SMS itself. ``_complete_mfa`` finishes the login.
    """

    def __init__(self, hint: str | None = None):
        super().__init__("MFA required")
        self.hint = hint


# Substring that marks an MFA-required response.
_MFA_SIGNAL = "MFA_VERIFICATION_ACTION"
# Codes a producer can try against one SMS before the login ends.
_SMS_TRIES = 3


# ─────────────────────────────────────────────────────────────────────────────
# GraphQL operations (literal queries, trimmed to the fields we consume)
# ─────────────────────────────────────────────────────────────────────────────

Q_IDENTIFIER = (
    "query identifierAvailable($identifier: String!) {"
    " identifierAvailable(identifier: $identifier) {"
    " available profileDetails { username } } }"
)
M_VERIFY_MFA = (
    "mutation verifyMfa($verifyMfaRequest: VerifyMfaRequestInput!) {"
    " verifyMfa(verifyMfaRequest: $verifyMfaRequest) }"
)
Q_CAN_CREATE = "query canCreateTrack { canCreateTrack }"
M_ADD_TRACK = "mutation AddTrack { addTrack { id } }"
# `file.url` is a presigned PUT URL for the file's bytes (see _upload_asset).
M_CREATE_ASSET = (
    "mutation createAssetFile($file: FileUploadInput!) {"
    " create(file: $file) { id file { assetId type url } } }"
)
M_ATTACH_MAIN = (
    "mutation attachMainAudio($id: String!, $assetId: String!) {"
    " attachMainAudioFile(id: $id, assetId: $assetId, encodeRelatedFiles: false) }"
)
M_ATTACH_STREAM = (
    "mutation attachStream($id: String!, $assetId: String!) {"
    " attachStreamFile(id: $id, assetId: $assetId, createHlsFile: false) }"
)
M_ATTACH_STEMS = (
    "mutation attachStems($id: String!, $assetId: String!) {"
    " attachStemsFile(id: $id, assetId: $assetId) }"
)
M_ATTACH_ARTWORK = (
    "mutation trackFormAttachArtwork($itemId: String!, $assetId: String!) {"
    " attachArtwork(itemId: $itemId, assetId: $assetId) }"
)
# Single-asset lookups, used to wait for upload processing; the asset is null
# (or size 0) until processed.
Q_AUDIO_ASSET = (
    "query uploaderGetAudio($assetId: String!) { member { assets {"
    " audio(assetId: $assetId) { file { assetId size } } } } }"
)
Q_IMAGE_ASSET = (
    "query uploaderGetImage($assetId: String!) { member { assets {"
    " image(assetId: $assetId) { file { assetId size } } } } }"
)
Q_BINARY_ASSET = (
    "query uploaderGetBinary($assetId: String!) { member { assets {"
    " binary(assetId: $assetId) { file { assetId size } } } } }"
)
_ASSET_LOOKUPS = {
    "AUDIO": ("uploaderGetAudio", Q_AUDIO_ASSET, "audio"),
    "IMAGE": ("uploaderGetImage", Q_IMAGE_ASSET, "image"),
    "BINARY": ("uploaderGetBinary", Q_BINARY_ASSET, "binary"),
}
Q_CONTRACTS = (
    "query GetTrackFormContracts($itemId: String!, $page: Int, $size: Int) {"
    " publishedContracts(itemId: $itemId, page: $page, size: $size) {"
    " content { id title deliverables defaultPrice price enabled category } totalElements } }"
)
# The account's saved upload defaults. `metadata.genres` is what the web form
# pre-fills — BeatStars refuses to publish a track with no genre.
Q_TRACK_PREFERENCE = (
    "query fetchTrackPreference { trackPreference { metadata { genres { key value } } } }"
)
Q_METADATA = (
    "query GetMetadataProperties {"
    " metadataProperties { genres { key value } } }"
)
M_SAVE_TRACK = (
    "mutation SaveTrackForm($id: String!, $track: TrackInput!,"
    " $contracts: [ContractAttachmentInput]) {"
    " saveTrack(id: $id, track: $track, contracts: $contracts) { id } }"
)
M_PUBLISH_TRACK = (
    "mutation PublishTrackForm($id: String!, $track: TrackInput!,"
    " $contracts: [ContractAttachmentInput]) {"
    " publishTrack(id: $id, track: $track, contracts: $contracts) {"
    " id status url shareUrl } }"
)

# ─────────────────────────────────────────────────────────────────────────────
# File type mapping
# ─────────────────────────────────────────────────────────────────────────────

_CONTENT_TYPES = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".wave": "audio/wav",
    ".flac": "audio/flac",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".zip": "application/x-zip-compressed",
    ".rar": "application/x-rar-compressed",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_AUDIO_EXT = {".mp3", ".wav", ".wave", ".flac", ".aiff", ".aif"}
_BINARY_EXT = {".zip", ".rar"}
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def _content_type(path: Path) -> str:
    return _CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")


def _bts_type(path: Path) -> str:
    """BeatStars' asset 'type' tag (not a MIME type)."""
    ext = path.suffix.lower()
    if ext in _AUDIO_EXT:
        return "AUDIO"
    if ext in _IMAGE_EXT:
        return "IMAGE"
    return "BINARY"


# ─────────────────────────────────────────────────────────────────────────────
# Token / session handling
# ─────────────────────────────────────────────────────────────────────────────


def _jwt_claims(token: str) -> dict:
    """Decode a JWT payload WITHOUT verifying — we only read claims we already trust."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)  # restore base64 padding
        return json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, binascii.Error, ValueError, json.JSONDecodeError):
        return {}


def _session_from_tokens(tokens: dict, *, account_label: str | None = None) -> dict:
    """Build our persisted session dict from an oauth/token response."""
    access = tokens["access_token"]
    claims = _jwt_claims(access)
    return {
        "access_token": access,
        "refresh_token": tokens.get("refresh_token", ""),
        "expires_at": int(claims.get("exp", 0)),
        "member_id": claims.get("user_name", ""),
        "account_label": account_label or "",
    }


async def _password_grant(
    client: httpx.AsyncClient,
    username: str,
    password: str,
    *,
    code: str | None = None,
) -> dict:
    """Run the OAuth password grant. Pass ``code`` (from verifyMfa) to finish an SMS challenge.

    The same ``client`` (and its cookie jar) must be reused across the initial
    grant and the code-bearing retry — BeatStars ties the MFA session to cookies
    set on the first attempt.

    Raises ``_MfaRequired`` when BeatStars wants an SMS code.
    """
    data = {
        "grant_type": "password",
        "username": username,
        "password": password,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "origin": "https://www.beatstars.com/",
    }
    if code:
        data["code"] = code
    try:
        resp = await client.post(TOKEN_URL, data=data, headers={"Origin": OAUTH_ORIGIN})
    except httpx.HTTPError as exc:
        raise BeatStarsApiError(
            "Couldn't reach BeatStars to sign in — try again in a moment."
        ) from exc
    if resp.status_code == 200:
        return resp.json()

    body = resp.text or ""
    if _MFA_SIGNAL in body:
        raise _MfaRequired(_extract_message(resp))
    if "messages sent today" in body.lower() or "maximum number of messages" in body.lower():
        # BeatStars caps verification SMS per account per day.
        raise BeatStarsApiError(
            "BeatStars has hit its daily SMS verification limit for this account. "
            "Try connecting again tomorrow."
        )
    if resp.status_code in (400, 401):
        # The raw body goes to the local log only, to tell real bad credentials
        # apart from throttling if this message ever looks wrong.
        log.warning("BeatStars grant HTTP %s: %s", resp.status_code, body[:500])
        raise BeatStarsApiError("Wrong BeatStars email or password.")
    # 5xx / gateway timeout: not a credentials problem, so don't say it is.
    raise BeatStarsApiError(
        f"BeatStars sign-in is temporarily unavailable (HTTP {resp.status_code}) — "
        "try again shortly."
    )


def _extract_message(resp: httpx.Response) -> str | None:
    """Best-effort human hint from an error body (e.g. 'code sent to ***1234')."""
    try:
        j = resp.json()
    except ValueError:
        return None
    for path in (("message",), ("error", "message"), ("response", "data", "message")):
        cur = j
        for key in path:
            cur = cur.get(key) if isinstance(cur, dict) else None
        if isinstance(cur, str) and cur.strip():
            return cur.strip()[:160]
    return None


async def _refresh_grant(client: httpx.AsyncClient, refresh_token: str) -> dict:
    try:
        resp = await client.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
            },
            headers={"Origin": STUDIO_ORIGIN},
        )
    except httpx.HTTPError as exc:
        raise BeatStarsUnreachable(_REFRESH_UNREACHABLE) from exc
    if resp.status_code in (400, 401):
        # The refresh token itself was refused (spent or revoked).
        raise BeatStarsSessionExpired(_SESSION_EXPIRED)
    if resp.status_code != 200:
        # 5xx, 429, a gateway timeout: BeatStars didn't refuse the token, so
        # the sign-in still works once it's back. Never ask for a reconnect
        # (that costs an SMS code) over this.
        raise BeatStarsUnreachable(_REFRESH_UNREACHABLE)
    return resp.json()


async def login(
    username: str, password: str, *, sms_handler: SmsHandler | None = None
) -> dict:
    """Authenticate and return a fresh session dict. Raises BeatStarsApiError.

    If BeatStars asks for an SMS code, ``sms_handler`` relays it: notify, wait
    for the code, then finish the grant. With no handler it's a clean error.
    """
    async with _new_client() as client:
        label: str | None = None
        # Optional account check, for a clear "no account" error instead of
        # "wrong password". A transport or gateway error here (GATEWAY_TIMEOUTs
        # happen) must NOT block login; only a definite "not registered" fails.
        info: dict | None = None
        try:
            data = await _graphql(
                client, None, AUTH_GRAPHQL, "identifierAvailable", Q_IDENTIFIER,
                {"identifier": username}, origin=OAUTH_ORIGIN, idempotent=True,
            )
            info = data.get("identifierAvailable") or {}
        except Exception as exc:  # the check is optional
            log.info("identifierAvailable check skipped: %s", exc)
        if info is not None:
            # available == True means the email is free, so no such account.
            if info.get("available") is True:
                raise BeatStarsApiError("No BeatStars account found for that email")
            label = (info.get("profileDetails") or {}).get("username")

        try:
            tokens = await _password_grant(client, username, password)
        except _MfaRequired as mfa:
            tokens = await _complete_mfa(
                client, username, password, mfa.hint, sms_handler,
                # verifyMfa wants the BeatStars username (email only as a
                # fallback), not the email used for the password grant.
                verify_identifier=label or username,
            )
        session = _session_from_tokens(tokens, account_label=label or username)
        return session


async def _complete_mfa(
    client: httpx.AsyncClient,
    username: str,
    password: str,
    hint: str | None,
    sms_handler: SmsHandler | None,
    *,
    verify_identifier: str | None = None,
) -> dict:
    """Relay the SMS challenge through the handler and finish the grant."""
    if sms_handler is None:
        raise BeatStarsApiError(
            "BeatStars wants an SMS verification code, but no handler was available "
            "to relay it."
        )
    # The API layer returns sms_required to the client; then wait, off the event
    # loop, for the code to arrive via /beatstars/sms.
    sms_handler.on_detected(hint)
    identifier = verify_identifier or username
    tries_left = _SMS_TRIES
    while True:
        pin = await asyncio.to_thread(sms_handler.get_code)
        if not pin or not str(pin).strip():
            raise SmsCancelled("SMS challenge was cancelled or timed out")
        pin = str(pin).strip()

        # The pin goes to verifyMfa. Re-posting the grant with the pin just
        # sends a new SMS. verifyMfa returns either a one-time code for the
        # grant or a boolean (MFA satisfied via the shared cookie jar), so keep
        # the same client.
        try:
            data = await _graphql(
                client, None, AUTH_GRAPHQL, "verifyMfa", M_VERIFY_MFA,
                {"verifyMfaRequest": {"identifier": identifier, "pin": pin}},
                origin=OAUTH_ORIGIN,
            )
            break
        except BeatStarsUnreachable as exc:
            raise BeatStarsApiError(
                "Couldn't reach BeatStars to check the code. Try connecting again."
            ) from exc
        except (BeatStarsApiError, _MfaRequired) as exc:
            # Not yet exercised live (home IPs rarely trigger it), so keep the
            # real rejection in the local log.
            log.warning("BeatStars verifyMfa rejected (identifier=%r): %s", identifier, exc)
            tries_left -= 1
            if tries_left <= 0 or sms_handler.on_rejected is None:
                raise BeatStarsApiError(
                    "BeatStars didn't accept that code. Check it and try connecting again."
                ) from exc
            # A typo shouldn't cost another SMS (BeatStars caps them per day):
            # keep this login waiting and ask for the code again.
            sms_handler.on_rejected(tries_left)

    verified = data.get("verifyMfa")
    grant_code = verified if isinstance(verified, str) and verified.strip() else None
    try:
        return await _password_grant(client, username, password, code=grant_code)
    except (BeatStarsApiError, _MfaRequired) as exc:
        log.warning("BeatStars grant after verifyMfa failed (returned %r): %s", verified, exc)
        raise BeatStarsApiError(
            "BeatStars accepted the code but sign-in didn't finish. Try connecting again."
        ) from exc


class BeatStarsSessionExpired(BeatStarsApiError, PlatformSessionExpired):
    """The stored BeatStars session can't be renewed — reconnect needed."""


_SESSION_EXPIRED = "Your BeatStars sign-in expired. Reconnect BeatStars on the Platforms page."
# A refusal repeats on every retry until something changes, so it doesn't
# promise that waiting helps; BeatStars' reason is in the log.
_REFUSED = (
    "BeatStars refused the request, so this step didn't go through. Check the "
    "beat's details and your BeatStars account; the reason BeatStars gave is in "
    "Beatuploader's log."
)
_UNAVAILABLE = "BeatStars isn't responding properly right now. Try again in a few minutes."
# Any httpx error, including a timeout after the request went out, so it
# doesn't blame the producer's connection or claim nothing reached BeatStars.
_UNREACHABLE = "Lost contact with BeatStars before it answered. Check your connection, then retry."
_REFRESH_UNREACHABLE = (
    "Couldn't reach BeatStars to renew your sign-in. Check your connection, then retry."
)


async def _ensure_token(
    client: httpx.AsyncClient, session: dict, *, valid_for_s: float = _TOKEN_SKEW_S
) -> str:
    """Return an access token good for at least ``valid_for_s`` more seconds,
    refreshing it if needed.

    Writes new tokens into ``session`` in place so the caller can persist the
    rotated refresh token. Raises BeatStarsSessionExpired only when BeatStars
    refuses the refresh token (the user must reconnect), and
    BeatStarsUnreachable when it can't be asked (the sign-in is fine).
    """
    if session.get("access_token") and session.get("expires_at", 0) - valid_for_s > time.time():
        return session["access_token"]
    if not session.get("refresh_token"):
        raise BeatStarsSessionExpired(_SESSION_EXPIRED)
    try:
        tokens = await _refresh_grant(client, session["refresh_token"])
    except BeatStarsApiError as exc:
        log.warning("BeatStars token refresh failed: %s", exc)
        raise
    session.update(_session_from_tokens(tokens, account_label=session.get("account_label")))
    return session["access_token"]


# ─────────────────────────────────────────────────────────────────────────────
# GraphQL transport
# ─────────────────────────────────────────────────────────────────────────────


async def _graphql(
    client: httpx.AsyncClient,
    token: str | None,
    endpoint: str,
    op: str,
    query: str,
    variables: dict,
    *,
    origin: str = STUDIO_ORIGIN,
    idempotent: bool = False,
) -> dict:
    """POST a GraphQL operation. ``idempotent=True`` (reads only) retries briefly
    on gateway errors (5xx / GATEWAY_TIMEOUT). Mutations stay single-shot so a
    write that timed out but applied can't run twice.
    """
    headers = {"Origin": origin}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {"operationName": op, "variables": variables, "query": query}

    attempts = 3 if idempotent else 1
    transient: BeatStarsApiError | None = None
    for attempt in range(attempts):
        try:
            resp = await client.post(f"{endpoint}?op={op}", json=payload, headers=headers)
        # BeatStars' own wording and the operation stay in the local log; the
        # producer gets our message, which says what to do.
        except httpx.HTTPError as exc:
            log.warning("BeatStars %s unreachable: %s", op, exc)
            transient = BeatStarsUnreachable(_UNREACHABLE)
            if not idempotent:
                raise transient from exc
        else:
            if resp.status_code in _TRANSIENT_STATUSES:
                log.warning("BeatStars %s HTTP %s", op, resp.status_code)
                transient = BeatStarsUnreachable(_UNAVAILABLE)
            elif resp.status_code != 200:
                log.warning("BeatStars %s HTTP %s: %s", op, resp.status_code, resp.text[:500])
                raise BeatStarsApiError(_REFUSED)
            else:
                _note_server_time(resp)
                body = resp.json()
                errors = body.get("errors")
                if not errors:
                    return body.get("data") or {}
                msg = (errors[0] or {}).get("message", "unknown error")
                # The top-level message is often generic; the field-level
                # reasons are elsewhere in the payload. Log all of it locally.
                log.warning("BeatStars %s errors: %s", op, json.dumps(errors)[:4000])
                if msg in _TRANSIENT_GQL_ERRORS:
                    transient = BeatStarsUnreachable(_UNAVAILABLE)
                    if not idempotent:
                        raise transient
                else:
                    raise BeatStarsApiError(_REFUSED)
        # Reached only on a transient failure.
        if attempt < attempts - 1:
            await asyncio.sleep(0.6 * (attempt + 1))
    raise transient or BeatStarsUnreachable(_UNAVAILABLE)


# ─────────────────────────────────────────────────────────────────────────────
# Asset upload (createAssetFile → presigned PUT)
# ─────────────────────────────────────────────────────────────────────────────


async def _upload_asset(
    client: httpx.AsyncClient,
    token: str,
    path: Path,
    on_bytes: Callable[[int], None] | None = None,
) -> str:
    """Register and upload one file. Returns the BeatStars asset id.

    ``on_bytes`` is called with each chunk's size as it's read for sending.
    """
    content_type = _content_type(path)

    data = await _graphql(
        client,
        token,
        STUDIO_GRAPHQL,
        "createAssetFile",
        M_CREATE_ASSET,
        {"file": {"fileName": path.name, "contentType": content_type}},
    )
    asset_id = data["create"]["id"]
    put_url = (data["create"].get("file") or {}).get("url")
    if not put_url:
        raise BeatStarsApiError(f"BeatStars didn't return an upload URL for {path.name}")

    # Content-Type is part of the signature, so it must equal what we
    # registered. Don't switch to the older presigned-POST upload: it still
    # accepts files, but BeatStars no longer processes them.
    size = path.stat().st_size

    async def _chunks():
        with path.open("rb") as fh:
            while chunk := fh.read(1024 * 1024):
                yield chunk
                if on_bytes:
                    on_bytes(len(chunk))

    sr = await client.put(
        put_url,
        content=_chunks(),
        headers={"Content-Type": content_type, "Content-Length": str(size)},
    )
    if sr.status_code not in (200, 201, 204):
        raise BeatStarsApiError(
            f"Upload of {path.name} to storage failed (HTTP {sr.status_code})"
        )
    return asset_id


# BeatStars processes an uploaded file asynchronously (~6s for a 6MB MP3).
# Attaching it before then records a 0-byte file and publishing fails.
_ASSET_POLL_INTERVAL_S = 1.5
_ASSET_PROCESS_TIMEOUT_S = 300.0  # big WAV masters / stem zips take a while


async def _wait_until_processed(
    client: httpx.AsyncClient, token: str, asset_id: str, path: Path
) -> None:
    """Block until BeatStars reports ``asset_id`` with a non-zero size."""
    op, query, key = _ASSET_LOOKUPS[_bts_type(path)]
    deadline = asyncio.get_running_loop().time() + _ASSET_PROCESS_TIMEOUT_S
    while True:
        data = await _graphql(
            client, token, STUDIO_GRAPHQL, op, query, {"assetId": asset_id}, idempotent=True
        )
        asset = ((data.get("member") or {}).get("assets") or {}).get(key) or {}
        if (asset.get("file") or {}).get("size"):
            return
        if asyncio.get_running_loop().time() >= deadline:
            raise BeatStarsApiError(
                f"BeatStars is still processing {path.name} — try the upload again in a minute"
            )
        await asyncio.sleep(_ASSET_POLL_INTERVAL_S)


# ─────────────────────────────────────────────────────────────────────────────
# Track form builders
# ─────────────────────────────────────────────────────────────────────────────


# BeatStars server time minus ours, from the HTTP Date header. releaseDate must
# use server time, or a fast PC clock schedules the track in the future
# (SCHEDULED, not live).
_clock_skew = timedelta(0)


def _note_server_time(resp: httpx.Response) -> None:
    global _clock_skew
    raw = resp.headers.get("date")
    if not raw:
        return
    try:
        _clock_skew = parsedate_to_datetime(raw) - datetime.now(UTC)
    except (TypeError, ValueError):
        pass


def _now_iso_millis() -> str:
    # Millisecond precision, e.g. "2026-05-25T20:57:17.979Z". Back off 2s: the
    # Date header has 1s resolution, and a release date even slightly in the
    # future makes the track SCHEDULED instead of live.
    now = datetime.now(UTC) + _clock_skew - timedelta(seconds=2)
    return now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _match_genre(genres_menu: list[dict], user_label: str) -> str | None:
    """Map a free-text genre label to BeatStars' enum key, or None if unknown.

    Never guess: an invalid enum value fails the whole publish. On None the
    caller falls back to the account's default genres.
    """
    norm = user_label.strip().lower()
    for pair in genres_menu:
        if str(pair.get("value", "")).strip().lower() == norm:
            return pair.get("key")
    # Fall back to matching the enum-key form ("Hip Hop" → "HIP_HOP").
    key_guess = norm.replace("&", "").replace("-", " ").split()
    key_guess = "_".join(key_guess).upper()
    for pair in genres_menu:
        if pair.get("key") == key_guess:
            return pair.get("key")
    return None


async def _resolve_genres(
    client: httpx.AsyncClient, token: str, meta: BeatMetadata
) -> list[str]:
    """Genre enum keys for the track. BeatStars rejects a publish with none.

    The user's pick if it matches BeatStars' enum, else the account's saved
    default genres (what the web form pre-fills, so producers get the "keeps
    last time's genre" behaviour they expect), else an error.
    """
    if meta.genre:
        md = await _graphql(
            client, token, STUDIO_GRAPHQL, "GetMetadataProperties", Q_METADATA, {},
            idempotent=True,
        )
        menu = (md.get("metadataProperties") or {}).get("genres") or []
        enum = _match_genre(menu, meta.genre)
        if enum:
            return [enum]
        log.info("Genre %r didn't match a BeatStars enum; using account defaults", meta.genre)

    prefs = await _graphql(
        client, token, STUDIO_GRAPHQL, "fetchTrackPreference", Q_TRACK_PREFERENCE, {},
        idempotent=True,
    )
    saved = ((prefs.get("trackPreference") or {}).get("metadata") or {}).get("genres") or []
    genres = [g["key"] for g in saved if g.get("key")][:3]
    if not genres:
        raise BeatStarsApiError(
            "BeatStars requires a genre — pick one on the upload form."
            if not meta.genre
            else f"BeatStars doesn't recognise the genre {meta.genre!r} — pick one from the list."
        )
    return genres


def _build_track(meta: BeatMetadata, genres: list[str]) -> dict:
    return {
        "category": "BEAT",
        "description": meta.description or "",
        "excludeFromBulkDiscounts": False,
        "metadata": {
            "tags": beatstars_tags(meta.tags or []),
            "genres": genres,
            "bpmDouble": str(meta.bpm) if meta.bpm else None,
            "instruments": [],
            "keyNote": normalize_key(meta.music_key) or "NONE",
            "moods": [],
        },
        "releaseDate": _now_iso_millis(),
        "thirdPartyLoopsAndSample": [],
        "title": (meta.title or "Untitled")[:BEATSTARS_TITLE_MAX_CHARS],
        "visibility": "PUBLIC",
        "boostCampaign": False,
        "freeDownloadSettings": dict(_FREE_DOWNLOAD_OFF),
    }


def _build_contracts(track_id: str, meta: BeatMetadata, menu: list[dict]) -> list[dict]:
    """Map our license selection onto BeatStars' per-account contract ids.

    An empty list leaves the account-default licenses (Basic etc.) untouched,
    which is what an MP3-only AUTO upload needs. Basic is never sent.
    """
    has_master_wav = (
        meta.master_path is not None
        and meta.master_path.suffix.lower() in (".wav", ".wave", ".flac")
    )
    has_tagged = meta.tagged_path is not None
    has_stems = meta.stems_path is not None
    choices = pick_licenses(
        meta.license_type,
        has_master_wav=has_master_wav,
        has_tagged=has_tagged,
        has_stems=has_stems,
    )
    if not choices:
        return []

    by_title = {c.get("title"): c for c in menu}
    is_auto = (meta.license_type or "AUTO") == "AUTO"
    priced_license = choices[-1]
    user_price = (
        meta.price_cents / 100 if meta.price_cents and meta.price_cents > 0 else None
    )

    contracts: list[dict] = []
    for lic in choices:
        contract = by_title.get(LICENSE_LABEL.get(lic))
        if contract is None:
            log.warning("No BeatStars contract found for license %s; skipping", lic)
            continue
        if user_price is not None and (not is_auto or lic == priced_license):
            price = user_price
        else:
            price = contract.get("defaultPrice")
            if price is None:
                price = contract.get("price")
        if price is None:
            # A null price would fail the publish, so skip the tier.
            log.warning("No price for BeatStars license %s; skipping it", lic)
            continue
        contracts.append(
            {
                "itemId": track_id,
                "contractId": contract["id"],
                "price": price,
                "enabled": True,
                "offerOnly": False,
            }
        )
    return contracts


# ─────────────────────────────────────────────────────────────────────────────
# Public entry points (called by BeatStarsConnector via dispatch)
# ─────────────────────────────────────────────────────────────────────────────


async def connect_with_credentials(
    *, username: str, password: str, sms_handler: SmsHandler | None = None
) -> tuple[str, str]:
    """Log in to validate the credentials. Returns (encrypted_session, label);
    the password is discarded. ``sms_handler`` relays an SMS challenge.
    """
    from app.security import encrypt_token

    session = await login(username, password, sms_handler=sms_handler)
    label = session.get("account_label") or username
    return encrypt_token(json.dumps(session)), label


async def upload(
    connection,
    *,
    file_path: Path,
    meta: BeatMetadata,
    progress_cb: ProgressCallback | None = None,
    session_cb: SessionCallback | None = None,
) -> UploadHandle:
    """Upload and publish one beat. The handle's ``session_data`` is the
    refreshed session, for the job processor to persist.

    A refresh also goes to ``session_cb`` at once, before any file is
    uploaded: the old refresh token is dead from that moment, and quitting
    mid-upload runs nothing after this point."""
    from app.security import decrypt_token

    session: dict = {}
    if connection.session_data_encrypted:
        try:
            session = json.loads(decrypt_token(connection.session_data_encrypted))
        except (RuntimeError, ValueError):  # stale/garbled → _ensure_token asks to reconnect
            session = {}

    def _progress(pct: int, detail: str | None = None) -> None:
        if progress_cb:
            try:
                progress_cb(max(0, min(100, pct)), detail)
            except Exception:  # never let progress break an upload
                pass

    try:
        async with _new_client() as client:
            token = ""

            async def _fresh_token(valid_for_s: float = _TOKEN_SKEW_S) -> None:
                # A big upload can outlive the access token, so it's renewed
                # before each phase. A refresh also goes to ``session_cb`` at
                # once: the old refresh token is dead from that moment.
                nonlocal token
                before = session.get("refresh_token")
                token = await _ensure_token(client, session, valid_for_s=valid_for_s)
                if session_cb and session.get("refresh_token") != before:
                    try:
                        await session_cb(dict(session))
                    except Exception:  # the hand-back at the end still carries it
                        log.exception("Couldn't save the refreshed BeatStars session early")

            await _fresh_token()

            # Gives a clear "you've hit your upload limit" error up front.
            try:
                gate = await _graphql(
                    client, token, STUDIO_GRAPHQL, "canCreateTrack", Q_CAN_CREATE, {},
                    idempotent=True,
                )
                if gate.get("canCreateTrack") is False:
                    raise BeatStarsApiError(
                        "BeatStars won't allow a new track — you may have hit your plan's upload limit."
                    )
            except BeatStarsApiError:
                raise
            except Exception as exc:
                log.info("canCreateTrack check skipped: %s", exc)

            # Genre first: BeatStars won't publish without one, so fail before
            # uploading anything rather than after.
            _progress(0, "Creating the BeatStars draft")
            genres = await _resolve_genres(client, token, meta)

            if meta.draft_id:
                track_id = meta.draft_id
            else:
                data = await _graphql(
                    client, token, STUDIO_GRAPHQL, "AddTrack", M_ADD_TRACK, {}
                )
                track_id = data["addTrack"]["id"]
                if meta.draft_cb:
                    try:
                        await meta.draft_cb(track_id)
                    except Exception:  # the upload can still finish
                        log.exception("Couldn't save the BeatStars draft id")
            _progress(5)

            async def _on_track(op: str, query: str, variables: dict, **kw) -> dict:
                try:
                    return await _graphql(client, token, STUDIO_GRAPHQL, op, query, variables, **kw)
                except BeatStarsUnreachable:
                    raise
                except BeatStarsApiError as exc:
                    if meta.draft_id:
                        # Retrying won't change a refused draft: say why it may
                        # be live already, instead of the generic refusal.
                        raise BeatStarsApiError(f"BeatStars refused this retry. {_DRAFT_HINT}") from exc
                    raise

            tagged = meta.tagged_path
            master = meta.master_path
            stems = meta.stems_path
            artwork = meta.artwork_path

            # The tagged MP3 is the stream (preview), the master the main
            # download:
            #   both         → stream = MP3, main = master
            #   MP3 only     → stream = main = the one MP3 (uploaded once)
            #   master only  → stream = main = the master
            if tagged is None and master is None:
                raise BeatStarsApiError("No audio file to upload to BeatStars")

            # Bytes sent drive 5–75%: uploading is most of the wall time, and
            # a big stems zip would otherwise sit on one number for minutes.
            total_bytes = sum(
                p.stat().st_size for p in (tagged, master, stems, artwork) if p is not None
            ) or 1
            sent = [0]

            def _on_bytes(n: int) -> None:
                sent[0] += n
                _progress(5 + 70 * sent[0] // total_bytes)

            async def _send(path: Path | None, label: str) -> str | None:
                if path is None:
                    return None
                await _fresh_token()
                _progress(
                    5 + 70 * sent[0] // total_bytes,
                    f"Uploading {label} ({human_size(path.stat().st_size)})",
                )
                return await _upload_asset(client, token, path, _on_bytes)

            stream_asset = await _send(tagged, "tagged MP3")
            # MP3-only: the same asset is the main download.
            main_asset = await _send(master, "master") or stream_asset
            # Master-only: stream from the master.
            stream_asset = stream_asset or main_asset
            stems_asset = await _send(stems, "stems")
            artwork_asset = await _send(artwork, "artwork")

            _progress(75, "Waiting for BeatStars to process the files")
            # The processing polls reuse one token for up to the whole wait.
            await _fresh_token(_ASSET_PROCESS_TIMEOUT_S + _TOKEN_SKEW_S)

            # Wait until every upload is processed before attaching any; see
            # _wait_until_processed. Earlier files process while later ones upload.
            uploaded = {
                stream_asset: tagged or master,
                main_asset: master or tagged,
                stems_asset: stems,
                artwork_asset: artwork,
            }
            await asyncio.gather(
                *(
                    _wait_until_processed(client, token, asset_id, path)
                    for asset_id, path in uploaded.items()
                    if asset_id and path is not None
                )
            )
            _progress(80, "Attaching files to the track")
            await _fresh_token()

            if stream_asset:
                await _on_track(
                    "attachStream", M_ATTACH_STREAM, {"id": track_id, "assetId": stream_asset}
                )
            if main_asset:
                await _on_track(
                    "attachMainAudio", M_ATTACH_MAIN, {"id": track_id, "assetId": main_asset}
                )
            if stems_asset:
                await _on_track(
                    "attachStems", M_ATTACH_STEMS, {"id": track_id, "assetId": stems_asset}
                )
            if artwork_asset:
                await _on_track(
                    "trackFormAttachArtwork", M_ATTACH_ARTWORK,
                    {"itemId": track_id, "assetId": artwork_asset},
                )
            _progress(85, "Saving track details and licenses")

            track_input = _build_track(meta, genres)

            contracts: list[dict] = []
            try:
                cdata = await _on_track(
                    "GetTrackFormContracts", Q_CONTRACTS,
                    {"itemId": track_id, "page": 0, "size": 50}, idempotent=True,
                )
                menu = (cdata.get("publishedContracts") or {}).get("content") or []
                contracts = _build_contracts(track_id, meta, menu)
            except BeatStarsApiError:
                raise
            except Exception as exc:
                log.warning("Contract lookup failed (publishing with defaults): %s", exc)

            save_vars = {"id": track_id, "track": track_input, "contracts": contracts}
            await _fresh_token()
            await _on_track("SaveTrackForm", M_SAVE_TRACK, save_vars)
            _progress(92, "Publishing")

            pub = await _on_track("PublishTrackForm", M_PUBLISH_TRACK, save_vars)
            published = pub.get("publishTrack") or {}
            public_url = published.get("url") or published.get("shareUrl")
            _progress(100, "Published")

            return UploadHandle(
                external_id=str(published.get("id") or track_id),
                public_url=public_url,
                # The job processor saves this: the refresh token may have rotated.
                session_data=session,
            )
    except Exception as exc:
        # BeatStars rotates the refresh token on every refresh. Hand the session
        # back on failure too, so the job runner saves it; losing it forces a
        # reconnect.
        exc.session_data = session  # type: ignore[attr-defined]
        raise
