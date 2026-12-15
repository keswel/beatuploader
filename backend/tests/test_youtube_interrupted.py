"""#106 part B: Retry after the app quit during a YouTube upload.

If the app quits, crashes or updates while the upload is finishing, YouTube
may already have the video when the next start marks the job failed. Retry
must ask the upload session first, and upload again only when YouTube never
got the whole file. The real Google client runs against a fake YouTube here:
Google is never called."""

import json
import logging
from datetime import UTC, datetime, timedelta

import httplib2
import pytest
from googleapiclient.http import HttpRequest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import uploads as uploads_api
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User
from app.schemas.upload import UploadCreate
from app.security import decrypt_token, encrypt_token
from app.services import jobs
from app.services.platforms import youtube

START = "https://upload.test/start"
SESSIONS = "https://upload.test/session?upload_id=secret-"
PAYLOAD = {"filename": "beat.mp4", "size_bytes": 1, "targets": ["youtube"], "title": "t"}


class _Quit(BaseException):
    """The app going away: nothing in the job catches it, as with a real quit."""


class _YouTube:
    """Resumable upload sessions, answered the way YouTube answers them."""

    def __init__(self, quit_when_finished: bool = False):
        self.quit_when_finished = quit_when_finished
        self.calls: list[str] = []
        self.sessions: dict[str, dict] = {}
        self.videos = 0

    def request(self, uri, method="GET", body=None, headers=None, **kwargs):
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        if uri == START:
            self.calls.append("start")
            session = f"{SESSIONS}{len(self.sessions) + 1}"
            self.sessions[session] = {"received": 0, "video": None}
            return httplib2.Response({"status": 200, "location": session}), b""
        session = self.sessions.get(uri)
        if headers.get("content-length") == "0":
            self.calls.append("query")
            if session is None:
                return httplib2.Response({"status": 404}), b""  # expired
            if session["video"]:
                return self._done(session)
            return self._incomplete(session)
        self.calls.append("chunk")
        data = body.read() if hasattr(body, "read") else body
        session["received"] += len(data)
        if session["received"] < int(headers["content-range"].rsplit("/", 1)[1]):
            return self._incomplete(session)
        self.videos += 1
        session["video"] = f"vid{self.videos}"
        if self.quit_when_finished:
            # YouTube has the video; the app quits before hearing back.
            self.quit_when_finished = False
            raise _Quit
        return self._done(session)

    @staticmethod
    def _done(session):
        return httplib2.Response({"status": 200}), json.dumps({"id": session["video"]}).encode()

    @staticmethod
    def _incomplete(session):
        headers = {"status": 308}
        if session["received"]:
            headers["range"] = f"bytes=0-{session['received'] - 1}"
        return httplib2.Response(headers), b""


def _client(http: _YouTube):
    class _Videos:
        def insert(self, *, part, body, media_body):
            return HttpRequest(
                http, lambda resp, content: json.loads(content), START,
                method="POST", body=json.dumps(body), resumable=media_body,
            )

    class _Client:
        def videos(self):
            return _Videos()

    return _Client()


@pytest.fixture
def sm(db_engine, monkeypatch):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    return sm


@pytest.fixture
def yt(monkeypatch):
    fake = _YouTube(quit_when_finished=True)
    monkeypatch.setattr(youtube, "build", lambda *a, **kw: _client(fake))
    # The session check's http (the client's own is the fake above).
    monkeypatch.setattr(youtube, "_authorized_http", lambda creds: fake, raising=False)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return fake


async def _interrupted_job(sm, tmp_path) -> tuple[int, int]:
    """Run a YouTube upload that finishes on YouTube's side as the app quits,
    then start the app again (recover_interrupted_jobs) and press Retry."""
    video = tmp_path / "beat.mp4"
    video.write_bytes(b"\0" * 16)
    async with sm() as db:
        user = User(email="p@example.com", handle="producer", password_hash="x")
        db.add(user)
        await db.flush()
        db.add(PlatformConnection(
            user_id=user.id, provider=PlatformProvider.youtube, status=PlatformStatus.connected,
            access_token_encrypted=encrypt_token("access"),
            refresh_token_encrypted=encrypt_token("refresh"),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        ))
        job = UploadJob(
            user_id=user.id, filename="beat.mp4", status=UploadStatus.queued,
            targets={"youtube": {"status": "queued", "progress": 0}},
            video_storage_path=str(video), storage_path=str(video), payload_json=PAYLOAD,
        )
        db.add(job)
        await db.commit()
        job_id, user_id = job.id, user.id

    with pytest.raises(_Quit):
        await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))
    await jobs.recover_interrupted_jobs()
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["youtube"]["status"] == "failed"
        # What Retry does to a failed target.
        job.targets = {"youtube": jobs.keep_draft(
            {"status": "queued", "progress": 0}, job.targets["youtube"]
        )}
        await db.commit()
    return job_id, user_id


async def test_retry_records_the_video_youtube_already_has(sm, yt, tmp_path):
    job_id, user_id = await _interrupted_job(sm, tmp_path)
    assert yt.calls == ["start", "chunk"]

    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))

    # Asked the old session, sent no file bytes, started no second upload.
    assert yt.calls == ["start", "chunk", "query"]
    assert yt.videos == 1
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["youtube"] == {
            "status": "done", "progress": 100, "external_id": "vid1",
            "public_url": "https://www.youtube.com/watch?v=vid1",
        }  # the stored session is gone with the done target


async def test_an_expired_session_uploads_again(sm, yt, tmp_path):
    job_id, user_id = await _interrupted_job(sm, tmp_path)
    yt.sessions.clear()  # YouTube forgot it

    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))

    assert yt.calls == ["start", "chunk", "query", "start", "chunk"]
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["youtube"]["status"] == "done"
        assert job.targets["youtube"]["external_id"] == "vid2"


async def test_an_unfinished_session_uploads_again(sm, yt, tmp_path):
    job_id, user_id = await _interrupted_job(sm, tmp_path)
    for session in yt.sessions.values():
        session["video"] = None  # YouTube never got the last bytes

    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))

    assert yt.calls == ["start", "chunk", "query", "start", "chunk"]
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        assert job.targets["youtube"]["status"] == "done"


async def test_no_answer_from_youtube_fails_instead_of_uploading_again(sm, yt, tmp_path):
    job_id, user_id = await _interrupted_job(sm, tmp_path)

    def down(*args, **kwargs):
        yt.calls.append("query")
        return httplib2.Response({"status": 503}), b""

    yt.request = down
    await jobs._process(job_id, user_id, UploadCreate.model_validate(PAYLOAD))

    assert yt.calls == ["start", "chunk", "query"]  # it may have the video
    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        target = job.targets["youtube"]
        assert target["status"] == "failed"
        assert target["error"] == youtube._SESSION_UNCHECKED
        assert "draft_id" in target  # the next Retry asks again


async def test_the_session_link_is_encrypted_and_never_shown_or_logged(
    sm, yt, tmp_path, caplog
):
    caplog.set_level(logging.DEBUG)
    job_id, _ = await _interrupted_job(sm, tmp_path)
    session = next(iter(yt.sessions))

    async with sm() as db:
        job = await db.get(UploadJob, job_id)
        stored = job.targets["youtube"]["draft_id"]
        assert "upload_id" not in stored
        assert json.loads(decrypt_token(stored))["uri"] == session
        out = uploads_api._serialize(job).model_dump_json()
    assert "draft_id" not in out
    assert stored not in out and "upload_id" not in out
    assert caplog.records
    assert not [r for r in caplog.records if "upload_id" in r.getMessage()]
