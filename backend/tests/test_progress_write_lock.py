"""#61: a progress write that hit SQLite's "database is locked" left the job's
own session needing a rollback, so the final commit failed and a published
beat was recorded as failed (and Retry published it again).

This runs on a file database, where a second connection really can hold the
lock; the shared in-memory test DB can't."""

import asyncio
import logging
import sqlite3
import time

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base
from app.models.platform import PlatformProvider
from app.models.upload import UploadJob, UploadStatus
from app.services import jobs
from app.services.platforms.base import UploadHandle
from tests.test_job_failures import BOTH, _Connector, _job, _payload


@pytest.fixture
def connectors(monkeypatch):
    fakes = {PlatformProvider(p): _Connector(PlatformProvider(p)) for p in BOTH}
    monkeypatch.setattr(jobs, "get_connector", lambda provider: fakes[provider])
    return fakes


@pytest_asyncio.fixture
async def file_db(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    # A short busy timeout: a locked write fails in a moment, as it would after
    # SQLite's wait ran out in the app.
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{path.as_posix()}", connect_args={"timeout": 0.2}
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    try:
        yield path, sm
    finally:
        await engine.dispose()


def _progress_write_failed(caplog) -> bool:
    return any(
        r.name == "app.services.jobs"
        and r.levelno >= logging.ERROR
        and "progress" in r.getMessage()
        for r in caplog.records
    )


async def test_a_locked_database_during_progress_doesnt_fail_a_published_upload(
    file_db, connectors, tmp_path, caplog
) -> None:
    path, sm = file_db

    async def upload(connection, *, file_path, meta, progress_cb=None, session_cb=None):
        # Another writer holds the database until a progress write has hit the
        # lock and given up; a guessed wait could end before any write tried.
        other = sqlite3.connect(path, timeout=5)
        other.execute("BEGIN EXCLUSIVE")
        try:
            progress_cb(10, "step 10")
            deadline = time.monotonic() + 10
            while not _progress_write_failed(caplog):
                assert time.monotonic() < deadline, "no progress write hit the lock"
                await asyncio.sleep(0.05)
            progress_cb(90, "step 90")
        finally:
            other.rollback()
            other.close()
        return UploadHandle(external_id="yt-1", public_url="https://youtu.be/1")

    connectors[PlatformProvider.youtube].upload = upload
    job_id, user_id = await _job(sm, tmp_path)

    await jobs._run_job(job_id, user_id, _payload())

    assert _progress_write_failed(caplog), "the lock was never exercised"
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["youtube"]["status"] == "done"
        assert job.status == UploadStatus.done
        assert job.beat_id is not None
