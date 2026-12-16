"""Upload jobs must always end in a state the producer can act on.

#46: a YouTube description with a stray brace crashed the job after BeatStars
had already published.
#47: a job cut off by quitting or an update stayed "uploading" forever and
could never be retried.
#48: an unexpected error left targets "uploading"/"queued", so the Upload list
showed no Retry.

Connectors are fakes that record calls; nothing touches a platform API.
"""

import asyncio

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import main as app_main
from app.api import uploads as uploads_api
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User
from app.schemas.upload import UploadCreate
from app.services import jobs
from app.services.platforms.base import AuthMethod, PlatformConnector, UploadHandle

BOTH = ("beatstars", "youtube")


class _Connector(PlatformConnector):
    method = AuthMethod.oauth
    display_name = "test"

    def __init__(self, provider):
        self.provider = provider
        self.descriptions: list[str | None] = []

    async def start_authorize(self, *, user_id):  # pragma: no cover
        raise NotImplementedError

    async def complete_authorize(self, *, code, state):  # pragma: no cover
        raise NotImplementedError

    async def disconnect(self, connection):  # pragma: no cover
        return None

    async def upload(self, connection, *, file_path, meta, progress_cb=None, session_cb=None):
        self.descriptions.append(meta.description)
        return UploadHandle(
            external_id=f"{self.provider.value}-1",
            public_url=f"https://example.com/{self.provider.value}",
        )


@pytest.fixture
def sm(db_engine, monkeypatch):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    return sm


@pytest.fixture
def connectors(monkeypatch):
    fakes = {PlatformProvider(p): _Connector(PlatformProvider(p)) for p in BOTH}
    monkeypatch.setattr(jobs, "get_connector", lambda provider: fakes[provider])
    return fakes


async def _job(sm, tmp_path, *, description=None, status=UploadStatus.queued, targets=None):
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"x")
    async with sm() as db:
        user = User(email="p@example.com", handle="producer", password_hash="x")
        db.add(user)
        await db.flush()
        for p in BOTH:
            db.add(PlatformConnection(
                user_id=user.id, provider=PlatformProvider(p), status=PlatformStatus.connected,
            ))
        job = UploadJob(
            user_id=user.id, filename="beat.mp3", tagged_storage_path=str(tagged),
            status=status, description=description,
            targets=targets or {p: {"status": "queued", "progress": 0} for p in BOTH},
            payload_json={"filename": "beat.mp3", "size_bytes": 1, "targets": list(BOTH)},
        )
        db.add(job)
        await db.commit()
        return job.id, user.id


def _payload(title="Midnight"):
    return UploadCreate(filename="beat.mp3", size_bytes=1, targets=list(BOTH), title=title)


# ─── #46: braces in the description ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("template", "rendered"),
    [
        ("Prod by me :}", "Prod by me :}"),
        ("{}", "{}"),
        ("{0} and {title:x}", "{0} and {title:x}"),
        ('{"a":1}', '{"a":1}'),
        ("{unknown} stays", "{unknown} stays"),
        (
            "{title} {bpm} {key} {tags} {beatstars_link}",
            "Midnight 140 F min dark, trap https://bs.example/1",
        ),
    ],
)
def test_description_only_replaces_known_placeholders(template, rendered) -> None:
    meta = jobs.BeatMetadata(
        title="Midnight", tags=["dark", "trap"], bpm=140, music_key="F min", price_cents=None,
    )
    assert jobs._render_description(
        template, meta=meta, beatstars_url="https://bs.example/1"
    ) == rendered


async def test_brace_in_description_does_not_crash_after_beatstars(
    sm, connectors, tmp_path
) -> None:
    job_id, user_id = await _job(sm, tmp_path, description="Prod by me :}")

    await jobs._run_job(job_id, user_id, _payload())

    assert connectors[PlatformProvider.youtube].descriptions == ["Prod by me :}"]
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.status == UploadStatus.done
        assert {p: t["status"] for p, t in job.targets.items()} == {
            "beatstars": "done", "youtube": "done",
        }
        assert job.beat_id is not None  # the beat shows in Library


# ─── #48: unexpected errors leave every target finished ─────────────────────


