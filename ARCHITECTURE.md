# Architecture

How Beatuploader fits together, and the things the code doesn't tell you:
rules learned the hard way, flows that cross components, and infrastructure
that lives outside the repo. For anything else, read the code. Update this
file in the same change whenever it stops being true (see `AGENTS.md`).
Describe the current state only; git holds the history.

## Product

A free, donation-supported tool for independent producers: connect BeatStars
and YouTube once, then upload each beat to every platform in one go.

It's a **Windows desktop app**. Everything runs on the producer's machine and
**nothing is stored on our servers**: no credentials, no files, no accounts.
`beatuploader.app` only markets the app and serves the installer. An older
hosted multi-user backend still runs on Render; the only part of it in use is
the website's waitlist (see [Hosted mode](#hosted-mode-legacy)).

Planned: a tray app that notices a finished FL Studio export, asks for
metadata, and uploads it.

## Repo layout

```
desktop/    Tauri v2 shell (Rust): src-tauri/src/main.rs is the whole shell;
            splash/ is the bundled splash page; README.md is the build/release runbook
frontend/   Vite + React 19 + Tailwind v4. Two builds:
              npm run build          → dist/          the website
              npm run build:desktop  → dist-desktop/  the app UI
backend/    FastAPI + async SQLAlchemy 2.0 + Alembic. app/desktop.py is the desktop
            sidecar entrypoint; desktop.spec is its PyInstaller build
.github/workflows/desktop-release.yml   builds and publishes a release on a v* tag
render.yaml  DEPLOY.md  neon.ts         hosted-mode infra
tools/demo/  renders the website's demo video from the real UI (see its README)
```

## Desktop app

```
beatuploader.exe (Tauri shell)            window, tray, single instance, updater
 └─ backend/beatuploader-backend.exe      PyInstaller build of backend/app/desktop.py
     └─ serves frontend/dist-desktop      same origin: http://127.0.0.1:<port>/
```

**Startup** (`desktop/src-tauri/src/main.rs`):
1. Pick a free loopback port and a random per-launch session secret.
2. Spawn the sidecar with `BEATUPLOADER_PORT`, `BEATUPLOADER_SESSION` and the
   YouTube OAuth client, which is compiled into the shell from
   `BEATUPLOADER_YOUTUBE_CLIENT_ID/SECRET` via `option_env!`.
3. Show the bundled splash until `GET /health` answers, then navigate to
   `http://127.0.0.1:<port>/upload` and start the FL companion's window
   (`src/companion.rs`, see FL Studio companion below).
4. Closing the window hides it to the tray; tray → Quit exits.

Launched with `--hidden` (the "Start with Windows" entry), the main window
stays hidden and the app starts in the tray. The sidecar writes that entry
(`services/autostart.py`, `HKCU\…\Run`) when the pref changes; the shell
passes its path as `BEATUPLOADER_SHELL_EXE` in release builds only, so a dev
build never registers itself.

In debug builds the shell runs `python -m app.desktop` from the repo venv.

**The sidecar exits when its stdin closes.** The shell holds that pipe, so the
backend can never outlive the shell and hold file locks that would break the
updater.

