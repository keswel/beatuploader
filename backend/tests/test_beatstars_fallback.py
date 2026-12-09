"""The legacy Playwright BeatStars connector (BEATSTARS_USE_HTTP=false) must
never keep the password: connect hands back None for it, and an expired session
asks for a reconnect instead of logging in again. The browser steps are stubbed,
so no Playwright browser is launched."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import get_settings
from app.models.platform import PlatformConnection, PlatformProvider
from app.services.platforms import beatstars
from app.services.platforms.base import BeatMetadata, PlatformSessionExpired


@pytest.fixture(autouse=True)
def playwright_transport(monkeypatch):
    monkeypatch.setattr(get_settings(), "beatstars_use_http", False)


@pytest.mark.asyncio
async def test_connect_does_not_return_the_password(monkeypatch) -> None:
    monkeypatch.setattr(
        beatstars,
        "_do_login",
        lambda username, password, sms_handler=None: beatstars.LoginResult(
            storage_state={"cookies": [], "origins": []}, account_label="prod"
        ),
    )

    password_enc, session_enc, label = await beatstars.connect_with_credentials(
        username="me@example.com", password="hunter2"
    )

    assert password_enc is None
    assert session_enc
    assert label == "prod"


@pytest.mark.asyncio
async def test_expired_session_asks_for_reconnect(monkeypatch, tmp_path: Path) -> None:
    logins: list[str] = []
    monkeypatch.setattr(beatstars, "_do_upload", lambda storage, path, meta: (None, None, True))
    monkeypatch.setattr(
        beatstars, "_do_login", lambda *a, **k: logins.append("login")
    )
    connection = PlatformConnection(
        provider=PlatformProvider.beatstars, account_label="me@example.com"
    )
    meta = BeatMetadata(title="Beat", tags=[], bpm=None, music_key=None, price_cents=None)

    with pytest.raises(PlatformSessionExpired):
        await beatstars.BeatStarsConnector().upload(
            connection, file_path=tmp_path / "beat.mp3", meta=meta
        )
    assert logins == []