async def test_unexpected_error_fails_unfinished_targets(
    sm, connectors, tmp_path, monkeypatch
) -> None:
    # Any bug outside a connector's own try: here, once YouTube is marked
    # "uploading" and BeatStars has already published.
    def boom(*args, **kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(jobs, "_render_description", boom)
    job_id, user_id = await _job(sm, tmp_path, description="desc")

    await jobs._run_job(job_id, user_id, _payload())

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        # BeatStars has the beat, so the job is a partial success the Upload
        # list offers to retry, and only YouTube is retried.
        assert job.targets["beatstars"]["status"] == "done"
        assert job.targets["youtube"]["status"] == "failed"
        assert job.targets["youtube"]["error"]
        assert "unexpected" not in job.targets["youtube"]["error"]  # no exception text
        assert job.status == UploadStatus.done


async def test_unexpected_error_before_any_upload_fails_the_job(
    sm, connectors, tmp_path, monkeypatch
) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(jobs, "_target_sort_key", boom)
    job_id, user_id = await _job(sm, tmp_path)

    await jobs._run_job(job_id, user_id, _payload())

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.status == UploadStatus.failed
        assert {t["status"] for t in job.targets.values()} == {"failed"}


# ─── #47: jobs cut off by quitting or an update ─────────────────────────────


async def test_interrupted_job_can_be_retried_after_restart(
    sm, tmp_path, monkeypatch
) -> None:
    started = []
    monkeypatch.setattr(uploads_api, "start_job", lambda *args: started.append(args))
    # What a quit mid-YouTube leaves behind: BeatStars done, YouTube stuck.
    job_id, user_id = await _job(
        sm, tmp_path, status=UploadStatus.uploading,
        targets={
            "beatstars": {"status": "done", "progress": 100, "external_id": "bs-1"},
            "youtube": {"status": "uploading", "progress": 40, "detail": "Uploading video"},
        },
    )

    # No worker is running it any more, yet Retry refuses: this is the stuck
    # state the producer sees after a restart.
    async with sm() as db:
        user = await db.get(User, user_id)
        with pytest.raises(HTTPException) as refused:
            await uploads_api.retry_upload(job_id, user, db)
        assert refused.value.status_code == 409

    await jobs.recover_interrupted_jobs()

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.status == UploadStatus.done  # partial: BeatStars has it
        assert job.targets["beatstars"]["status"] == "done"
        yt = job.targets["youtube"]
        assert yt["status"] == "failed"
        assert "closed" in yt["error"]
        assert "detail" not in yt

        user = await db.get(User, user_id)
        retried = await uploads_api.retry_upload(job_id, user, db)
    assert retried.targets["youtube"] == {"status": "queued", "progress": 0}
    assert retried.targets["beatstars"]["status"] == "done"  # not published twice
    assert len(started) == 1


async def test_interrupted_job_with_nothing_done_is_failed(sm, tmp_path) -> None:
    job_id, _ = await _job(sm, tmp_path, status=UploadStatus.queued)

    await jobs.recover_interrupted_jobs()

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.status == UploadStatus.failed
        assert {t["status"] for t in job.targets.values()} == {"failed"}


async def test_recovery_leaves_finished_jobs_alone(sm, tmp_path) -> None:
    done = {p: {"status": "done", "progress": 100} for p in BOTH}
    job_id, _ = await _job(sm, tmp_path, status=UploadStatus.done, targets=done)

    await jobs.recover_interrupted_jobs()

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.status == UploadStatus.done
        assert job.targets == done


async def test_startup_recovers_interrupted_jobs(monkeypatch) -> None:
    calls = []

    async def fake_recover():
        calls.append("recover")

    monkeypatch.setattr(app_main, "recover_interrupted_jobs", fake_recover)
    monkeypatch.setattr(app_main.settings, "run_migrations_on_boot", False)
    monkeypatch.setattr(app_main, "prune_diagnostics", lambda: None)

    async def fake_clear():
        pass

    monkeypatch.setattr(app_main, "clear_old_artwork", fake_clear)

    async with app_main.lifespan(app_main.app):
        pass

    assert calls == ["recover"]


async def test_job_without_files_fails_its_unfinished_targets(sm, connectors, tmp_path) -> None:
    # A retry of a job whose stored audio is gone (or a video-only upload):
    # BeatStars already has it, YouTube was reset to queued by the retry.
    job_id, user_id = await _job(
        sm, tmp_path, status=UploadStatus.queued,
        targets={
            "beatstars": {"status": "done", "progress": 100, "external_id": "bs-1"},
            "youtube": {"status": "queued", "progress": 0},
        },
    )
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        job.tagged_storage_path = None
        await db.commit()

    await jobs._run_job(job_id, user_id, _payload())

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["beatstars"]["status"] == "done"
        assert job.targets["youtube"]["status"] == "failed"
        assert "No audio files" in job.targets["youtube"]["error"]
        assert job.status == UploadStatus.done  # partial: BeatStars has it, so Retry shows
    assert connectors[PlatformProvider.youtube].descriptions == []


# ─── Failed targets show producer-facing text, never raw exception text ─────


@pytest.mark.parametrize(
    ("exc", "shown"),
    [
        (RuntimeError("BeatStars requires a genre — pick one on the upload form."),
         "BeatStars requires a genre — pick one on the upload form."),
        (OSError(r"[Errno 2] No such file: C:\Users\me\secret\beat.wav"), jobs._CRASHED),
        (ValueError("Expecting value: line 1 column 1 (char 0)"), jobs._CRASHED),
        (NotImplementedError("internal endpoint name"), jobs._CRASHED),
    ],
)
async def test_failed_target_shows_only_producer_messages(
    sm, connectors, tmp_path, exc, shown
) -> None:
    async def fail(*args, **kwargs):
        raise exc

    connectors[PlatformProvider.youtube].upload = fail
    job_id, user_id = await _job(sm, tmp_path)

    await jobs._run_job(job_id, user_id, _payload())

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["beatstars"]["status"] == "done"
        assert job.targets["youtube"] == {"status": "failed", "progress": 0, "error": shown}


async def test_target_without_a_connector_fails_alone(
    sm, connectors, tmp_path, monkeypatch
) -> None:
    def get_connector(provider):
        if provider not in connectors:
            raise ValueError(f"No connector registered for provider: {provider}")
        return connectors[provider]

    monkeypatch.setattr(jobs, "get_connector", get_connector)
    job_id, user_id = await _job(
        sm, tmp_path,
        targets={p: {"status": "queued", "progress": 0} for p in (*BOTH, "spotify")},
    )

    await jobs._run_job(job_id, user_id, _payload())

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["spotify"] == {
            "status": "failed", "progress": 0, "error": jobs._UNSUPPORTED,
        }
        assert job.targets["beatstars"]["status"] == "done"
        assert job.targets["youtube"]["status"] == "done"


@pytest.mark.parametrize(
    "extra",
    [
        {"title": "x" * 61},  # BeatStars' 60
        {"tags": ["x" * 501]},
        {"tags": ["t"] * 251},
        {"tags": ["x" * 250, "y" * 250]},  # 500 + the comma: over YouTube's 500
        {"tags": ["a" * 249 + " " + "b" * 249]},  # 499, but YouTube quotes a spaced tag: 501
        {"description": "é" * 2501},  # 2501 chars but 5002 bytes
        {"description": "<" * 1667},  # YouTube's look-alike swap is 3 bytes each
    ],
)
def test_upload_rejects_what_a_platform_would_cut_or_refuse(extra) -> None:
    with pytest.raises(ValueError):
        UploadCreate(filename="beat.mp3", size_bytes=1, targets=list(BOTH), **extra)


def test_upload_accepts_the_platform_limits_exactly() -> None:
    UploadCreate(
        filename="beat.mp3", size_bytes=1, targets=list(BOTH),
        title="x" * 60,
        tags=["x" * 249, "y" * 250],  # 249 + comma + 250 = 500
        description="é" * 2500,  # 5000 bytes
    )


def _with_description(description: str, **extra) -> UploadCreate:
    return UploadCreate(
        filename="beat.mp3", size_bytes=1, targets=extra.pop("targets", list(BOTH)),
        description=description, **extra,
    )


def test_the_description_is_checked_with_its_placeholders_filled() -> None:
    # 4990 as typed, but {tags} fills as "trap, dark, 808" (15): 5005.
    with pytest.raises(ValueError, match="Shorten it by about 5"):
        _with_description("x" * 4990 + "{tags}", tags=["trap", "dark", "808"])
    _with_description("x" * 4985 + "{tags}", tags=["trap", "dark", "808"])  # exactly 5000


def test_room_is_kept_for_the_beatstars_link() -> None:
    text = "x" * (5000 - 128) + "{beatstars_link}"
    _with_description(text)  # the 128 kept for the link fits exactly
    with pytest.raises(ValueError, match=r"by about 1 character\."):
        _with_description("x" + text)
    # Without BeatStars the link fills with nothing, so there's no need for room.
    _with_description("x" * 4984 + "{beatstars_link}", targets=[PlatformProvider.youtube])


def test_the_saved_template_isnt_checked_here() -> None:
    # None means the producer's template, filled in by the job; YouTube's trim
    # still applies to it.
    assert _with_description(None).description is None


def test_a_stored_payload_still_retries_under_the_old_limits() -> None:
    # Jobs saved before the platform limits keep working with Retry; the
    # connectors still trim them to fit.
    old = {
        "filename": "beat.mp3", "size_bytes": 1, "targets": list(BOTH),
        "title": "x" * 200, "tags": ["x" * 100] * 10,
    }
    with pytest.raises(ValueError):
        UploadCreate.model_validate(old)
    assert UploadCreate.model_validate(old, context={"stored": True}).title == "x" * 200


def test_a_too_long_title_says_why() -> None:
    with pytest.raises(ValueError) as exc:
        UploadCreate(filename="beat.mp3", size_bytes=1, targets=list(BOTH), title="x" * 72)
    assert "72 characters; BeatStars allows 60" in str(exc.value)


# ─── #61 / #55: a published beat is never recorded as failed ────────────────


def _failing_update_for(model, monkeypatch):
    """Make every mid-upload write to ``model`` fail, as SQLite's "database is
    locked" would; other UPDATEs still work."""
    real = jobs.update

    def update(table):
        if table is model:
            raise RuntimeError("database is locked")
        return real(table)

    monkeypatch.setattr(jobs, "update", update)


async def test_a_failed_progress_write_doesnt_fail_a_published_upload(
    sm, connectors, tmp_path, monkeypatch
) -> None:
    async def upload(connection, *, file_path, meta, progress_cb=None, session_cb=None):
        for pct in (10, 50, 90):
            progress_cb(pct, f"step {pct}")
        await asyncio.sleep(0)
        return UploadHandle(external_id="yt-1", public_url="https://youtu.be/1")

    connectors[PlatformProvider.youtube].upload = upload
    # A progress write failing outright. (The original bug, a SQLite lock that
    # left the job's own session needing a rollback, can't be reproduced on the
    # in-memory test DB; progress no longer uses that session at all.)
    _failing_update_for(UploadJob, monkeypatch)
    job_id, user_id = await _job(sm, tmp_path)

    await jobs._run_job(job_id, user_id, _payload())

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["youtube"]["status"] == "done"
        assert job.status == UploadStatus.done
        assert job.beat_id is not None


async def test_a_failed_session_save_doesnt_fail_a_published_upload(
    sm, connectors, tmp_path, monkeypatch
) -> None:
    async def upload(connection, *, file_path, meta, progress_cb=None, session_cb=None):
        return UploadHandle(
            external_id="bs-1", public_url="https://bs/1", session_data={"refresh_token": "new"}
        )

    def broken_encrypt(value):
        raise RuntimeError("database is locked")

    connectors[PlatformProvider.beatstars].upload = upload
    # Saving the rotated session fails (both the old and new code encrypt it first).
    monkeypatch.setattr("app.security.encrypt_token", broken_encrypt)
    job_id, user_id = await _job(sm, tmp_path)

    await jobs._run_job(job_id, user_id, _payload())

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["beatstars"]["status"] == "done"


async def test_a_draft_is_saved_at_once_and_reused_by_the_next_run(
    sm, connectors, tmp_path
) -> None:
    seen: list[str | None] = []

    async def upload(connection, *, file_path, meta, progress_cb=None, session_cb=None):
        seen.append(meta.draft_id)
        if meta.draft_id is None:
            await meta.draft_cb("TK9")
            # Saved before the upload goes on: a quit here keeps the id.
            async with sm() as db:
                row = await db.get(UploadJob, job_id)
                assert row.targets["beatstars"]["draft_id"] == "TK9"
            raise RuntimeError("BeatStars publish timed out")
        return UploadHandle(external_id=meta.draft_id, public_url="https://bs/9")

    connectors[PlatformProvider.beatstars].upload = upload
    job_id, user_id = await _job(sm, tmp_path, targets={"beatstars": {"status": "queued", "progress": 0}})

    await jobs._run_job(job_id, user_id, _payload())
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["beatstars"]["status"] == "failed"
        assert job.targets["beatstars"]["draft_id"] == "TK9"
        job.targets = {"beatstars": jobs.keep_draft(
            {"status": "queued", "progress": 0}, job.targets["beatstars"]
        )}
        await db.commit()

    await jobs._run_job(job_id, user_id, _payload())  # the retry
    assert seen == [None, "TK9"]
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["beatstars"]["status"] == "done"
        assert job.targets["beatstars"]["external_id"] == "TK9"
        assert "draft_id" not in job.targets["beatstars"]


# ─── #49: one upload per account at a time ───────────────────────────────────


async def _two_jobs_one_account(sm, tmp_path) -> tuple[list[int], int]:
    from app.security import encrypt_token

    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"x")
    async with sm() as db:
        user = User(email="p@example.com", handle="producer", password_hash="x")
        db.add(user)
        await db.flush()
        db.add(PlatformConnection(
            user_id=user.id, provider=PlatformProvider.beatstars,
            status=PlatformStatus.connected,
            session_data_encrypted=encrypt_token('{"refresh_token": "r0"}'),
        ))
        ids = []
        for _ in range(2):
            job = UploadJob(
                user_id=user.id, filename="beat.mp3", tagged_storage_path=str(tagged),
                status=UploadStatus.queued,
                targets={"beatstars": {"status": "queued", "progress": 0}},
                payload_json={"filename": "beat.mp3", "size_bytes": 1, "targets": ["beatstars"]},
            )
            db.add(job)
            await db.flush()
            ids.append(job.id)
        await db.commit()
        return ids, user.id


