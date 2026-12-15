"""Retry re-runs only the platforms that failed.

Connectors are fakes that record calls; nothing touches a platform API.
"""

import pytest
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

    async def start_authorize(self, *, user_id):  # pragma: no cover
        raise NotImplementedError

    async def complete_authorize(self, *, code, state):  # pragma: no cover
        raise NotImplementedError

    async def disconnect(self, connection):  # pragma: no cover
        return None

    async def upload(self, connection, *, file_path, meta, progress_cb=None, session_cb=None):
        self.calls.append(meta.description)
        return UploadHandle(external_id="yt-1", public_url="https://youtu.be/yt-1")


@pytest.fixture
def sm(db_engine, monkeypatch):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    return sm


def _use(monkeypatch, connectors):
    monkeypatch.setattr(jobs, "get_connector", lambda provider: connectors[provider])


async def _seed(sm, targets, beat_statuses=None, **job_fields) -> tuple[int, int]:
    """A producer with BeatStars and YouTube connected, and one upload job."""
    async with sm() as db:
        user = User(email="p@example.com", handle="producer", password_hash="x")
        db.add(user)
        await db.flush()
        for provider in (PlatformProvider.beatstars, PlatformProvider.youtube):
            db.add(PlatformConnection(
                user_id=user.id, provider=provider, status=PlatformStatus.connected,
            ))
        if beat_statuses is not None:
            beat = Beat(user_id=user.id, title="beat", tags=[], plays=0,
                        platform_statuses=beat_statuses)
            db.add(beat)
            await db.flush()
            job_fields["beat_id"] = beat.id
        job = UploadJob(user_id=user.id, filename="beat.mp3", status=UploadStatus.queued,
                        targets=targets, **job_fields)
        db.add(job)
        await db.commit()
        return job.id, user.id


async def test_worker_skips_done_platforms_and_keeps_one_library_entry(
    sm, monkeypatch, tmp_path
):
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"x")
    # The state retry leaves behind: BeatStars done, YouTube queued again.
    job_id, user_id = await _seed(
        sm,
        {"beatstars": BS_DONE, "youtube": {"status": "queued", "progress": 0}},
        beat_statuses={"beatstars": "live", "youtube": "failed"},
        tagged_storage_path=str(tagged),
        description="Buy it: {beatstars_link}",
    )
    connectors = {PlatformProvider.beatstars: _Recorder(), PlatformProvider.youtube: _Recorder()}
    _use(monkeypatch, connectors)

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
        beat = await db.get(Beat, job.beat_id)
        assert beat.platform_statuses == {"beatstars": "live", "youtube": "live"}
    assert not tagged.exists()


class _Failing(_Recorder):
    async def upload(self, connection, *, file_path, meta, progress_cb=None, session_cb=None):
        raise RuntimeError("Daily upload limit reached")


async def test_files_are_kept_while_a_platform_still_needs_them(sm, monkeypatch, tmp_path):
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"x")
    artwork = tmp_path / "cover.png"
    artwork.write_bytes(b"x")
    job_id, user_id = await _seed(
        sm,
        {p: {"status": "queued", "progress": 0} for p in ("beatstars", "youtube")},
        tagged_storage_path=str(tagged),
        artwork_storage_path=str(artwork),
    )
    bs, yt = PlatformProvider.beatstars, PlatformProvider.youtube
    _use(monkeypatch, {bs: _Recorder(), yt: _Failing()})

    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))

    # YouTube failed, so a retry will need the MP3.
    assert tagged.exists()
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.tagged_storage_path == str(tagged)
        job.targets = {**job.targets, "youtube": {"status": "queued", "progress": 0}}
        await db.commit()

    # The retry succeeds: the MP3 goes, the cover art (shown in the list) stays.
    _use(monkeypatch, {bs: _Recorder(), yt: _Recorder()})
    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))
    assert not tagged.exists()
    assert artwork.exists()


# ─── #54: two retries at once start one worker; #59: no removing a running job ─


