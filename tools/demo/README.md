# Website demo video

`frontend/public/demo.{webm,mp4}` and `demo-poster.jpg` are rendered from the
real desktop UI, not screen-recorded, so they stay sharp and smooth:

- The local sidecar serves the actual desktop frontend. Platforms, uploads and
  the draft are mocked in the browser, so nothing reaches BeatStars or YouTube.
- Time is virtual. Playwright's clock drives timers and animation frames, and
  CSS animations are paused and seeked to the same clock, so frames are exactly
  1/60 s apart however slow a screenshot is.
- Frames are captured at 2x (2560×1440) and scaled down to 1920×1080. A CSS
  "camera" zooms in on whatever is happening, so text shows near its real size.
- A 0.3 s crossfade back into the first frame makes the loop seamless.

## Re-rendering after a UI change

1. Build the desktop UI: `cd frontend && npm run build:desktop`.
2. Run the sidecar on port 8765 with the theme set to light and the dev notice
   dismissed (`PATCH /api/prefs`). Outside the shell that means setting
   `BEATUPLOADER_PORT=8765`, `BEATUPLOADER_SESSION`, and a throwaway `DATA_DIR`,
   and keeping its stdin open (it exits when stdin closes).
3. In a scratch folder: `python record.py frames` (add `--preview` to save
   every 10th frame only while adjusting the story). Needs `playwright` and
   Google Chrome.
4. In the same folder: `python encode.py` (needs `imageio-ffmpeg`), then copy
   `demo.webm`, `demo.mp4` and `demo-poster.jpg` into `frontend/public/`.

The story (about 9.5 s), in light mode: "Render from FL Studio" clicked and
confirmed, the MP3, WAV and stems landing in their slots (the render as a
time-lapse), Upload pressed, the queue opened, both platforms going to done,
then back to the full window, where the theme toggle switches to dark mode for
the last moment (the loop fades back to light). The beat is OSAKA, with TOKYO as an earlier upload; `cover.png` (the
logo's wave) is its cover art and the queue thumbnail.
