from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db import AsyncSessionLocal, get_db
from app.models.user import User
from app.security import decode_access_token

# auto_error=False so desktop (local) mode, which has no tokens, isn't 401'd by
# the scheme itself; hosted mode raises below when the token is missing.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

DbSession = Annotated[AsyncSession, Depends(get_db)]


LOCAL_USER_EMAIL = "local@beatuploader.app"
# Placeholder name until the producer sets one (or connecting BeatStars fills
# it in, see api/platforms.py).
LOCAL_USER_HANDLE = "producer"


async def get_local_user(db: AsyncSession) -> User:
    """The single implicit user of the desktop app.

    Desktop mode has no accounts — the session-token middleware in main.py is
    what gates access — but every table is keyed by user_id, so one row stands
    in for "whoever owns this machine". `ensure_local_user` makes it at
    startup; creating it here only covers a row that is somehow missing.
    """
    user = await db.scalar(select(User).order_by(User.id).limit(1))
    if user is None:
        user = User(email=LOCAL_USER_EMAIL, handle=LOCAL_USER_HANDLE)
        db.add(user)
        try:
            await db.commit()
        except IntegrityError:
            # Another request made it first (the main window and the FL
            # companion's window load at the same moment): use that one.
            await db.rollback()
            return await db.scalar(select(User).order_by(User.id).limit(1))
        await db.refresh(user)
    return user


async def ensure_local_user(sessions: async_sessionmaker | None = None) -> None:
    """Make the local user at startup, before any request can ask for it.

    On a new install the main window and the FL companion's window load at the
    same moment. Two requests both creating the user can fail one of them with
    SQLite's "database is locked", so the row must already be there.
    """
    async with (sessions or AsyncSessionLocal)() as db:
        await get_local_user(db)


async def get_current_user(
    db: DbSession,
    token: Annotated[str | None, Depends(oauth2_scheme)],
) -> User:
    if get_settings().local_mode:
        return await get_local_user(db)

    credentials_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if token is None:
        raise credentials_exc
    try:
        payload = decode_access_token(token)
        user_id = payload.get("sub")
        if user_id is None:
            raise credentials_exc
    except ValueError as exc:
        raise credentials_exc from exc

    try:
        user_id_int = int(user_id)
    except (TypeError, ValueError) as exc:
        raise credentials_exc from exc

    user = await db.get(User, user_id_int)
    if user is None:
        raise credentials_exc

    # A JWT issued before the user's last password change is revoked.
    if user.password_changed_at is not None:
        iat = payload.get("iat")
        # iat from python-jose comes back as int (seconds since epoch).
        if iat is None:
            raise credentials_exc
        try:
            iat_dt = datetime.fromtimestamp(int(iat), tz=UTC)
        except (TypeError, ValueError, OSError) as exc:
            raise credentials_exc from exc
        # SQLite drops tzinfo on DateTime(timezone=True); Postgres keeps it.
        # We only ever write UTC, so a naive value is UTC.
        changed_at = user.password_changed_at
        if changed_at.tzinfo is None:
            changed_at = changed_at.replace(tzinfo=UTC)
        # Allow 1s slack to absorb sub-second clock differences when a token
        # is issued in the same request that sets password_changed_at.
        if iat_dt < changed_at.replace(microsecond=0):
            raise credentials_exc

    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
