"""Early-release signup from the public landing page. Stores the email only.

The landing page's download form (`source="download"`) and the desktop app's
YouTube access request (`source="app"`) post here too: during the beta the
owner adds each of those addresses to the Google tester list by hand. So a new
signup emails the owner, and a new tester request also gets a short note
explaining the wait.
"""

from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.deps import DbSession
from app.models.waitlist import WaitlistSignup
from app.services.email import send_email
from app.services.rate_limit import limit_dependency, waitlist_limiter

router = APIRouter(prefix="/waitlist", tags=["waitlist"])


REPLY_TO = "hello@beatuploader.app"

DOWNLOAD_SUBJECT = "Getting you set up with YouTube uploads"
# One line per paragraph: hard-wrapped plain text breaks oddly on phones.
DOWNLOAD_BODY = "\n\n".join([
    "Hi,",
    "Thanks for downloading Beatuploader!",
    "BeatStars uploads work right away. YouTube needs one more step from us. "
    "While the app is in beta, Google only lets accounts we've added by hand "
    "connect to it. Opening it up to everyone takes Google a few weeks of "
    "review, so until then we add people one at a time.",
    "We'll add {email} and email you once it's done, usually within a day or "
    "two. Then open Beatuploader, go to Platforms and connect YouTube.",
    "Want to use a different Google account, or stuck on anything? Just reply "
    "to this email.",
    "Beatuploader",
]) + "\n"


class WaitlistJoin(BaseModel):
    email: EmailStr
    # Where the signup came from. Older clients send no source; they were the
    # early-release form.
    source: Literal["download", "app", "early_access"] = "early_access"


_SOURCE_NAMES = {
    "download": "download form",
    "app": "desktop app",
    "early_access": "early access form",
}

# Sources that are asking for YouTube tester access, not just early releases.
_TESTER_SOURCES = {"download", "app"}


class WaitlistCount(BaseModel):
    count: int


@router.get("/count", response_model=WaitlistCount)
async def waitlist_count(db: DbSession) -> WaitlistCount:
    count = await db.scalar(select(func.count()).select_from(WaitlistSignup))
    return WaitlistCount(count=count or 0)


@router.post(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(limit_dependency(waitlist_limiter))],
)
async def join_waitlist(
    payload: WaitlistJoin, db: DbSession, background: BackgroundTasks
) -> None:
    # Same response whether or not the address was already on the list, so the
    # endpoint can't be used to check who signed up. Emails go out only for a
    # new address, which also means nobody can make us mail someone twice.
    email = payload.email.strip().lower()
    exists = await db.scalar(
        select(WaitlistSignup.id).where(WaitlistSignup.email == email)
    )
    if exists:
        return
    db.add(WaitlistSignup(email=email))
    try:
        await db.commit()
    except IntegrityError:
        # Concurrent signup with the same address won the insert.
        await db.rollback()
        return

    count = await db.scalar(select(func.count()).select_from(WaitlistSignup))
    # Background tasks run after the response, so a slow SMTP server never
    # holds up the download. send_email logs failures instead of raising.
    notify_to = get_settings().waitlist_notify_to
    if notify_to:
        kind = {"download": "Download", "app": "App request"}.get(
            payload.source, "Early-release signup"
        )
        background.add_task(
            send_email,
            to=notify_to,
            subject=f"{kind}: {email} (#{count})",
            body=(
                f"{email} just joined from the {_SOURCE_NAMES[payload.source]}.\n"
                f"Signups so far: {count}\n"
                + (
                    "\nAdd them to the Google tester list, then email them that "
                    "YouTube is ready.\n"
                    if payload.source in _TESTER_SOURCES
                    else ""
                )
            ),
        )
    if payload.source in _TESTER_SOURCES:
        background.add_task(
            send_email,
            to=email,
            subject=DOWNLOAD_SUBJECT,
            body=DOWNLOAD_BODY.format(email=email),
            reply_to=REPLY_TO,
        )
