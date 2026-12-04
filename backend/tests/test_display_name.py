"""Desktop display name: the local user's handle, filled from BeatStars on
connect and editable (with spaces) in Settings."""

import pytest
from fastapi import HTTPException

from app.api import auth, platforms
from app.config import get_settings
from app.deps import LOCAL_USER_HANDLE
from app.models.platform import PlatformConnection
from app.models.user import User
from app.schemas.user import UserUpdate


async def _user(db, handle: str = LOCAL_USER_HANDLE) -> User:
    user = User(email="local@beatuploader.app", handle=handle)
    db.add(user)
    await db.commit()
    return user


async def _connect(db, user: User, label: str) -> None:
    await platforms._persist_beatstars_connection(
        db=db, user_id=user.id, password_enc=None, session_enc="s", label=label
    )
    await db.refresh(user)


@pytest.fixture
def local_mode(monkeypatch):
    monkeypatch.setattr(get_settings(), "local_mode", True)


async def test_connect_names_the_placeholder_user(db_session, local_mode):
    user = await _user(db_session)
    await _connect(db_session, user, "Lil Producer")
    assert user.handle == "Lil Producer"


async def test_connect_keeps_a_name_the_user_chose(db_session, local_mode):
    user = await _user(db_session, handle="Chosen")
    await _connect(db_session, user, "beatstarsname")
    assert user.handle == "Chosen"


@pytest.mark.parametrize("label", ["me@example.com", "", "x", "名前"])
async def test_connect_skips_unusable_labels(db_session, local_mode, label):
    user = await _user(db_session)
    await _connect(db_session, user, label)
    assert user.handle == LOCAL_USER_HANDLE
    # The connection itself is still saved.
    assert await db_session.get(PlatformConnection, 1) is not None


async def test_connect_leaves_hosted_handles_alone(db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "local_mode", False)
    user = await _user(db_session)
    await _connect(db_session, user, "beatstarsname")
    assert user.handle == LOCAL_USER_HANDLE


async def test_desktop_name_can_have_spaces(db_session, local_mode):
    user = await _user(db_session)
    out = await auth.update_me(UserUpdate(handle="  Lil Tecca "), user, db_session)
    assert out.handle == "Lil Tecca"


async def test_hosted_handle_still_rejects_spaces(db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "local_mode", False)
    user = await _user(db_session)
    with pytest.raises(HTTPException) as exc:
        await auth.update_me(UserUpdate(handle="Lil Tecca"), user, db_session)
    assert exc.value.status_code == 422
