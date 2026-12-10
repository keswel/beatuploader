"""GET /api/platforms/{provider}/callback: one route for every OAuth platform.

The token exchange is stubbed; nothing reaches Google or SoundCloud.
"""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app.main import LocalSessionMiddleware
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.user import User
from app.services.platforms import _oauth_state, get_connector

OAUTH = [PlatformProvider.youtube, PlatformProvider.soundcloud]


@pytest.fixture
async def user_id(db_session) -> int:
    user = User(email="p@example.com", handle="producer", password_hash="x")
    db_session.add(user)
    await db_session.commit()
    return user.id


@pytest.fixture
def exchange(monkeypatch):
    """Stub every OAuth connector's token exchange; records the calls."""
    calls: list[str] = []
    expires = datetime.now(UTC) + timedelta(hours=1)

    def stub(provider):
        async def complete_authorize(*, code, state, redirect_uri):
            calls.append(f"{provider.value}:{code}")
            return {
                "access_token_encrypted": f"enc-access-{provider.value}",
                "refresh_token_encrypted": f"enc-refresh-{provider.value}",
                "expires_at": expires,
                "account_label": f"{provider.value} channel",
            }
        return complete_authorize

    for provider in OAUTH:
        monkeypatch.setattr(get_connector(provider), "complete_authorize", stub(provider))
    return calls


def _result(res) -> dict[str, str]:
    """Hosted mode redirects to /platforms?status=…&provider=…&detail=…"""
    assert res.status_code == 302
    return {k: v[0] for k, v in parse_qs(urlparse(res.headers["location"]).query).items()}


def _state(user_id: int, provider: PlatformProvider) -> str:
    extra = {"cv": "verifier"} if provider == PlatformProvider.soundcloud else {}
    return _oauth_state.make_state(user_id, provider, **extra)


@pytest.mark.parametrize("provider", OAUTH)
async def test_callback_connects_the_platform(client, db_session, user_id, exchange, provider):
    res = await client.get(
        f"/api/platforms/{provider.value}/callback",
        params={"code": "abc", "state": _state(user_id, provider)},
    )

    assert _result(res) == {"status": "connected", "provider": provider.value}
    assert exchange == [f"{provider.value}:abc"]
    conn = await db_session.scalar(select(PlatformConnection).where(
        PlatformConnection.user_id == user_id, PlatformConnection.provider == provider,
    ))
    assert conn.status == PlatformStatus.connected
    assert conn.access_token_encrypted == f"enc-access-{provider.value}"
    assert conn.refresh_token_encrypted == f"enc-refresh-{provider.value}"
    assert conn.account_label == f"{provider.value} channel"
    assert conn.connected_at is not None


async def test_reconnecting_updates_the_existing_connection(client, db_session, user_id, exchange):
    db_session.add(PlatformConnection(
        user_id=user_id, provider=PlatformProvider.youtube, status=PlatformStatus.error,
        last_error="Your YouTube sign-in expired.", access_token_encrypted="old",
    ))
    await db_session.commit()

    await client.get(
        "/api/platforms/youtube/callback",
        params={"code": "abc", "state": _state(user_id, PlatformProvider.youtube)},
    )

    db_session.expire_all()
    rows = (await db_session.scalars(select(PlatformConnection))).all()
    assert len(rows) == 1
    assert rows[0].status == PlatformStatus.connected
    assert rows[0].last_error is None
    assert rows[0].access_token_encrypted == "enc-access-youtube"


@pytest.mark.parametrize(
    ("params", "detail"),
    [
        ({"error": "access_denied"}, "access_denied"),
        ({"state": "x"}, "missing_code"),
        ({"code": "abc"}, "missing_code"),
        ({"code": "abc", "state": "not-a-signed-state"}, "invalid_state"),
    ],
)
async def test_callback_errors(client, db_session, exchange, params, detail):
    res = await client.get("/api/platforms/youtube/callback", params=params)

    assert _result(res) == {"status": "error", "provider": "youtube", "detail": detail}
    assert exchange == []
    assert (await db_session.scalars(select(PlatformConnection))).all() == []


@pytest.mark.parametrize(
    ("issued_for", "used_on"),
    [
        (PlatformProvider.soundcloud, PlatformProvider.youtube),
        (PlatformProvider.youtube, PlatformProvider.soundcloud),
    ],
)
async def test_state_for_another_platform_is_refused(
    client, user_id, exchange, issued_for, used_on
):
    res = await client.get(
        f"/api/platforms/{used_on.value}/callback",
        params={"code": "abc", "state": _state(user_id, issued_for)},
    )

    assert _result(res)["detail"] == "invalid_state"
    assert exchange == []


@pytest.mark.parametrize("provider", ["beatstars", "spotify"])
async def test_platforms_without_oauth_are_refused(client, user_id, exchange, provider):
    # BeatStars signs in with a password; Spotify has no connector yet.
    res = await client.get(
        f"/api/platforms/{provider}/callback",
        params={"code": "abc", "state": _oauth_state.make_state(user_id, PlatformProvider(provider))},
    )

    assert _result(res) == {"status": "error", "provider": provider, "detail": "unsupported"}


def test_every_callback_skips_the_desktop_session_check() -> None:
    # The system browser lands on callbacks without the app's session token.
    for provider in PlatformProvider:
        assert f"/api/platforms/{provider.value}/callback" in LocalSessionMiddleware._CALLBACKS
    assert "/api/platforms" not in LocalSessionMiddleware._CALLBACKS


# ─── POST /api/platforms/{provider}/connect: errors carry no internals ──────


async def test_start_connect_errors_are_generic(client, user_id, monkeypatch) -> None:
    from app.config import get_settings
    from app.security import create_access_token

    headers = {"Authorization": f"Bearer {create_access_token(str(user_id))}"}
    monkeypatch.setattr(get_settings(), "youtube_client_id", "")

    # Not configured in this build: the reason ("YOUTUBE_CLIENT_ID not set…") stays in the log.
    res = await client.post("/api/platforms/youtube/connect", headers=headers)
    assert res.status_code == 400
    assert "YOUTUBE_CLIENT_ID" not in res.text

    # BeatStars signs in with credentials; its message names an internal route.
    res = await client.post("/api/platforms/beatstars/connect", headers=headers)
    assert res.status_code == 501
    assert "/api/" not in res.text
