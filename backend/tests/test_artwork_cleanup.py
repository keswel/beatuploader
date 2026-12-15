"""#116: a fully finished upload's cover art is cleared after MAX_AGE_DAYS;
anything a Retry may still need is kept."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import main as app_main
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User
from app.services import artwork_cleanup

DONE = {"beatstars": {"status": "done"}, "youtube": {"status": "done"}}
OLD = artwork_cleanup.MAX_AGE_DAYS + 1


@pytest.fixture
def sm(db_engine, monkeypatch):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(artwork_cleanup, "AsyncSessionLocal", sm)
    return sm


async def _job(sm, tmp_path, *, age_days, targets=DONE, status=UploadStatus.done):
    async with sm() as db:
        user = await db.get(User, 1)
        if user is None:
            user = User(email="p@example.com", handle="producer", password_hash="x")
            db.add(user)
            await db.flush()
        job = UploadJob(
            user_id=user.id, filename="beat.mp3", status=status,
            targets=targets, payload_json={},
        )
        db.add(job)
        await db.flush()
        art = tmp_path / str(job.id) / "artwork" / "cover.png"
        art.parent.mkdir(parents=True)
        art.write_bytes(b"png")
        job.artwork_storage_path = str(art)
        await db.commit()
        # Set after the insert: onupdate would overwrite it otherwise.
        await db.execute(
            update(UploadJob).where(UploadJob.id == job.id)
            .values(updated_at=datetime.now(UTC) - timedelta(days=age_days))
        )
        await db.commit()
        return job.id, art


async def _art_path(sm, job_id):
    async with sm() as db:
        return (await db.get(UploadJob, job_id)).artwork_storage_path


async def test_clears_art_of_an_old_fully_done_job(sm, tmp_path) -> None:
    job_id, art = await _job(sm, tmp_path, age_days=OLD)

    await artwork_cleanup.clear_old_artwork()

    assert not art.exists()
    assert not art.parent.exists()  # the empty role and job folders go too
    assert await _art_path(sm, job_id) is None


async def test_keeps_art_of_a_recent_job(sm, tmp_path) -> None:
    job_id, art = await _job(sm, tmp_path, age_days=artwork_cleanup.MAX_AGE_DAYS - 1)

    await artwork_cleanup.clear_old_artwork()

    assert art.exists()
    assert await _art_path(sm, job_id) == str(art)


@pytest.mark.parametrize(
    ("status", "targets"),
    [
        # Partial success: status done, but Retry still needs the art.
        (UploadStatus.done, {"beatstars": {"status": "done"}, "youtube": {"status": "failed"}}),
        (UploadStatus.failed, {"beatstars": {"status": "failed"}}),
        (UploadStatus.uploading, {"beatstars": {"status": "done"}, "youtube": {"status": "uploading"}}),
        (UploadStatus.queued, {"beatstars": {"status": "queued"}}),
        (UploadStatus.done, {}),
    ],
)
async def test_keeps_art_of_an_old_job_not_every_platform_finished(
    sm, tmp_path, status, targets
) -> None:
    job_id, art = await _job(sm, tmp_path, age_days=OLD, targets=targets, status=status)

    await artwork_cleanup.clear_old_artwork()

    assert art.exists()
    assert await _art_path(sm, job_id) == str(art)


async def test_a_file_that_wont_delete_keeps_its_path(sm, tmp_path, monkeypatch) -> None:
    locked_id, locked = await _job(sm, tmp_path, age_days=OLD)
    other_id, other = await _job(sm, tmp_path, age_days=OLD)

    real_remove = artwork_cleanup.remove_upload

    def remove(path):
        if path == str(locked):
            raise PermissionError("in use")
        real_remove(path)

    monkeypatch.setattr(artwork_cleanup, "remove_upload", remove)

    await artwork_cleanup.clear_old_artwork()

    assert await _art_path(sm, locked_id) == str(locked)  # tried again next start
    assert not other.exists()
    assert await _art_path(sm, other_id) is None


async def test_a_file_already_gone_clears_the_path(sm, tmp_path) -> None:
    job_id, art = await _job(sm, tmp_path, age_days=OLD)
    art.unlink()

    await artwork_cleanup.clear_old_artwork()

    assert await _art_path(sm, job_id) is None


async def test_startup_clears_old_artwork(monkeypatch) -> None:
    calls = []

    async def fake_clear():
        calls.append("clear")

    async def fake_recover():
        pass

    monkeypatch.setattr(app_main, "clear_old_artwork", fake_clear)
    monkeypatch.setattr(app_main, "recover_interrupted_jobs", fake_recover)
    monkeypatch.setattr(app_main.settings, "run_migrations_on_boot", False)
    monkeypatch.setattr(app_main, "prune_diagnostics", lambda: None)

    async with app_main.lifespan(app_main.app):
        pass

    assert calls == ["clear"]
