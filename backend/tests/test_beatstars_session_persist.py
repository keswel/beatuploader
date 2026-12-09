"""#50: a rotated BeatStars refresh token must reach the database before the
long part of the upload starts.

BeatStars rotates the refresh token on every refresh, so the old one is dead
the moment the refresh succeeds. Quitting the app ends the sidecar with
os._exit, which runs no cleanup: whatever is in the database at that moment is
all the next launch has. These tests look at the database while the file
upload is in flight. No live BeatStars call is made (httpx MockTransport).
"""

import json
import time

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base

from app.config import get_settings
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User
from app.schemas.upload import UploadCreate
from app.security import decrypt_token, encrypt_token
from app.services import jobs
from app.services.platforms import _beatstars_http as bh
from app.services.platforms.base import BeatMetadata
from tests.test_beatstars_http import _fake_jwt, _make_handler

OLD_REFRESH = "refresh-old"
NEW_REFRESH = "refresh-new"


def _expired_session() -> dict:
    # The access token has expired, so the upload has to refresh first.
    return {
        "access_token": _fake_jwt(ttl=-60),
        "refresh_token": OLD_REFRESH,
        "expires_at": int(time.time()) - 60,
        "member_id": "MR123",
        "account_label": "keswel",
    }


def _transport(calls: list[str], on_file_put=None) -> httpx.MockTransport:
    graphql = _make_handler(calls, {})

    async def handler(request: httpx.Request) -> httpx.Response:
        if "/auth/oauth/token" in str(request.url):
            assert b"grant_type=refresh_token" in request.content
            calls.append("REFRESH")
            return httpx.Response(200, json={
                "access_token": _fake_jwt(),
                "token_type": "bearer",
                "refresh_token": NEW_REFRESH,
            })
        if "s3-accelerate.amazonaws.com" in str(request.url) and on_file_put:
            await on_file_put()
        return graphql(request)

    return httpx.MockTransport(handler)


@pytest_asyncio.fixture(params=["memory", "file"])
async def engine(request, db_engine, tmp_path):
    # "file" is how the desktop app runs: a SQLite file with separate
    # connections, so the early save really competes with the job's session
    # for the write lock. The shared in-memory engine can't show that.
    if request.param == "memory":
        yield db_engine
        return
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'app.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        await engine.dispose()


async def test_rotated_session_is_in_the_database_during_the_file_upload(
    engine, monkeypatch, tmp_path
) -> None:
    sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    monkeypatch.setattr(get_settings(), "beatstars_use_http", True)
    monkeypatch.setattr(bh, "_ASSET_POLL_INTERVAL_S", 0)
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"audio-bytes")

    async with sm() as db:
        user = User(email="p@example.com", handle="producer", password_hash="x")
        db.add(user)
        await db.flush()
        connection = PlatformConnection(
            user_id=user.id, provider=PlatformProvider.beatstars,
            status=PlatformStatus.connected, account_label="keswel",
            session_data_encrypted=encrypt_token(json.dumps(_expired_session())),
        )
        db.add(connection)
        job = UploadJob(
            user_id=user.id, filename="beat.mp3", tagged_storage_path=str(tagged),
            status=UploadStatus.queued, genre="Trap",
            targets={"beatstars": {"status": "queued", "progress": 0}},
        )
        db.add(job)
        await db.commit()
        job_id, user_id, connection_id = job.id, user.id, connection.id

    # What a quit at this moment would leave for the next launch.
    stored_during_upload: list[str] = []

    async def snapshot() -> None:
        async with sm() as db:
            conn = await db.get(PlatformConnection, connection_id)
            session = json.loads(decrypt_token(conn.session_data_encrypted))
            stored_during_upload.append(session["refresh_token"])

    calls: list[str] = []
    transport = _transport(calls, on_file_put=snapshot)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))

    payload = UploadCreate(
        filename="beat.mp3", size_bytes=1, targets=["beatstars"], title="Midnight",
    )
    await jobs._process(job_id, user_id, payload)

    assert "REFRESH" in calls
    assert stored_during_upload and set(stored_during_upload) == {NEW_REFRESH}
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["beatstars"]["status"] == "done"
        conn = await db.get(PlatformConnection, connection_id)
        assert json.loads(decrypt_token(conn.session_data_encrypted))["refresh_token"] == NEW_REFRESH


async def test_connector_hands_over_the_rotated_session_before_uploading(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(bh, "_ASSET_POLL_INTERVAL_S", 0)
    calls: list[str] = []
    transport = _transport(calls)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"audio-bytes")
    conn = PlatformConnection(
        provider=PlatformProvider.beatstars, account_label="keswel",
        session_data_encrypted=encrypt_token(json.dumps(_expired_session())),
    )
    meta = BeatMetadata(
        title="t", tags=[], bpm=None, music_key=None, price_cents=None,
        tagged_path=tagged, genre="Trap",
    )

    async def save(session: dict) -> None:
        calls.append(f"SAVE:{session['refresh_token']}")

    await bh.upload(conn, file_path=tagged, meta=meta, session_cb=save)

    assert calls.index("REFRESH") < calls.index(f"SAVE:{NEW_REFRESH}") < calls.index("S3_PUT")
    assert calls.count(f"SAVE:{NEW_REFRESH}") == 1


async def test_no_refresh_means_no_save(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(bh, "_ASSET_POLL_INTERVAL_S", 0)
    calls: list[str] = []
    transport = _transport(calls)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"audio-bytes")
    fresh = {**_expired_session(), "access_token": _fake_jwt(), "expires_at": int(time.time()) + 3600}
    conn = PlatformConnection(
        provider=PlatformProvider.beatstars, account_label="keswel",
        session_data_encrypted=encrypt_token(json.dumps(fresh)),
    )
    meta = BeatMetadata(
        title="t", tags=[], bpm=None, music_key=None, price_cents=None,
        tagged_path=tagged, genre="Trap",
    )
    saved: list[dict] = []

    async def save(session: dict) -> None:
        saved.append(session)

    await bh.upload(conn, file_path=tagged, meta=meta, session_cb=save)

    assert "REFRESH" not in calls
    assert saved == []


async def test_a_failed_save_does_not_fail_the_upload(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(bh, "_ASSET_POLL_INTERVAL_S", 0)
    calls: list[str] = []
    transport = _transport(calls)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"audio-bytes")
    conn = PlatformConnection(
        provider=PlatformProvider.beatstars, account_label="keswel",
        session_data_encrypted=encrypt_token(json.dumps(_expired_session())),
    )
    meta = BeatMetadata(
        title="t", tags=[], bpm=None, music_key=None, price_cents=None,
        tagged_path=tagged, genre="Trap",
    )

    async def save(session: dict) -> None:
        raise RuntimeError("database is locked")

    handle = await bh.upload(conn, file_path=tagged, meta=meta, session_cb=save)

    # The end-of-upload hand-back still carries the new session.
    assert handle.session_data["refresh_token"] == NEW_REFRESH
