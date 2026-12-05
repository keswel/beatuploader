"""Make the YouTube video for a beat: its cover art, held still, over the audio.

YouTube only takes video files, so a beat without a video of its own is
turned into one with ffmpeg (bundled through ``imageio-ffmpeg``).
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

log = logging.getLogger(__name__)

WIDTH, HEIGHT = 1920, 1080
# A still picture needs very few frames; 1 fps keeps encoding to seconds.
FPS = 1
_DURATION = re.compile(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)")


class VideoError(RuntimeError):
    """The video couldn't be made; the message is safe to show the producer."""


def _ffmpeg() -> str:
    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except RuntimeError:
        log.exception("bundled ffmpeg not found")
        raise VideoError(
            "Couldn't make the YouTube video: ffmpeg is missing. Reinstall Beatuploader."
        ) from None


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        # ffmpeg reads stdin for keyboard commands; the sidecar's stdin is
        # the shell's lifeline pipe (closing it shuts the app down).
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        # The desktop sidecar has no console; don't flash one for ffmpeg.
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def audio_seconds(audio: Path) -> float | None:
    """The audio's length, from ffmpeg's report on it (None if unreadable)."""
    # With no output file ffmpeg exits 1 after printing the input's details.
    info = _run([_ffmpeg(), "-hide_banner", "-nostdin", "-i", str(audio)], 60)
    match = _DURATION.search(info.stderr)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def still_video_command(image: Path | None, audio: Path, seconds: float, out: Path) -> list[str]:
    ffmpeg = _ffmpeg()
    if image is not None:
        picture = ["-framerate", str(FPS), "-i", str(image)]
        # Fit the art inside the frame (square art gets black sides), then
        # repeat that one frame until -t ends it with the audio. Looping
        # in the filter, not with -loop 1: that retries an image it can't
        # decode forever instead of failing.
        fit = (
            f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,"
            "loop=loop=-1:size=1,format=yuv420p"
        )
    else:
        picture = ["-f", "lavfi", "-i", f"color=c=black:s={WIDTH}x{HEIGHT}:r={FPS}"]
        fit = "format=yuv420p"
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        *picture,
        "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0", "-map_chapters", "-1",
        "-vf", fit,
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
        "-r", str(FPS),
        "-c:a", "aac", "-b:a", "320k",
        # -t, not just -shortest: at 1 fps x264's lookahead lets the video
        # run tens of seconds past the audio before -shortest notices.
        "-t", f"{seconds:.3f}", "-shortest",
        "-movflags", "+faststart",
        str(out),
    ]  # fmt: skip


def make_still_video(image: Path | None, audio: Path, out: Path) -> Path:
    """Write ``out`` (MP4): ``image`` (or black) for the length of ``audio``. Blocking."""
    try:
        seconds = audio_seconds(audio)
        if not seconds:
            raise VideoError("Couldn't read the beat's audio to make the YouTube video")
        result = _run(still_video_command(image, audio, seconds, out), 30 * 60)
    except (OSError, subprocess.TimeoutExpired):
        log.exception("ffmpeg didn't run")
        raise VideoError("Couldn't make the YouTube video (ffmpeg didn't run)") from None
    if result.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        log.error("ffmpeg failed (%s): %s", result.returncode, result.stderr[-2000:])
        raise VideoError(
            "Couldn't make the YouTube video from the cover art and audio. "
            "Check that the cover art is a normal PNG or JPG."
        )
    return out
