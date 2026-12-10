"""#52: a dead YouTube sign-in asks for a reconnect instead of showing Google's
raw error. While the Google app is in Testing, refresh tokens expire after 7
days, so this happens to every YouTube user weekly. Google is never called:
Credentials.refresh is stubbed."""

from datetime import UTC, datetime, timedelta

import pytest
from google.auth.exceptions import RefreshError, TransportError

from app.models.platform import PlatformConnection, PlatformProvider
from app.security import decrypt_token, encrypt_token
from app.services.platforms import youtube
from app.services.platforms.base import BeatMetadata, PlatformSessionExpired

DEAD_GRANT = RefreshError(
    "invalid_grant: Token has been expired or revoked.",
    {"error": "invalid_grant", "error_description": "Token has been expired or revoked."},
)


def _connection(*, expired=True, refresh=True) -> PlatformConnection:
    return PlatformConnection(
        provider=PlatformProvider.youtube,
        access_token_encrypted=encrypt_token("old-access"),
        refresh_token_encrypted=encrypt_token("refresh") if refresh else None,
        expires_at=datetime.now(UTC) + (timedelta(hours=-1) if expired else timedelta(hours=1)),
    )


def _meta(tmp_path) -> BeatMetadata:
    wav = tmp_path / "beat.wav"
    wav.write_bytes(b"wav")
    return BeatMetadata(
        title="t", tags=[], bpm=None, music_key=None, price_cents=None, master_path=wav
    )


@pytest.fixture
def rendered(monkeypatch):
    calls: list[str] = []

    def make(image, audio, out):
        calls.append(out.name)
        out.write_bytes(b"mp4")
        return out

    monkeypatch.setattr(youtube, "make_still_video", make)
    return calls


def _refresh_raises(monkeypatch, exc):
    def refresh(self, request):
        raise exc

    monkeypatch.setattr(youtube.Credentials, "refresh", refresh)


async def test_an_expired_sign_in_asks_to_reconnect_before_rendering(
    tmp_path, monkeypatch, rendered
):
    _refresh_raises(monkeypatch, DEAD_GRANT)
    with pytest.raises(PlatformSessionExpired, match="Reconnect YouTube"):
        await youtube.YouTubeConnector().upload(
            _connection(), file_path=tmp_path / "beat.wav", meta=_meta(tmp_path)
        )
    assert rendered == []  # failed in a second, not after making the video


async def test_no_stored_refresh_token_asks_to_reconnect(tmp_path, rendered):
    with pytest.raises(PlatformSessionExpired):
        await youtube.YouTubeConnector().upload(
            _connection(refresh=False), file_path=tmp_path / "beat.wav", meta=_meta(tmp_path)
        )


@pytest.mark.parametrize(
    "exc",
    [
        TransportError("connection reset"),
        RefreshError("internal_failure: try again", {"error": "internal_failure"}),
    ],
)
async def test_other_refresh_failures_dont_ask_to_reconnect(tmp_path, monkeypatch, rendered, exc):
    _refresh_raises(monkeypatch, exc)
    with pytest.raises(RuntimeError, match="Couldn't reach Google") as err:
        await youtube.YouTubeConnector().upload(
            _connection(), file_path=tmp_path / "beat.wav", meta=_meta(tmp_path)
        )
    assert not isinstance(err.value, PlatformSessionExpired)


async def test_a_renewed_token_is_saved_on_the_connection(monkeypatch):
    def refresh(self, request):
        self.token = "new-access"
        self.expiry = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)

    monkeypatch.setattr(youtube.Credentials, "refresh", refresh)
    connection = _connection()

    creds = await youtube.YouTubeConnector()._fresh_credentials(connection)

    assert creds.token == "new-access"
    assert decrypt_token(connection.access_token_encrypted) == "new-access"
    assert connection.expires_at > datetime.now(UTC)


async def test_a_valid_token_isnt_renewed(monkeypatch):
    _refresh_raises(monkeypatch, AssertionError("refreshed a valid token"))
    creds = await youtube.YouTubeConnector()._fresh_credentials(_connection(expired=False))
    assert creds.token == "old-access"


async def test_a_refusal_mid_upload_asks_to_reconnect(tmp_path, monkeypatch, rendered):
    def build(*args, **kwargs):
        raise DEAD_GRANT  # google-auth renewing during a long upload

    monkeypatch.setattr(youtube, "build", build)
    with pytest.raises(PlatformSessionExpired):
        await youtube.YouTubeConnector().upload(
            _connection(expired=False), file_path=tmp_path / "beat.wav", meta=_meta(tmp_path)
        )