**Local mode** (`LOCAL_MODE=true`, set by `app/desktop.py`;
`config._apply_local_mode`):
- Data lives in `%APPDATA%\Beatuploader\`: `beatuploader.db` (SQLite),
  `storage/`, `logs/` (`backend.log` from the sidecar, `shell.log` from the
  Tauri shell, each rotated at a few MB), the Upload draft (`draft/`) and UI
  prefs (`prefs.json`). Alembic migrates on every boot. The logs never leave
  the PC.
- **The page's own storage doesn't survive a restart.** The shell picks a new
  port every launch, so `localStorage`/IndexedDB start empty each time.
  Anything the producer expects to persist goes through `api/local_state.py`
  (`/api/draft`, `/api/prefs`; local mode only), which writes files in the
  data folder via temp-file-and-rename. Saved prefs are injected into
  `index.html` as `<meta>` tags, so the first paint is already in the right
  theme.
- The Fernet key for platform tokens is in **Windows Credential Manager**
  (`keyring`, service `Beatuploader`, `app/local_secrets.py`), with a file
  fallback only if the vault is unavailable.
- **No accounts.** `deps.get_current_user` returns one implicit local user.
  Only `GET/PATCH /api/auth/me` are mounted. The user's `handle` is the
  producer's display name; connecting BeatStars fills it from the BeatStars
  username unless the producer already set one.
- The UI is served from the backend's own origin, so CORS is off.

**YouTube OAuth on desktop.** Google blocks OAuth in embedded webviews, so
`POST /platforms/youtube/connect` opens the system browser and returns
`external: true`; the Platforms page polls until `connected_at` changes. This
needs a Google client of type **Desktop app** (any loopback port). While the
app is in Google's Testing mode, a non-test account gets Google's "has not
completed the Google verification process" page and is never redirected back,
so the connect dialog explains the tester list and offers a prefilled email
to hello@beatuploader.app. The owner adds the account under Google Auth
Platform → Audience → Test users, in the project that owns the client ID the
release was built with.

**Asking for tester access in the app.** Until the producer has asked, the
Upload page's YouTube toggle reads "Request access" and opens a popover for
their Google account, and a one-time welcome (`components/welcome-dialog.tsx`,
not shown once YouTube is connected or access requested) asks the same up
front. Both use `components/youtube-access.tsx`. The form posts to the
sidecar's `POST /platforms/youtube/access-request` (local mode only,
rate-limited), which forwards it to the hosted waitlist (`WAITLIST_URL`,
`source="app"`, up to 75 s for Render's cold start) and only on success saves
`youtube_access_email`/`youtube_access_requested_at` in the prefs; the
toggle then shows the usual Connect. This is the **only** user data the app
sends us, and only when the producer presses Request. "Email us from Gmail
instead" stays as the path that sends nothing.

**Bundle.** Playwright is excluded from the PyInstaller build (its imports
are optional), so the desktop app uses only the BeatStars HTTP connector.
ffmpeg comes from the pinned `imageio-ffmpeg` package (its binary, collected
in `desktop.spec`, is a GPL build run as a separate process) and makes the
YouTube video. The installer is NSIS, per-user, no admin, about 53 MiB
(ffmpeg is about 27 MiB of that).

**Feature flags.** `desktop/features.json` (committed) says which features a
build has, e.g. `{"companion": false}`. The shell reads it **at compile time**
(`src/features.rs`, `include_str!`), so a feature can't be turned on by
editing a file on the user's PC; releases use it as committed.
`BEATUPLOADER_FEATURES` at build time overrides it for one build
(`companion` on, `-companion` off, comma-separated; cargo rebuilds when it
changes). The shell gates its own parts with `features::enabled(name)` and
passes the result to the sidecar as `FEATURES` (JSON); the sidecar serves it
at `GET /api/features` (local mode only), and the page reads it with
`useFeature(name)` (`lib/features.ts`), off until loaded. A supporter build
would be the same code with a feature on; it would also need its own updater
feed, or updating from the public `latest.json` would replace it with the
public build.

**Auto-update and releases.** `tauri-plugin-updater` checks
`https://github.com/keswel/beatuploader/releases/latest/download/latest.json`
on launch and from tray → "Check for updates". Pushing a `v*` tag runs
`desktop-release.yml`, which builds everything, signs the update, publishes
the release and `latest.json`, and uploads the installer again as the
fixed-name `Beatuploader-setup.exe` that the website links to.
- The version must match in `tauri.conf.json`, `Cargo.toml` and
  `desktop/package.json`. **A run without a version bump publishes into the
  existing release and replaces the website's installer** (`--clobber`). A
  force-pushed tag counts as a push and triggers it too.
- The signing key is `~/.tauri/beatuploader-updater.key` (no password), stored
  as the repo secret `TAURI_SIGNING_PRIVATE_KEY`. **If it's lost, every
  install is stuck on its current version.**
- The repo must stay public so release downloads work anonymously.
- After an update, Windows can keep showing the old taskbar and shortcut
  icon: the taskbar takes it from the Start menu shortcut (matched by app ID
  `app.beatuploader.desktop`), and the shell caches that by path. New
  installs aren't affected.

## Backend

- Routers are mounted under `/api` by `app/api/router.py`; which ones depends
  on `local_mode`. `GET /health` is liveness only; `/health/ready` also checks
  the DB.
- `main.py` sets `WindowsProactorEventLoopPolicy` before any other import:
  the default selector loop can't start subprocesses, which Playwright needs.
  Headless code is **sync Playwright inside `asyncio.to_thread`**.
- Migrations: `init_db()` runs `alembic upgrade head` on boot, gated by
  `RUN_MIGRATIONS_ON_BOOT`. They must work on both SQLite (desktop) and
  Postgres (hosted).
- `config._validate_secrets` warns about weak secrets when `DEBUG=true` and
  refuses to boot when `DEBUG=false`. Dev runs on defaults with no `.env`.
- The rate limiter (`services/rate_limit.py`) is in-memory and per-process.
  Hosted, it keys on Cloudflare's `CF-Connecting-IP` (Cloudflare fronts every
  route to the Render service), never `request.client`, which uvicorn fills
  from the client-controlled leftmost `X-Forwarded-For` entry. Local mode
  keys on `request.client`.
- SQLAlchemy doesn't notice in-place changes to JSON columns: always reassign
  (`job.targets = dict(targets)`). SQLite drops tzinfo on round-trip, so
  coerce naive datetimes to UTC before comparing.

