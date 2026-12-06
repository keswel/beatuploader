"""Retry re-runs only the platforms that failed.

Connectors are fakes that record calls; nothing touches a platform API.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import uploads as uploads_api
from app.models.beat import Beat
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User
from app.schemas.upload import UploadCreate
from app.services import jobs
from app.services.platforms.base import AuthMethod, PlatformConnector, UploadHandle

PAYLOAD = {
    "filename": "beat.mp3", "size_bytes": 1, "targets": ["beatstars", "youtube"],
    "title": "Midnight Drive",
}
BS_DONE = {
    "status": "done",
    "progress": 100,
    "external_id": "bs-1",
    "public_url": "https://www.beatstars.com/beat/bs-1",
}
YT_FAILED = {"status": "failed", "progress": 0, "error": "Daily upload limit reached"}


async def _register(client) -> tuple[int, dict]:
    res = await client.post(
        "/api/auth/register",
        json={"email": "p@example.com", "password": "Str0ng!Password", "handle": "producer"},
    )
    body = res.json()
    return body["user"]["id"], {"Authorization": f"Bearer {body['access_token']}"}


async def test_retry_resets_only_failed_platforms(client, db_session, monkeypatch):
    started = []
    monkeypatch.setattr(uploads_api, "start_job", lambda *args: started.append(args))
    user_id, headers = await _register(client)
    job = UploadJob(
        user_id=user_id, filename="beat.mp3", status=UploadStatus.done, progress=100,
        targets={"beatstars": BS_DONE, "youtube": YT_FAILED}, payload_json=PAYLOAD,
    )
    db_session.add(job)
    await db_session.commit()

    res = await client.post(f"/api/uploads/{job.id}/retry", headers=headers)

    assert res.status_code == 200
    body = res.json()
    assert body["targets"]["beatstars"] == BS_DONE  # kept, not re-uploaded
    assert body["targets"]["youtube"] == {"status": "queued", "progress": 0}
    assert body["status"] == "queued"
    assert body["progress"] == 50  # BeatStars still counts as finished
    assert body["title"] == "Midnight Drive"  # lets the page warn before a re-upload
    assert len(started) == 1


async def test_retry_refuses_when_nothing_failed(client, db_session, monkeypatch):
    monkeypatch.setattr(uploads_api, "start_job", lambda *args: None)
    user_id, headers = await _register(client)
    job = UploadJob(
        user_id=user_id, filename="beat.mp3", status=UploadStatus.done, progress=100,
        targets={"beatstars": BS_DONE}, payload_json=PAYLOAD,
    )
    db_session.add(job)
    await db_session.commit()

    res = await client.post(f"/api/uploads/{job.id}/retry", headers=headers)

    assert res.status_code == 409


class _Recorder(PlatformConnector):
    method = AuthMethod.oauth
    display_name = "test"

    def __init__(self):
        self.calls: list[str | None] = []

    async def start_authorize(self, *, user_id, redirect_uri):  # pragma: no cover
        raise NotImplementedError

    async def complete_authorize(self, *, code, state, redirect_uri):  # pragma: no cover
        raise NotImplementedError

    async def disconnect(self, connection):  # pragma: no cover
        return None

    async def poll(self, connection, handle):  # pragma: no cover
        raise NotImplementedError

    async def upload(self, connection, *, file_path, meta, progress_cb=None):
        self.calls.append(meta.description)
        return UploadHandle(external_id="yt-1", public_url="https://youtu.be/yt-1")


async def test_worker_skips_done_platforms_and_keeps_one_library_entry(
    db_engine, monkeypatch, tmp_path
):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"x")

    async with sm() as db:
        user = User(email="p@example.com", handle="producer", password_hash="x")
        db.add(user)
        await db.flush()
        for provider in (PlatformProvider.beatstars, PlatformProvider.youtube):
            db.add(PlatformConnection(
                user_id=user.id, provider=provider, status=PlatformStatus.connected,
            ))
        beat = Beat(user_id=user.id, title="beat", tags=[], plays=0,
                    platform_statuses={"beatstars": "live", "youtube": "failed"})
        db.add(beat)
        await db.flush()
        # The state retry leaves behind: BeatStars done, YouTube queued again.
        job = UploadJob(
            user_id=user.id, filename="beat.mp3", tagged_storage_path=str(tagged),
            status=UploadStatus.queued, beat_id=beat.id,
            description="Buy it: {beatstars_link}",
            targets={"beatstars": BS_DONE, "youtube": {"status": "queued", "progress": 0}},
        )
        db.add(job)
        await db.commit()
        job_id, user_id, beat_id = job.id, user.id, beat.id

    connectors = {PlatformProvider.beatstars: _Recorder(), PlatformProvider.youtube: _Recorder()}
    monkeypatch.setattr(jobs, "get_connector", lambda provider: connectors[provider])
    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))

    assert connectors[PlatformProvider.beatstars].calls == []
    # YouTube still gets the BeatStars link from the first run.
    assert connectors[PlatformProvider.youtube].calls == [
        "Buy it: https://www.beatstars.com/beat/bs-1"
    ]
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.status == UploadStatus.done
        assert job.targets["beatstars"] == BS_DONE
        assert job.targets["youtube"]["status"] == "done"
        assert await db.scalar(select(func.count()).select_from(Beat)) == 1
        # Every platform has it now, so the stored copy is gone.
        assert job.tagged_storage_path is None
        beat = await db.get(Beat, beat_id)
        assert beat.platform_statuses == {"beatstars": "live", "youtube": "live"}
    assert not tagged.exists()


class _Failing(_Recorder):
    async def upload(self, connection, *, file_path, meta, progress_cb=None):
        raise RuntimeError("Daily upload limit reached")


async def test_files_are_kept_while_a_platform_still_needs_them(
    db_engine, monkeypatch, tmp_path
):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"x")
    artwork = tmp_path / "cover.png"
    artwork.write_bytes(b"x")

    async with sm() as db:
        user = User(email="p@example.com", handle="producer", password_hash="x")
        db.add(user)
        await db.flush()
        for provider in (PlatformProvider.beatstars, PlatformProvider.youtube):
            db.add(PlatformConnection(
                user_id=user.id, provider=provider, status=PlatformStatus.connected,
            ))
        job = UploadJob(
            user_id=user.id, filename="beat.mp3", tagged_storage_path=str(tagged),
            artwork_storage_path=str(artwork), status=UploadStatus.queued,
            targets={p: {"status": "queued", "progress": 0} for p in ("beatstars", "youtube")},
        )
        db.add(job)
        await db.commit()
        job_id, user_id = job.id, user.id

    connectors = {PlatformProvider.beatstars: _Recorder(), PlatformProvider.youtube: _Failing()}
    monkeypatch.setattr(jobs, "get_connector", lambda provider: connectors[provider])
    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))

    # YouTube failed, so a retry will need the MP3.
    assert tagged.exists()
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.tagged_storage_path == str(tagged)

    # The retry succeeds: the MP3 goes, the cover art (shown in the list) stays.
    connectors[PlatformProvider.youtube] = _Recorder()
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        job.targets = {**job.targets, "youtube": {"status": "queued", "progress": 0}}
        await db.commit()
    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))
    assert not tagged.exists()
    assert artwork.exists()