async def test_two_uploads_to_one_account_take_turns(sm, connectors, tmp_path) -> None:
    import json as _json

    from app.security import decrypt_token

    events: list[str] = []
    seen_tokens: list[str] = []

    async def upload(connection, *, file_path, meta, progress_cb=None, session_cb=None):
        seen_tokens.append(_json.loads(decrypt_token(connection.session_data_encrypted))["refresh_token"])
        events.append("start")
        # Rotate, like a BeatStars refresh: the old token is now spent.
        await session_cb({"refresh_token": f"r{len(seen_tokens)}"})
        await asyncio.sleep(0.05)
        events.append("end")
        return UploadHandle(external_id="bs", public_url="https://bs/1")

    connectors[PlatformProvider.beatstars].upload = upload
    (a, b), user_id = await _two_jobs_one_account(sm, tmp_path)
    payload = UploadCreate(filename="beat.mp3", size_bytes=1, targets=["beatstars"])

    await asyncio.gather(jobs._run_job(a, user_id, payload), jobs._run_job(b, user_id, payload))

    assert events == ["start", "end", "start", "end"]
    assert seen_tokens == ["r0", "r1"]  # the second used the rotated session


async def test_an_expired_sign_in_stops_the_waiting_upload(sm, connectors, tmp_path) -> None:
    from app.services.platforms.base import PlatformSessionExpired

    calls: list[int] = []

    async def upload(connection, *, file_path, meta, progress_cb=None, session_cb=None):
        calls.append(1)
        await asyncio.sleep(0.05)
        raise PlatformSessionExpired("Reconnect BeatStars")

    connectors[PlatformProvider.beatstars].upload = upload
    (a, b), user_id = await _two_jobs_one_account(sm, tmp_path)
    payload = UploadCreate(filename="beat.mp3", size_bytes=1, targets=["beatstars"])

    await asyncio.gather(jobs._run_job(a, user_id, payload), jobs._run_job(b, user_id, payload))

    assert calls == [1]  # the second never tried the dead session
    async with sm() as db:
        second = await db.get(UploadJob, b)
        assert second.targets["beatstars"]["error"] == "Platform not connected"


async def test_a_disconnect_while_waiting_fails_the_waiting_upload_cleanly(
    sm, connectors, tmp_path
) -> None:
    from sqlalchemy import delete

    async def upload(connection, *, file_path, meta, progress_cb=None, session_cb=None):
        # The producer disconnects the platform while the second upload waits.
        async with sm() as db:
            await db.execute(delete(PlatformConnection).where(PlatformConnection.id == connection.id))
            await db.commit()
        await asyncio.sleep(0.05)
        return UploadHandle(external_id="bs", public_url="https://bs/1")

    connectors[PlatformProvider.beatstars].upload = upload
    (a, b), user_id = await _two_jobs_one_account(sm, tmp_path)
    payload = UploadCreate(filename="beat.mp3", size_bytes=1, targets=["beatstars"])

    await asyncio.gather(jobs._run_job(a, user_id, payload), jobs._run_job(b, user_id, payload))

    async with sm() as db:
        second = await db.get(UploadJob, b)
        assert second.targets["beatstars"]["error"] == "Platform not connected"  # not a crash
