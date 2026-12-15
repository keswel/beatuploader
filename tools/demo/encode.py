"""Encode the rendered frames: 1920x1080, 60 fps, a 0.3 s crossfade back into
the first frame (so the loop is seamless), standard BT.709 TV-range colour."""

import subprocess
import sys

import imageio_ffmpeg

FF = imageio_ffmpeg.get_ffmpeg_exe()
from pathlib import Path

FADE = 0.3
LEN = len(list(Path("frames").glob("f*.jpg"))) / 60  # seconds rendered
SC = "scale=1920:1080:flags=lanczos,format=yuv444p,setsar=1,fps=60,settb=AVTB"
FC = (f"[0:v]{SC}[a];[1:v]{SC},trim=duration={FADE},setpts=PTS-STARTPTS[b];"
      f"[a][b]xfade=transition=fade:duration={FADE}:offset={LEN - FADE},"
      "scale=in_range=pc:out_range=tv:out_color_matrix=bt709,format=yuv420p[v]")
INPUTS = ["-framerate", "60", "-i", "frames/f%05d.jpg",
          "-loop", "1", "-framerate", "60", "-t", str(FADE), "-i", "frames/f00000.jpg"]
COLOR = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
         "-color_range", "tv"]


def run(args):
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


run([*INPUTS, "-filter_complex", FC, "-map", "[v]", "-c:v", "libx264", "-preset", "veryslow",
     "-crf", "17", "-tune", "animation", "-profile:v", "high", "-g", "120", *COLOR,
     "-movflags", "+faststart", "-an", "demo.mp4"])
# libaom-av1: the AV1 encoder imageio-ffmpeg's build has (it lacks libsvtav1).
run([*INPUTS, "-filter_complex", FC, "-map", "[v]", "-c:v", "libaom-av1", "-cpu-used", "4",
     "-row-mt", "1", "-crf", "30", "-b:v", "0", "-g", "120", *COLOR, "-an", "demo.webm"])
run(["-i", "frames/f00000.jpg", "-vf", "scale=1920:1080:flags=lanczos", "-q:v", "2",
     "demo-poster.jpg"])
for t in sys.argv[1:]:
    run(["-ss", t, "-i", "demo.mp4", "-frames:v", "1", f"check-{t}.png"])
