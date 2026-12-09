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
from sqlalchemy import select

log = logging.getLogger(__name__)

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
from app.services.platforms import get_connector, list_connectors
from app.services.platforms._challenges import (
    cancel_challenge as cancel_bs_challenge,
    create_challenge as create_bs_challenge,
    get_challenge as get_bs_challenge,
    is_cancel_sentinel,
    remove_challenge as remove_bs_challenge,
)
from app.services.platforms.beatstars import (
    SmsCancelled,
    SmsHandler,
    connect_with_credentials as beatstars_connect_with_credentials,
)
from app.services.platforms.soundcloud import verify_state as soundcloud_verify_state
from app.services.platforms.youtube import verify_state
from app.services.rate_limit import (
    beatstars_credentials_limiter,
    beatstars_sms_limiter,
    limit_dependency,
    youtube_access_limiter,
)

# Per-user worker stays parked on the SMS page for this long before timing out.
# Matches the in-memory challenge TTL (10 min) loosely; the queue timeout below
# is what actually kills the browser.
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
    """Begin OAuth flow. Frontend redirects user to authorize_url."""
    connector = get_connector(provider)
    try:
        redirect = await connector.start_authorize(
            user_id=user.id,
            redirect_uri="",  # connectors compute their own callback URL from settings
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except NotImplementedError as exc:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=str(exc),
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
    prefs = local_state.read_prefs().model_copy(
        update={"youtube_access_email": email, "youtube_access_requested_at": requested_at}
    )
    local_state.write_prefs(prefs)
    return YouTubeAccessOut(email=email, requested_at=requested_at)


@router.get("/youtube/callback")
async def youtube_callback(
    db: DbSession,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> Response:
    _redirect = _oauth_return

    if error:
        return _redirect({"status": "error", "provider": "youtube", "detail": error})

    if not code or not state:
        return _redirect({"status": "error", "provider": "youtube", "detail": "missing_code"})

    try:
        user_id = verify_state(state)
    except Exception:
        return _redirect({"status": "error", "provider": "youtube", "detail": "invalid_state"})

    connector = get_connector(PlatformProvider.youtube)
    try:
        token_data = await connector.complete_authorize(code=code, state=state, redirect_uri="")
    except Exception:
        log.exception("YouTube OAuth complete_authorize failed")
        return _redirect(
            {"status": "error", "provider": "youtube", "detail": "exchange_failed"}
        )

    # Upsert connection
    existing = await db.scalar(
        select(PlatformConnection).where(
            PlatformConnection.user_id == user_id,
            PlatformConnection.provider == PlatformProvider.youtube,
        )
    )
    if existing is None:
        existing = PlatformConnection(
            user_id=user_id, provider=PlatformProvider.youtube
        )
        db.add(existing)

    existing.access_token_encrypted = token_data["access_token_encrypted"]
    existing.refresh_token_encrypted = token_data.get("refresh_token_encrypted")
    existing.expires_at = token_data.get("expires_at")
    existing.account_label = token_data.get("account_label")
    existing.status = PlatformStatus.connected
    existing.last_error = None
    existing.connected_at = datetime.now(UTC)

    await db.commit()
    return _redirect({"status": "connected", "provider": "youtube"})


@router.get("/soundcloud/callback")
async def soundcloud_callback(
    db: DbSession,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> Response:
    _redirect = _oauth_return

    if error:
        return _redirect({"status": "error", "provider": "soundcloud", "detail": error})
    if not code or not state:
        return _redirect({"status": "error", "provider": "soundcloud", "detail": "missing_code"})

    try:
        user_id, _verifier = soundcloud_verify_state(state)
    except Exception:
        return _redirect({"status": "error", "provider": "soundcloud", "detail": "invalid_state"})

    connector = get_connector(PlatformProvider.soundcloud)
    try:
        token_data = await connector.complete_authorize(code=code, state=state, redirect_uri="")
    except Exception:
        log.exception("SoundCloud OAuth complete_authorize failed")
        return _redirect(
            {"status": "error", "provider": "soundcloud", "detail": "exchange_failed"}
        )

    existing = await db.scalar(
        select(PlatformConnection).where(
            PlatformConnection.user_id == user_id,
            PlatformConnection.provider == PlatformProvider.soundcloud,
        )
    )
    if existing is None:
        existing = PlatformConnection(
            user_id=user_id, provider=PlatformProvider.soundcloud
        )
        db.add(existing)

    existing.access_token_encrypted = token_data["access_token_encrypted"]
    existing.refresh_token_encrypted = token_data.get("refresh_token_encrypted")
    existing.expires_at = token_data.get("expires_at")
    existing.account_label = token_data.get("account_label")
    existing.status = PlatformStatus.connected
    existing.last_error = None
    existing.connected_at = datetime.now(UTC)

    await db.commit()
    return _redirect({"status": "connected", "provider": "soundcloud"})


async def _persist_beatstars_connection(
    *, db, user_id: int, password_enc: str | None, session_enc: str, label: str
) -> None:
    existing = await db.scalar(
        select(PlatformConnection).where(
            PlatformConnection.user_id == user_id,
            PlatformConnection.provider == PlatformProvider.beatstars,
        )
    )
    if existing is None:
        existing = PlatformConnection(
            user_id=user_id, provider=PlatformProvider.beatstars
        )
        db.add(existing)

    existing.account_label = label
    # None on the default HTTP transport (password never stored); only the
    # legacy Playwright fallback puts an encrypted password here.
    existing.access_token_encrypted = password_enc
    existing.session_data_encrypted = session_enc
    existing.status = PlatformStatus.connected
    existing.last_error = None
    existing.connected_at = datetime.now(UTC)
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
    """Validate BeatStars credentials by logging in via Playwright, then persist them encrypted.

    If BeatStars challenges us with SMS 2FA, the response is
    ``{"status": "sms_required", "challenge_id": ...}`` and the live login
    session is parked server-side waiting for the code. Follow up with
    POST /beatstars/sms to submit it.
    """
    challenge = create_bs_challenge(user_id=user.id, username=payload.username)
    loop = asyncio.get_running_loop()

    def on_sms_detected(hint: str | None) -> None:
        # Called from the worker thread. Schedule the asyncio Event set + hint
        # update on the main loop.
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

    handler = SmsHandler(on_detected=on_sms_detected, get_code=get_code_blocking)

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
        # Best-effort cleanup if our own awaiting is cancelled.
        sms_wait.cancel()
        worker_task.cancel()
        remove_bs_challenge(challenge.id)
        raise

    if worker_task in done:
        # Login completed (or failed) without ever reaching SMS.
        sms_wait.cancel()
        remove_bs_challenge(challenge.id)
        try:
            password_enc, session_enc, label = worker_task.result()
        except (RuntimeError, SmsCancelled) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        except Exception as exc:
            # Belt-and-suspenders: log.exception sometimes gets filtered/dropped
            # by the host's log pipeline on free tiers. Emit a guaranteed
            # stdout line + traceback so the failure cause surfaces regardless.
            import sys
            import traceback
            print(
                f"[beatstars-credentials] worker failed: {type(exc).__name__}: {exc}",
                file=sys.stdout,
                flush=True,
            )
            traceback.print_exc(file=sys.stdout)
            sys.stdout.flush()
            log.exception("BeatStars credentials login failed")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Couldn't connect to BeatStars",
            )

        await _persist_beatstars_connection(
            db=db,
            user_id=user.id,
            password_enc=password_enc,
            session_enc=session_enc,
            label=label,
        )
        return {"status": "connected", "account_label": label}

    # SMS branch — worker is parked at the verify page waiting for a code.
    # Stash the task on the challenge; the /beatstars/sms endpoint awaits it.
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

    try:
        challenge.code_queue.put_nowait(code)
    except queue.Full:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A code is already being verified for this challenge.",
        )

    worker_task = challenge.worker_task
    try:
        password_enc, session_enc, label = await worker_task
    except (RuntimeError, SmsCancelled) as exc:
        remove_bs_challenge(challenge.id)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except Exception:
        remove_bs_challenge(challenge.id)
        log.exception("BeatStars SMS submission failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Couldn't complete BeatStars verification",
        )

    await _persist_beatstars_connection(
        db=db,
        user_id=user.id,
        password_enc=password_enc,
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
    """Abort an in-flight BeatStars SMS challenge (closes the parked browser)."""
    challenge = get_bs_challenge(challenge_id)
    if challenge is None:
        return  # already gone
    if challenge.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)
    cancel_bs_challenge(challenge_id)
    # We don't await the worker_task here — it will exit on its own as the
    # code_queue receives the cancel sentinel and the login raises SmsCancelled.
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
