import asyncio
import html
import logging
import queue
import re
import webbrowser
from datetime import UTC, datetime
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jose import JWTError
from sqlalchemy import select

from app.config import get_settings
from app.deps import LOCAL_USER_HANDLE, CurrentUser, DbSession
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.user import User
from app.schemas.platform import (
    BeatStarsCredentials,
    BeatStarsSmsSubmit,
    PlatformOut,
    YouTubeAccessOut,
    YouTubeAccessRequest,
)
from app.services import local_state
from app.services.platforms import AuthMethod, get_connector, list_connectors, sandbox
from app.services.platforms._beatstars_http import BeatStarsApiError
from app.services.platforms._challenges import (
    cancel_challenge as cancel_bs_challenge,
    create_challenge as create_bs_challenge,
    get_challenge as get_bs_challenge,
    is_cancel_sentinel,
    remove_challenge as remove_bs_challenge,
)
from app.services.platforms._oauth_state import read_state
from app.services.platforms.beatstars import (
    SmsCancelled,
    SmsHandler,
    connect_with_credentials as beatstars_connect_with_credentials,
)
from app.services.rate_limit import (
    beatstars_credentials_limiter,
    beatstars_sms_limiter,
    limit_dependency,
    oauth_callback_limiter,
    youtube_access_limiter,
)

log = logging.getLogger(__name__)

# Errors whose messages we wrote for the producer. Anything else (BeatStars'
# own wording, the Playwright fallback's diagnostics, internal errors) is
# logged, and the producer gets _CONNECT_FAILED.
_PRODUCER_MESSAGES = (BeatStarsApiError, SmsCancelled)
_CONNECT_FAILED = (
    "Couldn't connect to BeatStars. Try again in a few minutes; the details are "
    "in Beatuploader's log."
)

# How long a BeatStars login waits for the user's SMS code before giving up.
# Ends the login well before the challenge's own 10-minute expiry.
_SMS_WAIT_TIMEOUT_S = 300

router = APIRouter(prefix="/platforms", tags=["platforms"])

