import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User
from app.schemas.upload import UploadCreate
from app.services import jobs
from app.services.jobs import _overall_progress
from app.services.platforms.base import (
    AuthMethod,
    PlatformConnector,
    UploadHandle,
    human_size,
)


def test_human_size_matches_frontend_format_bytes():
    assert human_size(512) == "512 B"
    assert human_size(3 * 1024 * 1024) == "3 MB"
    assert human_size(341_100_000) == "325.3 MB"
    assert human_size(2 * 1024**3) == "2 GB"


def test_overall_progress_spans_every_target():
    # BeatStars finished, YouTube halfway: the job is 75%, not YouTube's 50%.
    assert _overall_progress({
        "beatstars": {"status": "done", "progress": 100},
        "youtube": {"status": "uploading", "progress": 50},
    }) == 75
    # A failed target is finished too; it shouldn't hold the bar back.
    assert _overall_progress({
        "beatstars": {"status": "failed", "progress": 0},
        "youtube": {"status": "queued", "progress": 0},
    }) == 50
    assert _overall_progress({}) == 0


class _ReportingConnector(PlatformConnector):
    """Reports progress like a real connector, then records what the polling
    UI would read from the database at that moment."""

    method = AuthMethod.oauth
    display_name = "test"

    def __init__(self, provider, sm, job_id):
        self.provider, self.sm, self.job_id = provider, sm, job_id
        self.seen: dict | None = None
        self.description: str | None = None

    async def start_authorize(self, *, user_id, redirect_uri):  # pragma: no cover
        raise NotImplementedError

    async def complete_authorize(self, *, code, state, redirect_uri):  # pragma: no cover
        raise NotImplementedError

    async def disconnect(self, connection):  # pragma: no cover
        return None

    async def poll(self, connection, handle):  # pragma: no cover
        raise NotImplementedError

    async def upload(self, connection, *, file_path, meta, progress_cb=None, session_cb=None):
        self.description = meta.description
        progress_cb(10, "Uploading stems (3 MB)")
        progress_cb(40)  # no detail: the previous line stays
        await asyncio.sleep(0.05)  # let the scheduled commits land
        async with self.sm() as db:
            job = await db.get(UploadJob, self.job_id)
            self.seen = {"targets": dict(job.targets), "progress": job.progress}
        return UploadHandle(external_id="x")


async def test_progress_detail_reaches_the_job_row(db_engine, monkeypatch, tmp_path):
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
        job = UploadJob(
            user_id=user.id, filename="beat.mp3", tagged_storage_path=str(tagged),
            status=UploadStatus.queued,
            targets={p: {"status": "queued", "progress": 0} for p in ("beatstars", "youtube")},
        )
        db.add(job)
        await db.commit()
        job_id, user_id = job.id, user.id

    connectors = {
        p: _ReportingConnector(p, sm, job_id)
        for p in (PlatformProvider.beatstars, PlatformProvider.youtube)
    }
    monkeypatch.setattr(jobs, "get_connector", lambda provider: connectors[provider])
    payload = UploadCreate(filename="beat.mp3", size_bytes=1, targets=["beatstars", "youtube"])
    await jobs._process(job_id, user_id, payload)

    # Mid-BeatStars: its status line and percentage are stored, YouTube waits,
    # and the job bar counts both targets.
    bs = connectors[PlatformProvider.beatstars].seen
    assert bs["targets"]["beatstars"] == {
        "status": "uploading", "progress": 40, "detail": "Uploading stems (3 MB)",
    }
    assert bs["targets"]["youtube"]["status"] == "queued"
    assert bs["progress"] == 20
    # Mid-YouTube: BeatStars is done and the bar didn't restart from 0.
    yt = connectors[PlatformProvider.youtube].seen
    assert yt["targets"]["beatstars"]["status"] == "done"
    assert yt["progress"] == 70

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.status == UploadStatus.done and job.progress == 100
        assert "detail" not in job.targets["beatstars"]  # cleared once finished


async def test_only_youtube_gets_the_youtube_description(db_engine, monkeypatch, tmp_path):
    """The Upload page's description is for YouTube. BeatStars published it as
    its own track description before."""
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
        job = UploadJob(
            user_id=user.id, filename="beat.mp3", tagged_storage_path=str(tagged),
            status=UploadStatus.queued, description="nothing too crazy for today",
            targets={p: {"status": "queued", "progress": 0} for p in ("beatstars", "youtube")},
        )
        db.add(job)
        await db.commit()
        job_id, user_id = job.id, user.id

    connectors = {
        p: _ReportingConnector(p, sm, job_id)
        for p in (PlatformProvider.beatstars, PlatformProvider.youtube)
    }
    monkeypatch.setattr(jobs, "get_connector", lambda provider: connectors[provider])
    payload = UploadCreate(filename="beat.mp3", size_bytes=1, targets=["beatstars", "youtube"])
    await jobs._process(job_id, user_id, payload)

    assert connectors[PlatformProvider.beatstars].description is None
    assert connectors[PlatformProvider.youtube].description == "nothing too crazy for today"


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        # The Upload page fills in the template, so what's sent is final,
        # even when the producer emptied the field.
        ("Prod. by me {title}", "Prod. by me Midnight"),
        ("", None),
        # Nothing sent (a job from before the page filled the field in): the
        # template still applies.
        (None, "My template for Midnight"),
    ],
)
async def test_youtube_description_is_what_the_upload_sent(
    db_engine, monkeypatch, tmp_path, sent, expected
):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"x")

    async with sm() as db:
        user = User(
            email="p@example.com", handle="producer", password_hash="x",
            youtube_description_template="My template for {title}",
        )
        db.add(user)
        await db.flush()
        db.add(PlatformConnection(
            user_id=user.id, provider=PlatformProvider.youtube,
            status=PlatformStatus.connected,
        ))
        job = UploadJob(
            user_id=user.id, filename="beat.mp3", tagged_storage_path=str(tagged),
            status=UploadStatus.queued, description=sent,
            targets={"youtube": {"status": "queued", "progress": 0}},
        )
        db.add(job)
        await db.commit()
        job_id, user_id = job.id, user.id

    connector = _ReportingConnector(PlatformProvider.youtube, sm, job_id)
    monkeypatch.setattr(jobs, "get_connector", lambda provider: connector)
    payload = UploadCreate(
        filename="beat.mp3", size_bytes=1, targets=["youtube"], title="Midnight",
    )
    await jobs._process(job_id, user_id, payload)

    assert connector.description == expected
