# Website screenshots of the FL companion

Re-take `frontend/public/companion-*` with the steps below when the
companion's panel or banner changes visibly. They come from a real run, not
mock-ups.

The companion is off in releases, so it needs a local build with the flag on
and a real FL Studio. Everything below uses a throwaway data folder: the
default one is the producer's real `%APPDATA%\Beatuploader`.

1. `cd frontend; npm run build:desktop`.
2. In `desktop/`, set `BEATUPLOADER_FEATURES=companion`, `DATA_DIR=<empty
   folder>` and dummy `YOUTUBE_CLIENT_ID`/`YOUTUBE_CLIENT_SECRET`, then
   `npm run dev`. Quit any installed Beatuploader first.
3. Open a project in FL Studio and make FL the active window: the bubble
   shows only while FL is.
4. The panel's "Send to" lists only connected platforms. Don't connect real
   ones (BeatStars caps SMS codes per day, and a run could publish). Add
   token-less `connected` rows to `platform_connections` in the throwaway
   `beatuploader.db` instead: they list as connected, and an upload fails at
   once with "sign-in expired", sending nothing. Close and reopen the panel
   to refresh the list.
5. Hover the bubble, click to open the panel, fill in the beat, press
   Render & upload, and take full-screen captures at the display's native
   size (a DPI-aware capture) every second or two to catch the export and
   "Done!" banners.
6. Keep the whole FL window in the full-size shots (everything above the
   taskbar), so it's plain the companion sits inside FL, and encode them as
   WebP (`imageio-ffmpeg`'s ffmpeg works). Small crops of the bubble or the
   banner are fine as PNGs. **Paint over the producer's account name** in FL's
   project box (top-left), and leave the taskbar out.
