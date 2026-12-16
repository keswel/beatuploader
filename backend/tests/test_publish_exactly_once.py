"""A beat is published exactly once, whatever goes wrong mid-upload.

The upload pipeline's worst bugs all ended in a second publish or a published
beat recorded as failed: two retries at once (#54), a draft made again on
Retry (#55), a failed write after publishing (#61), a cleanup error after a
finished upload (#58), a lost final answer or a quit (#106). Each has its own
test; this one breaks an upload at every step instead.

Each platform is a fake that keeps the connector contract (platforms/CLAUDE.md):
it reports its draft through `meta.draft_cb` the moment it exists, and finishes
`meta.draft_id` when Retry hands one back. The test fails or quits the upload
once at one step, recovers as the app does at startup, and retries until every
target is done. Nothing touches a platform API.
"""

import asyncio

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.beat import Beat
from app.models.platform import PlatformProvider
from app.models.upload import UploadJob
from app.models.user import User
from app.services import jobs
from app.services.platforms.base import UploadHandle
from tests.test_job_failures import BOTH, _Connector, _job, _payload

STEPS = ("draft_created", "draft_reported", "file_uploaded", "published")


class _Quit(asyncio.CancelledError):
    """The app closing mid-upload: nothing after it runs, so the job is left
    as the last commit had it."""


class _FakePlatform(_Connector):
    def __init__(self, provider):
        super().__init__(provider)
        self.drafts: dict[str, str] = {}  # id -> "created" | "published"
        self.publishes: list[str] = []
        self.fault: tuple[str, str] | None = None  # (step, "error" | "quit"), fires once

    def _step(self, name: str) -> None:
        if self.fault and self.fault[0] == name:
            mode, self.fault = self.fault[1], None
            if mode == "quit":
                raise _Quit()
            raise RuntimeError(f"{self.provider.value} broke at {name}")

    async def upload(self, connection, *, file_path, meta, progress_cb=None, session_cb=None):
        draft = getattr(meta, "draft_id", None)
        if draft not in self.drafts:
            draft = f"{self.provider.value}-draft-{len(self.drafts) + 1}"
            self.drafts[draft] = "created"
            self._step("draft_created")
            draft_cb = getattr(meta, "draft_cb", None)
            if draft_cb is not None:
                await draft_cb(draft)
            self._step("draft_reported")
        if self.drafts[draft] != "published":
            if progress_cb is not None:
                progress_cb(50, "Uploading")
            self._step("file_uploaded")
            self.drafts[draft] = "published"
            self.publishes.append(draft)
            self._step("published")
        # A finished draft is returned as it is, as YouTube's finished upload
        # session is: finishing it again publishes nothing new.
        return UploadHandle(external_id=draft, public_url=f"https://example.com/{draft}")


@pytest.fixture
def sm(db_engine, monkeypatch):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    return sm


@pytest.fixture
def platforms(monkeypatch):
    fakes = {PlatformProvider(p): _FakePlatform(PlatformProvider(p)) for p in BOTH}
    monkeypatch.setattr(jobs, "get_connector", lambda provider: fakes[provider])
    return fakes


async def _run(job_id, user_id) -> None:
    try:
        await jobs._run_job(job_id, user_id, _payload())
    except _Quit:
        pass


async def _retry(sm, job_id) -> None:
    from app.api import uploads as uploads_api

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        user = await db.get(User, job.user_id)
        await uploads_api.retry_upload(job_id, user, db)
    # Retry starts the job as a task; wait for it like the producer would.
    while jobs._in_flight:
        try:
            await asyncio.gather(*list(jobs._in_flight))
        except _Quit:
            pass


async def _targets(sm, job_id) -> dict:
    async with sm() as db:
        return (await db.get(UploadJob, job_id, populate_existing=True)).targets


@pytest.mark.parametrize("mode", ["error", "quit"])
@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("broken", BOTH)
async def test_a_beat_is_published_exactly_once(broken, step, mode, sm, platforms, tmp_path):
    platforms[PlatformProvider(broken)].fault = (step, mode)
    job_id, user_id = await _job(sm, tmp_path)

    await _run(job_id, user_id)
    assert platforms[PlatformProvider(broken)].fault is None, "the fault never fired"
    if mode == "quit":
        await jobs.recover_interrupted_jobs()

    # Whatever happened, the producer is never left with a target that's stuck
    # (no Retry) or one that claims to be live when it isn't.
    targets = await _targets(sm, job_id)
    for provider, target in targets.items():
        assert target["status"] in ("done", "failed"), (provider, target)
        if target["status"] == "done":
            assert target["external_id"] in platforms[PlatformProvider(provider)].publishes

    for _ in range(2):
        if all(t["status"] == "done" for t in (await _targets(sm, job_id)).values()):
            break
        await _retry(sm, job_id)

    targets = await _targets(sm, job_id)
    assert all(t["status"] == "done" for t in targets.values()), targets
    for provider, fake in platforms.items():
        assert len(fake.publishes) == 1, f"{provider.value} published {fake.publishes}"
        assert targets[provider.value]["external_id"] == fake.publishes[0]
        # #55: a draft Beatuploader was told about is finished, not made again.
        # Only one it never heard of (broken before draft_cb) can be orphaned.
        orphan_possible = provider.value == broken and step == "draft_created"
        assert len(fake.drafts) == (2 if orphan_possible else 1), (provider.value, fake.drafts)
    async with sm() as db:
        assert await db.scalar(select(func.count()).select_from(Beat)) == 1


async def test_two_retries_at_once_publish_once(sm, platforms, tmp_path):
    """#54: a double click on Retry started two workers."""
    platforms[PlatformProvider("youtube")].fault = ("file_uploaded", "error")
    job_id, user_id = await _job(sm, tmp_path)
    await _run(job_id, user_id)

    async def retry_once() -> int | None:
        """The refusal's status, or None if this retry ran. Any other error
        fails the test instead of passing as a refusal."""
        try:
            await _retry(sm, job_id)
        except HTTPException as exc:
            return exc.status_code
        return None

    results = await asyncio.gather(retry_once(), retry_once())
    assert sorted(results, key=str) == [409, None], results
    assert len(platforms[PlatformProvider("youtube")].publishes) == 1