**Dev.** `npm run dev` (repo root) runs the hosted API and the website
together; `dev:api` / `dev:web` run one. The backend dev port is **8001**
(Windows leaves zombie listeners on 8000): the root `package.json`,
`BACKEND_BASE_URL=http://localhost:8001`, `frontend/.env.local`
(`VITE_API_BASE=http://127.0.0.1:8001/api`) and the Google Console redirect
URIs must change together. Tests: `cd backend && python -m pytest tests/`.

## Platform connectors

`backend/app/services/platforms/`. Each platform implements
`PlatformConnector` (`base.py`) and has an entry in `registry.py`.
`is_configured()` reports whether the operator-provided credentials exist;
`GET /platforms` exposes it as `configured`. Only an explicit `false` counts
as not configured, so a lagging backend never hides a working platform. The
frontend decides which platforms to list and count in one helper,
`visiblePlatforms()` (`lib/platforms.ts`): during the beta it hides
unconfigured ones everywhere (Overview, Upload, Platforms, Settings); with
`SHOW_UNFINISHED` they show as "Coming soon".

| Platform | Status |
|---|---|
| YouTube | Working. Uploads are created **private**. YouTube only accepts video, so without a supplied video the connector makes one (`services/video.py`): the cover art (or black) fitted into a 1920×1080 still over the master WAV, or the tagged MP3 if there is no WAV. Refreshed access tokens are written back. The token is checked, and renewed if expired, before the video is made. **Only a refused refresh token (`invalid_grant`) means reconnect**: it raises `PlatformSessionExpired`, so the connection is flagged and Platforms shows Reauthorize. While the Google app is in Testing, refresh tokens expire after 7 days, so this happens weekly. A network error or other refresh failure fails the upload with "couldn't reach Google" and leaves the connection alone. YouTube rejects the whole upload over bad metadata, so `<`/`>` become `‹`/`›` in the title, description and tags, and the connector still trims to YouTube's limits (see "Platform limits" below) for payloads stored before the upload schema checked them, and for a description left to the saved template. |
| BeatStars | Working, verified live from the desktop app. HTTP connector (`_beatstars_http.py`) by default; a legacy Playwright connector (`beatstars.py`) sits behind `BEATSTARS_USE_HTTP=false`. |
| SoundCloud | Built, not live: needs app credentials, which need an Artist Pro account. Not yet checked against the live API. |
| Spotify / Audiomack / Bandcamp | Enum entries only. |

### Platform limits

What YouTube and BeatStars accept for a beat's title, tags and description
lives in one place, `backend/app/schemas/limits.py`, mirrored by hand in
`frontend/src/lib/limits.ts` (change both together).

| | YouTube | BeatStars | Enforced as |
|---|---|---|---|
| Title | 100 chars | 60 chars | **60**: one title goes to every platform |
| Tags | 500 chars in total, counting a comma between tags and quotes around a tag with a space | the first 3 tags of 2-25 chars | YouTube's 500; BeatStars gets its first 3 that fit |
| Description | 5000 UTF-8 **bytes** | not sent | 5000 bytes with placeholders filled, 128 chars kept per `{beatstars_link}` |

- **Upload schema** (`schemas/upload.py`): `UploadCreate` and the companion's
  `CompanionRunCreate` share the `BeatTitle`/`BeatTags`/`BeatDescription`
  types, so an upload or a companion run a platform would cut or refuse is a
  422 that names the field, before anything renders or uploads. Retry
  validates the stored payload with `context={"stored": True}`, which skips
  these checks: it was accepted under the rules of its day.