_LOCAL_RETURN_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Beatuploader</title>
<style>
  body {{ margin: 0; height: 100vh; display: grid; place-items: center;
         background: #09090b; color: #fafafa; font: 15px/1.5 system-ui, sans-serif; }}
  p {{ color: #a1a1aa; margin: 4px 0 0; }}
</style></head>
<body><div><strong>{title}</strong><p>{body}</p></div></body></html>"""


def _oauth_return(params: dict[str, str]) -> Response:
    """Where an OAuth callback lands the user.

    Hosted: redirect back to the dashboard's /platforms page with a status.
    Desktop: the flow ran in the user's system browser (Google blocks OAuth in
    embedded webviews), so show a "you can close this tab" page — the app's
    own window polls /platforms and picks up the new connection.
    """
    settings = get_settings()
    if not settings.local_mode:
        frontend = settings.frontend_base_url.rstrip("/")
        return RedirectResponse(f"{frontend}/platforms?{urlencode(params)}", status_code=302)

    provider = html.escape(params.get("provider", "platform")).capitalize()
    if params.get("status") == "connected":
        title = f"{provider} connected"
        body = "You can close this tab and return to Beatuploader."
    else:
        title = f"Couldn't connect {provider}"
        body = f"Close this tab and try again in Beatuploader. ({html.escape(params.get('detail', 'error'))})"
    return HTMLResponse(_LOCAL_RETURN_PAGE.format(title=title, body=body))


@router.get("", response_model=list[PlatformOut])
async def list_user_platforms(user: CurrentUser, db: DbSession) -> list[PlatformOut]:
    rows = await db.scalars(
        select(PlatformConnection).where(PlatformConnection.user_id == user.id)
    )
    by_provider = {row.provider: row for row in rows}

    out: list[PlatformOut] = []
    for connector in list_connectors():
        configured = connector.is_configured()
        existing = by_provider.get(connector.provider)
        if existing is not None:
            po = PlatformOut.model_validate(existing)
            po.configured = configured
            out.append(po)
        else:
            out.append(
                PlatformOut(
                    id=0,
                    provider=connector.provider,
                    status=PlatformStatus.disconnected,
                    account_label=None,
                    connected_at=None,
                    last_error=None,
                    configured=configured,
                )
            )
    return out


@router.post("/{provider}/connect")
async def start_connect(provider: PlatformProvider, user: CurrentUser) -> dict:
    """Start an OAuth connect. On the website the frontend redirects to
    ``authorize_url``; on desktop it opens in the system browser."""
    if get_settings().sandbox:
        # No sign-in page and no browser: the fake platform is connected at once.
        await sandbox.connect(provider)
        return {"authorize_url": "", "state": "", "external": True}
    connector = get_connector(provider)
    try:
        redirect = await connector.start_authorize(user_id=user.id)
    # NotImplementedError is a RuntimeError, so it has to be caught first.
    except NotImplementedError as exc:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="This platform doesn't connect through a browser sign-in.",
        ) from exc
    except RuntimeError as exc:
        # Missing operator credentials (e.g. no client ID in this build).
        log.exception("Couldn't start connecting %s", provider)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This platform can't be connected in this version of Beatuploader.",
        ) from exc
    if get_settings().local_mode:
        # Desktop: hand the consent screen to the system browser. The callback
        # hits this same local server, so the app just polls for the result.
        webbrowser.open(redirect.authorize_url)
        return {
            "authorize_url": redirect.authorize_url,
            "state": redirect.state,
            "external": True,
        }
    return {"authorize_url": redirect.authorize_url, "state": redirect.state}


# While the Google app is unverified, only accounts on its tester list can
# connect YouTube. Anyone who can get that far has a Google account, so a
# prefilled Gmail draft is the one-click way to ask to be added.
_YOUTUBE_ACCESS_EMAIL_URL = "https://mail.google.com/mail/?" + urlencode({
    "view": "cm",
    "to": "hello@beatuploader.app",
    "su": "YouTube access for Beatuploader",
    "body": (
        "Hi! Please add my Google account as a YouTube tester for Beatuploader.\n\n"
        "The Google account I connect YouTube with: \n"
    ),
})


@router.post("/youtube/request-access", status_code=status.HTTP_204_NO_CONTENT)
async def request_youtube_access(_: CurrentUser) -> Response:
    """Desktop: open the prefilled access-request email in the user's browser.

    Nothing is sent from here; the user reviews and sends it from their own
    Gmail, so the app still never sends user data to us.
    """
    if not get_settings().local_mode:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if not get_settings().sandbox:
        webbrowser.open(_YOUTUBE_ACCESS_EMAIL_URL)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# The hosted API sleeps on Render's free tier and takes up to ~50 s to wake.
_WAITLIST_TIMEOUT_S = 75
# Tests swap in an httpx.MockTransport; None is the real network.
_waitlist_transport: httpx.AsyncBaseTransport | None = None


@router.post(
    "/youtube/access-request",
    response_model=YouTubeAccessOut,
    dependencies=[Depends(limit_dependency(youtube_access_limiter))],
)
async def youtube_access_request(
    payload: YouTubeAccessRequest, _: CurrentUser
) -> YouTubeAccessOut:
    """Desktop: ask to be added to the YouTube tester list.

    The one thing the app sends us, and only when the producer types their
    Google account and asks: it goes to the hosted waitlist, which tells the
    owner to add them and emails them about the wait. Saved locally only once
    the waitlist has it, so a failed send still shows the request form.
    """
    if not get_settings().local_mode:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    email = str(payload.email).strip().lower()
    if get_settings().sandbox:
        # Never sent: the sandbox doesn't reach the waitlist.
        requested_at = datetime.now(UTC)
        local_state.update_prefs(
            youtube_access_email=email, youtube_access_requested_at=requested_at
        )
        return YouTubeAccessOut(email=email, requested_at=requested_at)
    try:
        async with httpx.AsyncClient(
            transport=_waitlist_transport, timeout=_WAITLIST_TIMEOUT_S
        ) as client:
            res = await client.post(
                get_settings().waitlist_url, json={"email": email, "source": "app"}
            )
    except httpx.HTTPError:
        log.exception("YouTube access request didn't reach the waitlist")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Couldn't reach Beatuploader. Check your connection and try again.",
        ) from None
    if res.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many tries. Wait a few minutes and try again.",
        )
    if not res.is_success:
        log.warning("Waitlist refused a YouTube access request: HTTP %s", res.status_code)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Couldn't send your request. Try again, or email us from Gmail.",
        )

    requested_at = datetime.now(UTC)
    local_state.update_prefs(
        youtube_access_email=email, youtube_access_requested_at=requested_at
    )
    return YouTubeAccessOut(email=email, requested_at=requested_at)


async def _upsert_connection(
    db, *, user_id: int, provider: PlatformProvider, **fields
) -> PlatformConnection:
    """Create or update the user's connection to ``provider`` as connected,
    with ``fields`` (encrypted tokens, session, label) set on it. The caller
    commits."""
    connection = await db.scalar(
        select(PlatformConnection).where(
            PlatformConnection.user_id == user_id,
            PlatformConnection.provider == provider,
        )
    )
    if connection is None:
        connection = PlatformConnection(user_id=user_id, provider=provider)
        db.add(connection)
    for name, value in fields.items():
        setattr(connection, name, value)
    connection.status = PlatformStatus.connected
    connection.last_error = None
    connection.connected_at = datetime.now(UTC)
    return connection


@router.get(
    "/{provider}/callback",
    dependencies=[Depends(limit_dependency(oauth_callback_limiter))],
)
async def oauth_callback(
    provider: PlatformProvider,
    db: DbSession,
    code: str | None = Query(default=None, max_length=2048),
    state: str | None = Query(default=None, max_length=2048),
    error: str | None = Query(default=None, max_length=256),
) -> Response:
    """Where every OAuth platform's consent screen sends the user back.

    No session reaches it (the system browser lands here), so the signed
    ``state`` is the credential: it names the user and must have been issued
    for this platform."""

    def fail(detail: str) -> Response:
        return _oauth_return({"status": "error", "provider": provider.value, "detail": detail})

    try:
        connector = get_connector(provider)
    except ValueError:
        return fail("unsupported")
    if connector.method != AuthMethod.oauth:
        return fail("unsupported")
    if error:
        return fail(error)
    if not code or not state:
        return fail("missing_code")
    try:
        user_id = int(read_state(state, provider)["uid"])
    # Forged or expired (JWTError), another platform's (ValueError), or no
    # usable uid in it (KeyError, TypeError, ValueError).
    except (JWTError, KeyError, TypeError, ValueError):
        return fail("invalid_state")

    try:
        token_data = await connector.complete_authorize(code=code, state=state)
    except Exception:
        log.exception("%s OAuth complete_authorize failed", connector.display_name)
        return fail("exchange_failed")

    await _upsert_connection(
        db,
        user_id=user_id,
        provider=provider,
        access_token_encrypted=token_data["access_token_encrypted"],
        refresh_token_encrypted=token_data.get("refresh_token_encrypted"),
        expires_at=token_data.get("expires_at"),
        account_label=token_data.get("account_label"),
    )
    await db.commit()
    return _oauth_return({"status": "connected", "provider": provider.value})


async def _persist_beatstars_connection(
    *, db, user_id: int, session_enc: str, label: str
) -> None:
    await _upsert_connection(
        db,
        user_id=user_id,
        provider=PlatformProvider.beatstars,
        account_label=label,
        # The BeatStars password is never stored. Writing None clears one an
        # older version left here.
        access_token_encrypted=None,
        session_data_encrypted=session_enc,
    )
    if get_settings().local_mode:
        user = await db.get(User, user_id)
        if user is not None and user.handle == LOCAL_USER_HANDLE and _usable_name(label):
            # Their BeatStars name is almost always the producer name they'd
            # pick; only replaces the placeholder, never a name they chose.
            user.handle = label.strip()
    await db.commit()


_NAME_RE = re.compile(r"^[a-zA-Z0-9_. -]{2,64}$")


def _usable_name(label: str | None) -> bool:
    # The label falls back to the login identifier when BeatStars doesn't
    # return a username, which is often an email: never show that as a name.
    return bool(label) and "@" not in label and bool(_NAME_RE.match(label.strip()))


@router.post(
    "/beatstars/credentials",
    dependencies=[Depends(limit_dependency(beatstars_credentials_limiter))],
)
async def beatstars_credentials(
    payload: BeatStarsCredentials,
    user: CurrentUser,
    db: DbSession,
) -> dict:
    """Log in to BeatStars to check the credentials, then save the encrypted
    session (never the password).

    If BeatStars asks for an SMS code, the response is
    ``{"status": "sms_required", "challenge_id": ...}`` and the login waits
    server-side for the code. Send it with POST /beatstars/sms.
    """
    if get_settings().sandbox:
        # The login is never attempted, so these credentials go nowhere.
        await sandbox.connect(PlatformProvider.beatstars)
        return {"status": "connected", "account_label": "sandbox beatstars"}
    challenge = create_bs_challenge(user_id=user.id)
    loop = asyncio.get_running_loop()

    def on_sms_detected(hint: str | None) -> None:
        # Runs on the login's worker thread; the Event belongs to the main loop.
        def _set() -> None:
            challenge.sms_hint = hint
            challenge.sms_event.set()

        loop.call_soon_threadsafe(_set)

    def get_code_blocking() -> str | None:
        try:
            item = challenge.code_queue.get(timeout=_SMS_WAIT_TIMEOUT_S)
        except queue.Empty:
            return None
        if is_cancel_sentinel(item):
            return None
        return str(item)

    def on_code_rejected(tries_left: int) -> None:
        def _set() -> None:
            challenge.tries_left = tries_left
            challenge.rejected_event.set()

        loop.call_soon_threadsafe(_set)

    handler = SmsHandler(
        on_detected=on_sms_detected, get_code=get_code_blocking, on_rejected=on_code_rejected
    )

    worker_task = asyncio.create_task(
        beatstars_connect_with_credentials(
            username=payload.username,
            password=payload.password,
            sms_handler=handler,
        )
    )
    sms_wait = asyncio.create_task(challenge.sms_event.wait())

    try:
        done, pending = await asyncio.wait(
            {worker_task, sms_wait},
            return_when=asyncio.FIRST_COMPLETED,
        )
    except BaseException:
        # Our own await was cancelled: clean up as best we can.
        sms_wait.cancel()
        worker_task.cancel()
        remove_bs_challenge(challenge.id)
        raise

    if worker_task in done:
        # Login completed (or failed) without ever reaching SMS.
        sms_wait.cancel()
        remove_bs_challenge(challenge.id)
        try:
            session_enc, label = worker_task.result()
        except _PRODUCER_MESSAGES as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except Exception:
            log.exception("BeatStars credentials login failed")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=_CONNECT_FAILED,
            ) from None

        await _persist_beatstars_connection(
            db=db,
            user_id=user.id,
                session_enc=session_enc,
            label=label,
        )
        return {"status": "connected", "account_label": label}

    # SMS needed: the login waits for a code. POST /beatstars/sms awaits the
    # task stored on the challenge.
    challenge.worker_task = worker_task
    return {
        "status": "sms_required",
        "challenge_id": challenge.id,
        "hint": challenge.sms_hint
        or "BeatStars sent a verification code to your phone.",
    }


@router.post(
    "/beatstars/sms",
    dependencies=[Depends(limit_dependency(beatstars_sms_limiter))],
)
async def beatstars_sms_submit(
    payload: BeatStarsSmsSubmit,
    user: CurrentUser,
    db: DbSession,
) -> dict:
    """Submit the SMS verification code for an in-flight BeatStars login."""
    code = payload.code.strip()
    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Code is required"
        )

    challenge = get_bs_challenge(payload.challenge_id)
    if challenge is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Challenge expired — start over from the Connect dialog.",
        )
    if challenge.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
    if challenge.worker_task is None:
        # SMS event never fired or another SMS submit already consumed the task.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This challenge is not awaiting an SMS code.",
        )

    challenge.rejected_event.clear()
    try:
        challenge.code_queue.put_nowait(code)
    except queue.Full:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A code is already being verified for this challenge.",
        ) from None

    worker_task = challenge.worker_task
    rejected = asyncio.create_task(challenge.rejected_event.wait())
    try:
        await asyncio.wait({worker_task, rejected}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        rejected.cancel()
    if not worker_task.done():
        # BeatStars rejected the code and the login is waiting for another:
        # the producer retypes it without a new SMS.
        return {"status": "wrong_code", "tries_left": challenge.tries_left}

    try:
        session_enc, label = await worker_task
    except _PRODUCER_MESSAGES as exc:
        remove_bs_challenge(challenge.id)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except Exception:
        remove_bs_challenge(challenge.id)
        log.exception("BeatStars SMS submission failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=_CONNECT_FAILED,
        ) from None

    await _persist_beatstars_connection(
        db=db,
        user_id=user.id,
        session_enc=session_enc,
        label=label,
    )
    remove_bs_challenge(challenge.id)
    return {"status": "connected", "account_label": label}


@router.delete("/beatstars/sms/{challenge_id}", status_code=status.HTTP_204_NO_CONTENT)
async def beatstars_sms_cancel(
    challenge_id: str,
    user: CurrentUser,
) -> None:
    """Abort an in-flight BeatStars SMS challenge, ending its waiting login."""
    challenge = get_bs_challenge(challenge_id)
    if challenge is None:
        return  # already gone
    if challenge.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
    cancel_bs_challenge(challenge_id)
    # No need to await worker_task: the cancel sentinel makes the login raise
    # SmsCancelled and exit on its own.
    return None


@router.delete("/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    provider: PlatformProvider,
    user: CurrentUser,
    db: DbSession,
) -> None:
    existing = await db.scalar(
        select(PlatformConnection).where(
            PlatformConnection.user_id == user.id,
            PlatformConnection.provider == provider,
        )
    )
    if existing is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not connected")

    connector = get_connector(provider)
    await connector.disconnect(existing)
    await db.delete(existing)
    await db.commit()
