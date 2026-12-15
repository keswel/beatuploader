"""The YouTube video: cover art (or black) over the beat, made with bundled ffmpeg."""
from __future__ import annotations

import math
import struct
import subprocess
import wave
from pathlib import Path

import imageio_ffmpeg
import pytest

from app.services import video
from app.services.platforms import youtube
from app.services.platforms.base import BeatMetadata, UploadHandle


def _tone(path: Path, seconds: float = 2.0, rate: int = 44100) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = int(seconds * rate)
        w.writeframes(
            b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
                for i in range(frames)
            )
        )
    return path


def _square_png(path: Path) -> Path:
    subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=c=0xc3a2ee:s=500x500", "-frames:v", "1", str(path)],
        check=True, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    return path


def _stream_info(path: Path) -> str:
    # ffmpeg prints the input's streams to stderr when given no output.
    return subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    ).stderr  # fmt: skip


@pytest.mark.parametrize("with_art", [True, False])
def test_makes_an_hd_mp4_as_long_as_the_beat(tmp_path, with_art):
    audio = _tone(tmp_path / "tascam [129bpm, E min].wav")
    art = _square_png(tmp_path / "cover.png") if with_art else None
    out = tmp_path / "tascam.mp4"

    assert video.make_still_video(art, audio, out) == out

    info = _stream_info(out)
    assert "h264" in info and "1920x1080" in info and "aac" in info
    # As long as the beat: x264's lookahead once ran the video ~30 s past it.
    assert video.audio_seconds(out) == pytest.approx(2.0, abs=0.1)
    assert "Data:" not in info  # no chapter track carried over


def test_audio_seconds_reads_the_length(tmp_path):
    assert video.audio_seconds(_tone(tmp_path / "beat.wav", seconds=3.5)) == pytest.approx(3.5)
    junk = tmp_path / "junk.wav"
    junk.write_bytes(b"nope")
    assert video.audio_seconds(junk) is None


def test_unreadable_art_raises_a_message_the_producer_can_read(tmp_path):
    audio = _tone(tmp_path / "beat.wav")
    art = tmp_path / "cover.png"
    art.write_bytes(b"not a picture")

    with pytest.raises(video.VideoError, match="cover art"):
        video.make_still_video(art, audio, tmp_path / "out.mp4")


def test_missing_ffmpeg_says_to_reinstall(tmp_path, monkeypatch):
    def gone():
        raise RuntimeError("No ffmpeg exe could be found. Install ffmpeg on your system")

    monkeypatch.setattr(video.imageio_ffmpeg, "get_ffmpeg_exe", gone)
    with pytest.raises(video.VideoError, match="Reinstall Beatuploader"):
        video.make_still_video(None, tmp_path / "beat.wav", tmp_path / "out.mp4")


class _Recorder:
    def __init__(self) -> None:
        self.made: tuple | None = None
        self.uploaded: Path | None = None

    def make(self, image, audio, out):
        self.made = (image, audio, out.name)
        out.write_bytes(b"mp4")
        return out

    async def upload(self, connection, creds, upload_file, meta, progress_cb):
        self.uploaded = upload_file
        assert upload_file.read_bytes() in (b"mp4", b"own video")
        return UploadHandle(external_id="vid", public_url="https://youtu.be/vid")


@pytest.fixture
def recorder(monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(youtube, "make_still_video", rec.make)
    monkeypatch.setattr(youtube.YouTubeConnector, "_upload_video", rec.upload)
    monkeypatch.setattr(youtube.YouTubeConnector, "_fresh_credentials", _fake_fresh)
    return rec


async def _fake_fresh(self, connection):
    return object()


def _meta(**paths) -> BeatMetadata:
    return BeatMetadata(
        title="tascam", tags=[], bpm=129, music_key="E min", price_cents=None, **paths
    )


async def test_youtube_makes_the_video_from_the_art_and_the_wav(tmp_path, recorder):
    wav, mp3, art = tmp_path / "beat.wav", tmp_path / "beat.mp3", tmp_path / "cover.png"
    meta = _meta(master_path=wav, tagged_path=mp3, artwork_path=art)

    await youtube.YouTubeConnector().upload(None, file_path=wav, meta=meta)

    assert recorder.made == (art, wav, "beat.mp4")
    assert recorder.uploaded.suffix == ".mp4"
    assert not recorder.uploaded.exists()  # the temporary video is cleaned up


async def test_youtube_falls_back_to_the_tagged_mp3(tmp_path, recorder):
    mp3 = tmp_path / "beat.mp3"

    await youtube.YouTubeConnector().upload(None, file_path=mp3, meta=_meta(tagged_path=mp3))

    assert recorder.made == (None, mp3, "beat.mp4")


async def test_youtube_uploads_the_producers_own_video_as_is(tmp_path, recorder):
    own = tmp_path / "visualizer.mp4"
    own.write_bytes(b"own video")
    meta = _meta(master_path=tmp_path / "beat.wav", video_path=own)

    await youtube.YouTubeConnector().upload(None, file_path=meta.master_path, meta=meta)

    assert recorder.made is None
    assert recorder.uploaded == own


async def test_youtube_without_audio_says_so(tmp_path, recorder):
    stems = tmp_path / "stems.zip"
    with pytest.raises(RuntimeError, match="WAV or MP3"):
        await youtube.YouTubeConnector().upload(None, file_path=stems, meta=_meta(stems_path=stems))


async def test_failed_youtube_upload_still_cleans_up_the_temporary_video(tmp_path, monkeypatch):
    # The upload library keeps the file open; on Windows that made deleting the
    # temp video fail with WinError 32, hiding the real upload error.
    monkeypatch.setattr("time.sleep", lambda s: None)  # the dropped-connection backoff
    made: list[Path] = []

    def make(image, audio, out):
        out.write_bytes(b"mp4")
        made.append(out)
        return out

    class _Request:
        def next_chunk(self, num_retries=0):
            raise ConnectionError("network dropped")

    class _Videos:
        def insert(self, **kwargs):
            return _Request()

    class _YouTube:
        def videos(self):
            return _Videos()

    connector = youtube.YouTubeConnector()
    monkeypatch.setattr(youtube, "make_still_video", make)
    monkeypatch.setattr(youtube, "build", lambda *a, **k: _YouTube())
    creds = type("Creds", (), {"token": "t", "refresh_token": None})()

    async def fresh(connection):
        return creds

    monkeypatch.setattr(connector, "_fresh_credentials", fresh)
    monkeypatch.setattr(connector, "_persist_refreshed_credentials", lambda *a: None)
    wav = tmp_path / "beat.wav"

    with pytest.raises(ConnectionError, match="network dropped"):
        await connector.upload(None, file_path=wav, meta=_meta(master_path=wav))

    assert made and not made[0].parent.exists()