- **Connectors** apply the same rules as a fallback (`beatstars_tags`, the
  60-char BeatStars title, YouTube's trims).
- **UI**: the title, key and genre inputs stop at their limit; a tag
  BeatStars won't get is dimmed with the reason on hover; tags or a
  description over YouTube's limit are listed under "Before you upload".
- **Description**: `{title}` `{bpm}` `{key}` `{tags}` fill from the upload
  (`limits.fill_placeholders`, which the job also uses); the BeatStars link
  is only known after BeatStars publishes, so `BEATSTARS_LINK_RESERVE_CHARS`
  is kept for it. A `None` description (the saved template) is filled by the
  job and left to YouTube's trim.
- The **draft** (`/api/draft/meta`, `schemas/local_state.py`) is never
  stricter than the form. A failed save shows the Upload page's warning
  notice instead of failing silently.

**BeatStars rules** (don't regress these):
- **Never store the password.** Only the session is kept, encrypted. When it
  can't be refreshed the connector raises `PlatformSessionExpired` and the
  user reconnects.
- **The refresh token rotates on every refresh**, so a failed upload must
  still hand back its session (`exc.session_data`) for `jobs.py` to persist.
  Dropping it forces a reconnect. The refresh is also saved the moment it
  happens, before any file goes up: the connector awaits `session_cb`, and
  `jobs.py` writes it with its own short session. Quitting mid-upload runs no
  cleanup, so the end-of-upload hand-back alone would lose it.
- **One upload per account at a time** (`jobs._account_locks`, per
  connection). Two at once would both refresh, and the second refresh, with
  the already-spent token, fails. A waiting upload shows so on its row, then
  re-reads the connection (the rotated session, or a reconnect flag) before
  it starts.
- **Only a refused refresh token means "reconnect".** A 400/401 from the
  token endpoint raises `BeatStarsSessionExpired`; a network error, 429 or
  5xx raises `BeatStarsUnreachable`, which fails the target but leaves the
  connection alone. A reconnect costs an SMS code, so never ask for one over
  a blip.
- **Long uploads renew the token before each phase** (`_fresh_token` in
  `upload`): before each file, before attaching, before saving. Before the
  processing wait it must stay valid for the whole wait.
- **Connecting can require an SMS code.** The code is relayed through
  `SmsHandler` and `POST /platforms/beatstars/sms` while the login waits.
  A rejected code doesn't end the login: the endpoint answers
  `{"status": "wrong_code", "tries_left": n}` and the producer retypes it
  (3 tries per SMS). BeatStars caps codes per account per day; hitting the
  cap shows "try tomorrow", not a credentials error. **Test connecting
  sparingly.**
- **Wait until each uploaded file is processed before attaching it**,
  otherwise the track is saved with an empty file and publishing fails.
- **A genre is required to publish.** Use the producer's pick if it's valid,
  else the account's saved default, else fail with a clear message. Never
  guess.
- **The release date uses BeatStars' clock**, not the PC's, or a fast PC
  clock schedules the track in the future.
- **Never send the Basic license**; it's the account default. The licenses
  sent are the explicit enabled set.

Tests (`tests/test_beatstars_http.py`) run against an httpx `MockTransport`.
Never hit live platform APIs in tests.

## Upload pipeline

`api/uploads.py` + `services/jobs.py`. One `UploadJob` per beat with up to
five files (tagged MP3, master, stems, artwork, video); per-role extensions
and size limits are in `services/storage.py::ROLE_LIMITS`. The UI requires
the tagged MP3.

1. `POST /api/uploads` stores the files as
   `storage/{user_id}/{job_id}/{role}/<original name>` and the request as
   `payload_json` (used by retry). **Keep the producer's file names**:
   connectors upload under the stored name, and BeatStars shows it.
2. `start_job` runs the job as an `asyncio` task. **There is no worker queue:
   quitting the app loses in-flight uploads.** On the next start,
   `recover_interrupted_jobs` (in the lifespan) marks jobs left `queued` or
   `uploading` as ended: unfinished targets become `failed` with a "closed
   before this upload finished" note, so Retry works. A job no worker will
   finish must never stay `queued`/`uploading`: the worker's catch-all does
   the same (`_fail_unfinished`) for an unexpected error, with a generic
   message. Either way a job where a platform already has the beat is a
   partial success.
3. Each connector reports `progress_cb(pct, detail)`. The callback hops back
   to the event loop and writes only when the percentage moves a whole point
   or the detail line changes. `job.progress` averages all targets.
   **Mid-upload writes (progress, a draft id, a rotated session) use their own
   short-lived session and a targeted UPDATE**, never the job's session: a
   failed write there would leave the job's session needing a rollback, its
   final commit would fail, and a published beat would be recorded as failed.
4. Any success creates a `Beat` (a retry updates the job's existing one);
   returned session data is re-encrypted onto the connection, after the
   success/failure decision, so a failed save can't fail a published target.
   Once **every**
   platform has the beat, the job's stored audio, stems and video are
   deleted (nothing will retry them); the cover art stays for the upload
   list. While any platform has failed, everything is kept.
   The upload's description is the **YouTube** description:
   `meta.description` is set for YouTube only, rendered after BeatStars so
   `{beatstars_link}` can resolve. Rendering replaces only the exact
   placeholders (`{title}`, `{bpm}`, `{key}`, `{tags}`, `{beatstars_link}`)
   and leaves every other brace as typed; never use `str.format` on it. The Upload page sends it as typed, so `""`
   uploads with no description; only a missing one (`None`, older jobs) falls
   back to the Settings template. Nothing is made up for an empty one.
5. The frontend polls `GET /api/uploads` every 2 s while a job is active.
6. **Retry re-runs only the platforms that failed.** `POST
   /api/uploads/{id}/retry` resets failed targets to queued and leaves done
   ones (with their `external_id`/`public_url`) alone; the worker skips done
   targets, so a beat is never published twice, and a done BeatStars target
   still fills `{beatstars_link}`. Nothing failed → 409. The job is claimed
   with one conditional UPDATE (`status NOT IN (queued, uploading)`), so of
   two retries at once only one starts a worker; the stored payload is
   validated before that, so a bad one can't leave the job queued.
7. **Drafts are finished, not repeated.** A connector that makes a draft
   first (BeatStars) reports its id through `meta.draft_cb` before any file
   goes up; the job saves it on the target as `draft_id`, and every reset
   (`keep_draft`) carries it, so a retry gets it back as `meta.draft_id` and
   finishes that draft. A publish that went through without an answer is
   therefore never repeated as a second track. If BeatStars refuses a reused
   draft, the target fails with "check your BeatStars studio" rather than
   making a new one.
8. **A running job can't be removed** (409; the row hides Remove): its
   platforms may still publish, leaving no record. Removing a finished one
   skips files Windows won't delete.

## FL Studio render (desktop)

`api/fl_studio.py` (local mode only) + `services/fl_render.py` +
`services/fl_package.py`. Upload → "Render from FL Studio" takes the Title,
BPM and Key fields and fills the MP3, Master and Stems slots. **If FL is
open, its current project is the one rendered** (after the page asks,
naming it from FL's title bar), as it is now, unsaved changes included.
Otherwise Windows' file picker chooses an `.flp` and Beatuploader opens it. Renders run one at a time as an `asyncio` task;
the page polls `GET /fl-studio/renders/{id}` and then downloads the files
into the browser (so a large stems zip passes through the webview once).

**FL's command line can't do this**: `FL64.exe /R` renders MP3/WAV but
ignores "Split mixer tracks". So the render drives FL's own export, the way
a producer would. Opening a project (FL closed):
1. Refuse if FL is already running.
2. Set FL's saved export settings (`HKCU\Software\Image-Line\FL Studio <NN>\General`)
   to the profile: WAV 32-bit float, MP3 320 kbps, 64-point sinc. FL reads
   these when its dialog opens; they're put back afterwards.
3. Launch FL with the project. Dismiss "Problems loading the project"
   (missing plugins) with Enter. The main window title gains the project
   name once it has loaded.
4. Ctrl+R → Windows' Save As (matched by class `#32770`, not its localized
   title) → `<out>\<project>.wav` goes into its focused file name box in one
   `WM_SETTEXT` and is read back, so keys the producer presses meanwhile can't
   change it. Typing it is only the fallback.
5. In "Rendering to…", MP3 and Split mixer tracks **don't** follow the saved
   settings, so they're clicked. Positions are measured on FL 2025's dialog
   and scaled to its real size. **LEDs are judged by colour change, never by
   a colour**: FL themes colour them differently (green by default). Each LED
   is sampled, clicked and sampled again with the cursor moved off it. No
   change means the click missed and the render stops; a duller colour means
   it was already on, so it's clicked back.
6. Start. FL creates every output empty, fills them, then deletes the ones
   with no audio; done = master and MP3 non-empty, no empty files, no
   change for 6 s.
7. **End FL's process, never through its save prompt**, so the project file
   is never written.

The open project (FL already running) uses steps 4–6 only: the producer's
own export settings apply (only WAV, MP3 and Split mixer tracks are ticked),
and **FL is left open**; a lingering render window gets `WM_CLOSE`.

Packaging (the producer's convention): MP3 and the `_Master.wav` mix become
`<name> [<bpm>bpm, <key>]`; stems keep FL's names; a copy of the WAV and the
stems go in `<name> [stems]/`, zipped as `<name> [stems].zip`.

## FL Studio companion (desktop)

A bubble pinned to FL Studio's bottom-right corner that renders the open
project and uploads it. `desktop/src-tauri/src/companion.rs` (the window),
`api/companion.py` (local mode only), `pages/companion.tsx`.

**Off in releases for now.** It's meant to become a supporter feature: the
`companion` feature flag (see Feature flags), `false` in `features.json`.
Without it there's no bubble or banner window and no tray item, and Settings
hides the bubble's switches (`useFeature("companion")`). The companion API
stays mounted either way (nothing calls it). The Upload page's own "Render
from FL Studio" is unaffected. For a dev build with it:
`BEATUPLOADER_FEATURES=companion`.

**The window.** A second Tauri window: borderless, transparent, always on
top, out of the taskbar and Alt+Tab. It loads `/companion` from the sidecar,
so, like the main window, it gets **no Tauri IPC**. The shell learns what it
should look like by long-polling `GET /api/companion/window` (raw HTTP with
the session secret, like the health check): `mode` (`collapsed` logo,
`hover` logo with the project name, `expanded` panel), `driving` and
`enabled`. The page sets the mode with `PUT /companion/window`. Every frame
(16 ms) a shell thread:
- shows the window only while `enabled`, not `driving`, FL's main window
  (class `TFruityLoopsMainForm`) is visible and not minimised, and the
  foreground window belongs to FL's process **or** to the companion (its own
  popups count, via the root owner);
- pins it 16 px in from FL's bottom-right corner, **always panel-sized**,
  and clips it with a window region to what the page shows (bubble, pill or
  panel, drawn from the bottom-right), so clicks around the bubble reach FL.
  The clip grows at once and shrinks only after the page's collapse
  animation (`SHRINK_DELAY`). **Don't resize the window per mode**: the
  window moves at once but the web view redraws a moment later, so the
  content visibly jumps;
- **never activates it**: it's shown and moved with `SetWindowPos(…
  SWP_NOACTIVATE)` (Tauri's `show()` would take focus from FL) and is
  `WS_EX_NOACTIVATE` except while expanded. Opening the panel takes focus,
  so typing works and a click back into FL (the foreground leaving the
  companion) sets the mode back to `collapsed`;
- **never paints a frame**: it's a plain `WS_POPUP`, and its messages are
  subclassed (`no_frame_paint`) so `WM_NCACTIVATE` goes on with
  `lParam = -1` and `WM_NCPAINT` is skipped. Otherwise activating it (a
  click on the panel) has Windows paint a title bar into it, which shows
  through the page's transparent edges.

**Out of FL's way while it's driven.** Every FL render, the Upload page's
too, sets `driving` before it touches FL's windows (`fl_studio.begin_render`;
the state is `services/companion_window.py`). `render_open_project` calls
`on_driven` once FL renders on its own, which clears it; opening a project
(FL closed) drives FL throughout, so it's cleared when the render ends, as it
is on any failure. The render clicks positions in FL's dialog and reads
pixels, so nothing may cover it or take focus then.

**The export banner.** So a producer whose cursor is taken over knows why,
the shell shows a second window (`/companion/banner`) while the window state
has an `export`: from a render's start until `EXPORT_LINGER` seconds after it
ends. It reads "Exporting <project>, this will only take a few seconds" over
a lilac fill that moves by phase (`driving`, then `rendering` once FL renders
on its own; FL doesn't report its progress, so the fill eases toward a stop
and completes only when done), then "Done! <project> is exported, so you
don't need to keep it open." (or that it failed). It sits top-centre on FL's window (the
main monitor before FL's window is up), is click-through
(`set_ignore_cursor_events`), never activated, and well above FL's export
dialogs, which open centred. The project is the `.flp` being opened, else the
one open in FL, else the title typed for a never-saved project.

**The form** is the bubble's own, apart from the Upload draft:
`GET/PUT /companion/form` (as typed: `<data_dir>/companion/form.json`) and
`PUT/GET/DELETE /companion/artwork` (one cover, kept for the next beat). It
remembers which `project` the per-beat fields were typed for; when FL has
another project open, the page resets title (to the project's name), BPM,
key and description (to the Settings template) and keeps tags, platforms and
genre.

**A run** (`POST /companion/runs`, then `GET /companion/runs/{id}`) is the
Upload page's open-project render (`fl_studio.begin_render`, shared, so still
one at a time), then an ordinary `UploadJob` made from the packaged files on
disk (moved; the cover copied), without passing them through the webview.
From then on it's the normal pipeline: the page follows the job through
`GET /uploads`. If it fails, the panel's button becomes "Retry upload"
(`POST /uploads/{id}/retry`, so only the failed platforms run again; also
on the main app's upload list); a failed render has no job yet, so its
"Try again" starts a new run.

**Turning it off:** the "Show bubble in FL Studio" pref (`companion_enabled`,
Settings and a tray checkbox). Changing it wakes the shell's long-poll, which
also keeps the tray's check mark in step.

## Frontend

- **Two builds.** `lib/target.ts::IS_DESKTOP`; website and desktop routes are
  separate trees in `App.tsx`.
  - Website: `/`, `/early-access`, `/privacy`, `/terms`, `/devlog`. Vercel Web
    Analytics runs here only. **Add a `pages/devlog.tsx` entry with every
    release.** `npm run build` prerenders each route to `dist/<route>.html`
    (`src/entry-server.tsx` + `scripts/prerender.mjs`, served by `cleanUrls`)
    so crawlers that don't run JavaScript can read it; the client then renders
    over it. Each page gets its title from `WEBSITE_PAGES` in `App.tsx` (also
    set on client navigation) and a canonical link to `www.beatuploader.app`;
    the home page also gets `SoftwareApplication` JSON-LD. A new website page
    goes in `WEBSITE_PAGES` and in `public/sitemap.xml`. Code that runs at
    import must not touch `document` or `window` on the website build.
  - Desktop: `/upload` (home), `/dashboard`, `/platforms`, `/library`,
    `/settings`. No analytics. No account UI in either build; the hosted
    API's account endpoints have no frontend.
- **Beta simple mode:** `SHOW_UNFINISHED` (`false`) hides every control that
  doesn't work yet. When a feature works, delete its gate.
- On desktop, `lib/api.ts` sends `X-Beatuploader-Session`, read from the
  `<meta name="beatuploader-session">` tag injected into `index.html`.
- **Upload page** reads in order: 1 Add files, 2 Details, then 3 Send to and
  the Upload button in a bar pinned to the window's bottom (`<PageBar>`, a
  slot the layout owns), beside the latest upload with the recent ones a click
  away. It fits a short window without scrolling. Upload is never disabled:
  pressed with something missing (MP3, a platform, a tag for BeatStars), it
  lists what's missing and marks those fields. Platforms that aren't connected
  show a Connect button that runs the same flow as the Platforms page
  (`components/connect-platform.tsx`). When FL Studio is installed, "Render
  from FL Studio" sits beside the drop zone and names the open project
  (polling `GET /fl-studio/open` every 4 s).
- **The Upload form is a draft that can't be lost.** `lib/upload-draft.tsx`
  owns it above the routes (switching pages keeps it) and mirrors every
  change to `/api/draft` (closing the app, a reload or a crash keeps it):
  each added file is copied into the data folder, fields save 400 ms after
  typing stops. On launch the draft is restored; restored files stay on disk
  and are read back only when Upload is pressed. Starting the upload clears
  it. If a copy fails, the page says the file wouldn't survive a restart.
  Restored files are marked "Saved copy · <time>", with a notice to drop
  re-exported files in, so an old export isn't uploaded by mistake.
- **The YouTube description starts as the producer's template**, as real,
  editable text (placeholders included; they're filled in at upload). A new
  draft holds `description: null` until the template loads, then takes it.
  While the field still matches the template it was filled with, saving a
  new template in Settings replaces it; once edited or emptied, it's the
  producer's. "Reset to template" puts the template back.
- **Re-uploads are confirmed.** If the title matches an earlier upload that
  reached any platform (`UploadOut.title`, from `payload_json`), Upload asks
  first: it would make a second listing and video, not replace them.
- **Navigation** is a 64px icon rail (`components/sidebar.tsx`) with the
  light/dark toggle at its foot.
- **Looks:** the app is soft material, light or dark, with a lilac accent
  (see `AGENTS.md`). `lib/theme.ts` follows Windows' setting until the
  producer picks one, then saves it through `/api/prefs`. The website is a light cut-paper collage (`pages/landing.css` under `.landing`, chrome in
  `components/site-chrome.tsx`, skies generated in `lib/collage-sky.ts`). The
  brand mark is the wave (`public/logo-wave.svg`); the app icon is the wave
  on a rounded dark tile (`desktop/src-tauri/app-icon.svg`, see
  `brand/README.md`).
- **Landing page = a download funnel.** The Download button is a plain link
  to the installer, never behind a form. Clicking it opens the "Download
  started" dialog: install steps that name SmartScreen's warning for the
  unsigned installer before it appears, and the YouTube-access request (the
  Google account, posted to the hosted waitlist with `source="download"`). The
  page ends with the early-release signup (`EarlyReleaseSignup`) for visitors
  not ready to download. The site doesn't link to the GitHub repo.
  `VITE_DOWNLOAD_URL` overrides the installer link; `VITE_DONATE_URL` unset
  hides the donate ask.
- **The demo video** (`public/demo.{webm,mp4}`) is rendered, not recorded:
  `tools/demo` drives the real desktop UI with mocked data on a virtual clock
  at 2x, then encodes AV1 + H.264 at 1920×1080, 60 fps. Re-render it when the
  Upload page changes.

## Security model

**Desktop:**
- The backend binds to 127.0.0.1 only. `LocalSessionMiddleware` rejects any
  `Host` other than `127.0.0.1:<port>` / `localhost:<port>` (DNS rebinding).
- Every `/api/*` request needs `X-Beatuploader-Session`, compared in constant
  time. OAuth callbacks are exempt; their signed `state` is the credential.
- The served UI has **no Tauri IPC**; only the bundled splash does. That
  includes the FL companion's window: the shell reads its state from the
  sidecar instead of taking commands from the page.

**Both modes:**
- Platform tokens are Fernet-encrypted at rest; the key is used as-is, never
  padded or derived. `PlatformOut` never exposes `*_encrypted` fields.
- Error responses never include exception text (`log.exception` + generic
  message).
- The desktop log never holds credentials: no sessions, tokens, passwords or
  env vars, and no request URLs. `httpx`, `httpcore` and the Google client
  libraries log at WARNING (`desktop._URL_LOGGERS`), because BeatStars'
  pre-signed upload links and YouTube's resumable upload links are
  credentials. Producers may share this file.
- Every user-controlled string has a `max_length`; uploads are checked
  against an extension allowlist and per-role size limits.
- OAuth `state` JWTs carry a nonce and short `exp`. Platform-connect state
  (`services/platforms/_oauth_state.py`) carries `uid` and `provider`, and is
  only accepted for that provider; hosted sign-in state carries
  `purpose=signin`. Don't confuse them in callbacks.
- Every OAuth platform returns to one route, `GET
  /platforms/{provider}/callback`: it refuses non-OAuth providers, checks the
  state, calls the connector's `complete_authorize` and saves the connection
  with `_upsert_connection` (which BeatStars' password connect uses too).

**Hosted only:** bcrypt directly (not passlib), constant-time login, JWTs
older than `password_changed_at` rejected (keep `iat`), CORS with explicit
origins only.

## Hosting & infrastructure

| Piece | Where | Notes |
|---|---|---|
| Website | Vercel (Hobby), root `frontend/` | `www` is primary; the apex redirects. |
| Installer + update feed | GitHub Releases | Built by `desktop-release.yml`. |
| Hosted API (legacy) | Render free web service `beatuploader-api` (Docker) | `api.beatuploader.app` |
| Hosted DB (legacy) | Neon Postgres, project `misty-voice-04631137`, branch `production` | Linked via `.neon` (gitignored). |
| Email | Resend | Hosted transactional mail. |
| `hello@beatuploader.app` | Cloudflare Email Routing → owner's Gmail; Gmail "Send mail as" over Resend SMTP | |
| DNS | Cloudflare, every record **DNS-only (grey cloud)** | Proxying breaks Vercel/Render TLS and OAuth redirects. |

- **Use Neon's direct host, not `-pooler`**: the pooler breaks asyncpg's
  prepared statements. Render's `DATABASE_URL` is set by hand.
- `db._async_database_url` picks SSL by host shape (single-label host → TLS
  without verification, public host → verified, localhost → none). Keep it.
- Render's free tier blocks outbound SMTP, so `send_email` uses Resend's HTTPS
  API when `SMTP_HOST` is `smtp.resend.com`. It has no persistent disk and no
  `preDeployCommand`, so migrations run on boot.
- The Docker image is `mcr.microsoft.com/playwright/python:v1.49.0-noble`
  (Python ≥ 3.11 is required); Playwright is pinned `>=1.49,<1.50` to match it.
- Gmail "Send mail as" uses its own Resend key (`gmail-send-as`). If sends
  hang with nothing in Resend's log, re-enter it in Gmail.

Step-by-step deployment: `DEPLOY.md`.

## Hosted mode (legacy)

The default when `LOCAL_MODE` is unset: a multi-user API with JWT accounts on
Postgres, Google sign-in, and email. **Don't build new features on it.** The
one part in use is the waitlist (`POST /api/waitlist`,
`GET /api/waitlist/count`), fed by the website's download form, the desktop
app's YouTube access request (`source="app"`) and `/early-access`. During the
beta it's also the list of emails waiting for YouTube tester access. New
addresses notify the owner at `WAITLIST_NOTIFY_TO`; tester requests
(`download`, `app`) also get a short note from hello@. An address's first
tester request (`tester_requested_at`) sends both even when it's already on
the list, e.g. from `/early-access`; any other repeat sends nothing, and the
response is the same 204 either way. Both are sent as background tasks. Render deploys `main` automatically, so a new `source` must
be merged before a desktop release that sends it.

Google Cloud: YouTube Data API v3 with scopes `youtube.upload` and
`youtube.readonly` (plus `openid email profile` for hosted sign-in). The
hosted client is a **Web application**; the desktop client is a separate
**Desktop app**. The project is in **Testing** mode: only listed test users
can connect, and refresh tokens expire after 7 days.

## Known gaps

Roughly by impact.

- **Google OAuth verification.** Until it's done, YouTube works only for test
  users and needs reconnecting weekly (review takes 4–6 weeks).
- **Real YouTube upload from the desktop app** not yet confirmed live (the made video is verified locally).
- **Windows code signing.** The installer is unsigned, so SmartScreen warns.
- **`VITE_DONATE_URL`** isn't set in Vercel, so donate links are hidden.
- **No worker queue**: quitting loses in-flight uploads (they're marked
  failed on the next start, so they can be retried).
- **More platforms**: SoundCloud needs credentials; the rest aren't started.
- **macOS build**: possible, but the shell's dev path assumes `.venv/Scripts`.
- **FL Studio render:** it reuses the project's own Mode and Tail, and the
  open-project path the producer's own bit depth and resampling; dialog positions are measured on FL 2025 (other versions
  may need re-measuring); FL's own window titles are matched in English.
  The companion finds FL's main window by its class name, seen on FL 2025
  only.
- **"Start with Windows" outlives an uninstall**: the uninstaller doesn't
  remove the startup entry it may have left.
- **Hosted only:** Redis-backed rate limiter before multiple workers; object
  storage instead of local disk; HttpOnly cookies if user HTML ever ships;
  billing (`User.plan` isn't enforced).
