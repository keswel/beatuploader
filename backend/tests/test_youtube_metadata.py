"""YouTube refuses a whole upload over metadata it doesn't like (issue #41):
angle brackets anywhere, a description over 5000 *bytes*, tags over 500
characters. The connector must fix these up instead of failing the upload."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.models.platform import PlatformConnection, PlatformProvider
from app.security import encrypt_token
from app.services.platforms import youtube
from app.services.platforms.base import BeatMetadata


def _meta(**kw) -> BeatMetadata:
    base = dict(title="Midnight", tags=[], bpm=None, music_key=None, price_cents=None)
    return BeatMetadata(**(base | kw))


def test_angle_brackets_are_swapped_everywhere():
    meta = _meta(title="<Midnight>", tags=["<dark>"], description="vibe: >midnight<")

    assert youtube._title(meta.title) == "‹Midnight›"
    assert youtube._tags(meta.tags) == ["‹dark›"]
    desc = youtube._description(meta)
    assert desc == "vibe: ›midnight‹"
    assert "<" not in desc and ">" not in desc


def test_an_empty_description_stays_empty():
    # Some producers want no description; nothing is made up in its place.
    assert youtube._description(_meta(bpm=140, music_key="Am", tags=["trap"])) == ""


def test_description_is_trimmed_by_utf8_bytes_not_characters():
    # 2000 emoji = 2000 characters but 8000 bytes: the old 5000-character cut
    # sent all of them and YouTube rejected it.
    desc = youtube._description(_meta(description="\U0001f525" * 2000))

    assert len(desc.encode("utf-8")) <= 5000
    assert desc == "\U0001f525" * 1250  # whole characters only, never a split one


def test_brackets_count_after_the_swap():
    # Each look-alike is 3 bytes in UTF-8, so the trim must run on the
    # swapped text or the result can still be over the limit.
    desc = youtube._description(_meta(description="<" * 5000))
    assert len(desc.encode("utf-8")) <= 5000


def test_title_is_capped_at_100_characters():
    assert youtube._title("a" * 150) == "a" * 100


def test_tags_stay_within_500_characters_counting_commas_and_quotes():
    tags = youtube._tags(["x" * 99] * 6)  # 5 fit: 5*99 + 4 commas = 499
    assert len(tags) == 5

    # A tag with a space is quoted by YouTube: 2 extra characters.
    assert youtube._tags(["a b" * 1, "x" * 495]) == ["a b"]
    # A tag that doesn't fit is skipped, but a shorter one after it still goes.
    assert youtube._tags(["x" * 498, "y" * 10, "z"]) == ["x" * 498, "z"]
    assert youtube._tags(["  ", "ok"]) == ["ok"]


async def test_upload_sends_sanitized_snippet(monkeypatch, tmp_path: Path):
    sent: dict = {}

    class _Request:
        def next_chunk(self, num_retries=0):
            # Retries let the client recover a finished upload whose answer was lost.
            sent["num_retries"] = num_retries
            return None, {"id": "vid123"}

    class _Videos:
        def insert(self, *, part, body, media_body):
            sent.update(body)
            return _Request()

    class _Client:
        def videos(self):
            return _Videos()

    monkeypatch.setattr(youtube, "build", lambda *a, **kw: _Client())
    video = tmp_path / "beat.mp4"
    video.write_bytes(b"\0" * 16)
    connection = PlatformConnection(
        provider=PlatformProvider.youtube,
        access_token_encrypted=encrypt_token("access"),
        refresh_token_encrypted=encrypt_token("refresh"),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    meta = _meta(
        title=">midnight<",
        tags=["<dark>"],
        description="Prod. >midnight<",
        video_path=video,
    )

    handle = await youtube.YouTubeConnector().upload(connection, file_path=video, meta=meta)

    assert handle.external_id == "vid123"
    assert sent["num_retries"] == youtube._CHUNK_RETRIES > 0
    snippet = sent["snippet"]
    assert snippet["title"] == "›midnight‹"
    assert snippet["description"] == "Prod. ›midnight‹"
    assert snippet["tags"] == ["‹dark›"]
