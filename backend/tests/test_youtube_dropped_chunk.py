"""#106: a connection dropped while a chunk goes up doesn't fail the upload.

The Google client re-raises a transport error from the chunk PUT at once; only
its next `next_chunk` call asks the upload session what YouTube already has.
If the last chunk landed, that answer is the finished video, and failing
instead would make Retry post it twice. The real client runs here against a
fake http: Google is never called."""

import json
from datetime import UTC, datetime, timedelta

import httplib2
import pytest
from googleapiclient.http import HttpRequest

from app.models.platform import PlatformConnection, PlatformProvider
from app.security import encrypt_token
from app.services.platforms import youtube
from app.services.platforms.base import BeatMetadata

SESSION = "https://upload.test/session"


class _Http:
    """An upload session whose chunk PUTs drop before their answer arrives."""

    def __init__(self, drops: int):
        self.drops = drops
        self.calls: list[str] = []

    def request(self, uri, method="GET", body=None, headers=None, **kwargs):
        headers = headers or {}
        if uri != SESSION:
            self.calls.append("start")
            return httplib2.Response({"status": 200, "location": SESSION}), b""
        if headers.get("content-length") == "0":
            # The session status query: YouTube already has every byte.
            self.calls.append("query")
            return httplib2.Response({"status": 200}), json.dumps({"id": "vid123"}).encode()
        self.calls.append("chunk")
        if self.drops:
            self.drops -= 1
            raise ConnectionResetError(10054, "connection reset")
        return httplib2.Response({"status": 200}), json.dumps({"id": "vid123"}).encode()


def _client(http: _Http):
    class _Videos:
        def insert(self, *, part, body, media_body):
            return HttpRequest(
                http,
                lambda resp, content: json.loads(content),
                "https://upload.test/start",
                method="POST",
                body=json.dumps(body),
                resumable=media_body,
            )

    class _Client:
        def videos(self):
            return _Videos()

    return _Client()


async def _upload(monkeypatch, tmp_path, http: _Http):
    monkeypatch.setattr(youtube, "build", lambda *a, **kw: _client(http))
    monkeypatch.setattr("time.sleep", lambda s: None)  # the retry backoff
    video = tmp_path / "beat.mp4"
    video.write_bytes(b"\0" * 16)
    connection = PlatformConnection(
        provider=PlatformProvider.youtube,
        access_token_encrypted=encrypt_token("access"),
        refresh_token_encrypted=encrypt_token("refresh"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    meta = BeatMetadata(
        title="t", tags=[], bpm=None, music_key=None, price_cents=None, video_path=video
    )
    return await youtube.YouTubeConnector().upload(connection, file_path=video, meta=meta)


async def test_a_dropped_last_chunk_returns_the_finished_video(monkeypatch, tmp_path):
    http = _Http(drops=1)

    handle = await _upload(monkeypatch, tmp_path, http)

    assert handle.external_id == "vid123"
    # Asked the session instead of sending the file again.
    assert http.calls == ["start", "chunk", "query"]


async def test_a_connection_that_keeps_dropping_still_fails(monkeypatch, tmp_path):
    class _Down(_Http):
        def request(self, uri, method="GET", body=None, headers=None, **kwargs):
            if uri == SESSION:
                self.calls.append("chunk")
                raise ConnectionResetError(10054, "connection reset")
            return super().request(uri, method, body, headers, **kwargs)

    http = _Down(drops=0)

    with pytest.raises(ConnectionResetError):
        await _upload(monkeypatch, tmp_path, http)
    assert len(http.calls) == 2 + youtube._CHUNK_RETRIES  # start, first try, retries