async def test_a_second_concurrent_retry_is_refused(client, db_session, db_engine, monkeypatch):
    from fastapi import HTTPException
    from sqlalchemy import update

    started = []
    monkeypatch.setattr(uploads_api, "start_job", lambda *args: started.append(args))
    user_id, _ = await _register(client)
    job = UploadJob(
        user_id=user_id, filename="beat.mp3", status=UploadStatus.done, progress=100,
        targets={"beatstars": BS_DONE, "youtube": YT_FAILED}, payload_json=PAYLOAD,
    )
    db_session.add(job)
    await db_session.commit()
    user = await db_session.get(User, user_id)

    # Another request claims the job after this one read it, so this one's copy
    # still says "done": only the conditional UPDATE can catch it.
    other = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with other() as s:
        await s.execute(
            update(UploadJob).where(UploadJob.id == job.id).values(status=UploadStatus.queued)
        )
        await s.commit()

    with pytest.raises(HTTPException) as err:
        await uploads_api.retry_upload(job.id, user, db_session)
    assert err.value.status_code == 409
    assert started == []


async def test_retry_refuses_a_queued_job(client, db_session, monkeypatch):
    monkeypatch.setattr(uploads_api, "start_job", lambda *args: None)
    user_id, headers = await _register(client)
    job = UploadJob(
        user_id=user_id, filename="beat.mp3", status=UploadStatus.queued,
        targets={"youtube": {"status": "queued", "progress": 0}}, payload_json=PAYLOAD,
    )
    db_session.add(job)
    await db_session.commit()

    res = await client.post(f"/api/uploads/{job.id}/retry", headers=headers)
    assert res.status_code == 409


async def test_a_bad_stored_payload_leaves_the_job_retryable(client, db_session, monkeypatch):
    monkeypatch.setattr(uploads_api, "start_job", lambda *args: None)
    user_id, headers = await _register(client)
    job = UploadJob(
        user_id=user_id, filename="beat.mp3", status=UploadStatus.failed,
        targets={"youtube": YT_FAILED}, payload_json={"filename": ""},  # invalid
    )
    db_session.add(job)
    await db_session.commit()

    res = await client.post(f"/api/uploads/{job.id}/retry", headers=headers)
    assert res.status_code == 500
    await db_session.refresh(job)
    assert job.status == UploadStatus.failed  # not left queued with no worker
    assert job.targets["youtube"] == YT_FAILED


async def test_retry_keeps_the_platform_draft(client, db_session, monkeypatch):
    monkeypatch.setattr(uploads_api, "start_job", lambda *args: None)
    user_id, headers = await _register(client)
    job = UploadJob(
        user_id=user_id, filename="beat.mp3", status=UploadStatus.failed,
        targets={"beatstars": {**YT_FAILED, "draft_id": "TK9"}}, payload_json=PAYLOAD,
    )
    db_session.add(job)
    await db_session.commit()

    res = await client.post(f"/api/uploads/{job.id}/retry", headers=headers)
    # Kept for the worker, never shown (YouTube's is a credential).
    assert res.json()["targets"]["beatstars"] == {"status": "queued", "progress": 0}
    await db_session.refresh(job)
    assert job.targets["beatstars"]["draft_id"] == "TK9"


@pytest.mark.parametrize("running", [UploadStatus.queued, UploadStatus.uploading])
async def test_a_running_job_cant_be_removed(client, db_session, running):
    user_id, headers = await _register(client)
    job = UploadJob(user_id=user_id, filename="beat.mp3", status=running, targets={})
    db_session.add(job)
    await db_session.commit()

    res = await client.delete(f"/api/uploads/{job.id}", headers=headers)
    assert res.status_code == 409
    assert await db_session.get(UploadJob, job.id) is not None


async def test_remove_survives_a_file_windows_wont_delete(client, db_session, monkeypatch):
    def locked(path):
        raise PermissionError(32, "The process cannot access the file")

    monkeypatch.setattr(uploads_api, "remove_upload", locked)
    user_id, headers = await _register(client)
    job = UploadJob(
        user_id=user_id, filename="beat.mp3", status=UploadStatus.done, targets={},
        tagged_storage_path="C:/storage/1/2/tagged/beat.mp3",
    )
    db_session.add(job)
    await db_session.commit()
    job_id = job.id

    res = await client.delete(f"/api/uploads/{job_id}", headers=headers)
    assert res.status_code == 204
    db_session.expunge_all()
    assert await db_session.get(UploadJob, job_id) is None
