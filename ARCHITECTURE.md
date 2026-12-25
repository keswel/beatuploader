# Architecture

How Beatuploader fits together, and why it's built the way it is. This is
written for people. The rules agents follow while changing the code live in
the `CLAUDE.md` file of each area (listed in `AGENTS.md`); this document links
to them instead of repeating them.

It describes the current state only. When a change makes something here
wrong, the same change fixes it.

## What Beatuploader is

A free, donation-supported tool for independent producers: connect BeatStars
and YouTube once, then upload each beat to every platform in one go.

It's a **Windows desktop app**. Everything runs on the producer's machine and
**nothing is stored on our servers**: no credentials, no files, no accounts.
`beatuploader.app` only markets the app and serves the installer. An older
hosted backend handles the waitlist and download notifications (see [Hosted mode](#hosted-mode-legacy)).

## The pieces

```
beatuploader.exe (Tauri shell)            window, tray, single instance, updater
 └─ backend/beatuploader-backend.exe      the sidecar: PyInstaller build of backend/app/desktop.py
     └─ serves frontend/dist-desktop      the UI, same origin: http://127.0.0.1:<port>/
```

| Folder | What |
|---|---|
| `desktop/` | The Tauri v2 shell in Rust. `src-tauri/src/main.rs` is startup, tray and updater; `companion.rs` the FL companion's windows; `splash/` the bundled splash page. `README.md` covers building it. |
| `frontend/` | Vite + React 19 + Tailwind v4, built twice: `npm run build` → `dist/` (the website) and `npm run build:desktop` → `dist-desktop/` (the app UI). |
| `backend/` | FastAPI + async SQLAlchemy 2.0 + Alembic. `app/desktop.py` starts the sidecar; `desktop.spec` is its PyInstaller build. |
| `.github/workflows/desktop-release.yml` | Builds and publishes a release when a `v*` tag is pushed. |
| `render.yaml`, `DEPLOY.md`, `neon.ts` | The hosted (legacy) infrastructure. |
| `tools/demo/` | Renders the website's demo video from the real UI. |
| `tools/screens/` | How the website's FL companion screenshots are taken. |

## The desktop app

### A launch

1. The shell picks a free loopback port and a random per-launch session
   secret.
2. It starts the sidecar with `BEATUPLOADER_PORT`, `BEATUPLOADER_SESSION` and
   the YouTube OAuth client. That client is compiled into the shell from
   `BEATUPLOADER_YOUTUBE_CLIENT_ID/SECRET` at build time.
3. It shows the bundled splash until `GET /health` answers (or why the
   sidecar couldn't start), then loads
   `http://127.0.0.1:<port>/upload` and starts the FL companion's window.
4. Closing the window hides it to the tray; tray → Quit exits.

The sidecar exits as soon as its stdin closes. The shell holds that pipe, so
the backend can never outlive the shell and keep files locked that an update
needs to replace. The sidecar also runs in a kill-on-close Windows Job Object
(`job.rs`), so what it starts (ffmpeg, an FL Studio it opened to render) ends
with it: when the shell stops it, when the shell crashes, and when the
sidecar itself stops (the job closes with it). The browser it opens for a sign-in is the
exception: it's started outside the job, so quitting never closes it.

If the sidecar exits later on its own (a crash, the antivirus), the shell
brings back the splash with "Beatuploader's engine stopped" and a Restart
button. Restart starts a new sidecar, on a new port with a new session, and
loads the app again. The FL companion's windows don't follow a restart: they
work again from the next launch.

Started with `--hidden` (the "Start with Windows" entry), the app opens in the
tray only. The sidecar writes that entry (`services/autostart.py`, under
`HKCU\…\Run`) when the setting changes. The shell gives it its own path as
`BEATUPLOADER_SHELL_EXE` in release builds only, so a dev build never
registers itself. In a debug build the shell runs `python -m app.desktop`
from the repo's venv instead of the bundled sidecar.

### Where the data lives

The sidecar runs in **local mode** (`LOCAL_MODE=true`, set by
`app/desktop.py`). Everything is in `%APPDATA%\Beatuploader\`:

| What | Where |
|---|---|
| Database (SQLite, migrated on every start) | `beatuploader.db` |
| Uploaded files | `storage/` |
| Logs: `backend.log` (sidecar), `shell.log` (shell), each rotated at a few MB | `logs/` |
| The Upload page's draft | `draft/` |
| UI preferences | `prefs.json` |
| The FL companion's form and cover | `companion/` |
| Files on their way from a friend | `collab/` |
| FL Studio's render-dialog colours, learned per theme | `fl_leds.json` |

Tracks shared with friends are the producer's to use, so they're in
`Documents\Beatuploader\<track>\v3 Sam\` (`SHARED_DIR` overrides it).

The logs never leave the PC, and they never contain credentials or request
URLs, so producers can share them when asking for help.

The key that encrypts platform tokens is kept in **Windows Credential
Manager** (`keyring`, service `Beatuploader`, `app/local_secrets.py`), with a
file fallback only when the vault isn't available.

There are **no accounts**. The backend has one implicit local user, made at
startup so two windows' first requests can't race to create it; of the
account API only `GET/PATCH /api/auth/me` exists. The user's `handle` is the
producer's display name: connecting BeatStars fills it from their BeatStars
username unless they already set one.

**The page's own storage doesn't survive a restart.** Each launch gets a new
port, so `localStorage` and IndexedDB start empty. Anything that should
persist goes through the sidecar (`/api/draft`, `/api/prefs`), which writes
files in the data folder. Saved preferences are also injected into
`index.html` as `<meta>` tags, so the very first paint is already in the
right theme. The UI is served from the backend's own origin, so CORS is off.

### What's bundled

- **ffmpeg** comes from the pinned `imageio-ffmpeg` package (a GPL build, run
  as a separate process) and makes the YouTube video.
- **Playwright is left out** of the build, so the app uses only the BeatStars
  HTTP connector.
- **iroh** (the `iroh` package's library, 15 MB unpacked) connects friends'
  PCs. It's loaded only once sharing is on.
- The installer is NSIS, per-user, no admin rights, about 53 MiB (ffmpeg is
  about 27 MiB of that).

### Feature flags

`desktop/features.json` says which optional features a build has, for example
`{"companion": false}`. The shell reads it **when it's compiled**, so nobody
can switch a feature on by editing a file on their PC. For one build,
`BEATUPLOADER_FEATURES` overrides it (`companion` on, `-companion` off,
comma-separated). The shell passes the result to the sidecar, which serves it
at `GET /api/features`; the page reads it with `useFeature(name)`, which is
off until it loads. A supporter build would be the same code with a feature
on, plus its own update feed (otherwise updating from the public feed would
replace it with the public build).

### Sandbox

`beatuploader --sandbox` runs the whole app against fake BeatStars and
YouTube, so an agent or a test can run the real upload pipeline without an
account or a publish. No platform is contacted and nothing is sent to us.
Other flags: `--sandbox-dir
<folder>` (the data folder; the default is a new one in `%TEMP%`, and reusing
a sandbox's folder keeps its data) and `--sandbox-fail <modes>`. Add
`--hidden` for no window. It runs beside the real app, not instead of it.

- **It can't touch real data.** The shell and the backend each refuse the
  real data folder, a folder around or inside it, and any other folder that
  already has files, unless the sandbox made it (a `.sandbox` marker). The
  encryption key lives in that folder, never in Credential Manager. The shell
  skips the single-instance check, the updater, "Start with Windows" and the
  YouTube credentials.
- **No real connector is reachable.** In the sandbox the registry holds only
  fakes (`services/platforms/sandbox.py`), and the routes that would sign in
  or send something (connecting YouTube, the BeatStars login, the YouTube
  tester request) answer from the sandbox instead. A rule test lists every
  backend file that can reach the network, so a new one has to answer for it.
  Fake publish links end in `.invalid`.
- **Both platforms start connected.** Each fake has a mode: `ok`, `slow`,
  `expired` (the connection is flagged for reconnecting), `unreachable` (the
  target fails, the connection stays), `refused` (fails after the draft
  exists, so a retry finishes it) or `crash` (the generic error). Set them at
  launch (`--sandbox-fail beatstars=expired,youtube=slow`) or at any time with
  `PUT /api/sandbox/mode`. `GET /api/sandbox` lists what was "published" with
  its files' sizes, and `POST /api/sandbox/reset` puts every platform back to
  `ok` and connected and clears that list; uploads and the library stay, so
  relaunch with a new folder for a clean slate. These routes exist only in the
  sandbox.
- **There's a friend, Sam**, a second node in the same process
  (`services/collab/instance.py`) who accepts every request. `GET
  /api/sandbox` has their code and `POST /api/sandbox/friend/share` makes them
  share a version. iroh is never loaded.
- **Finding it.** The sidecar writes `sandbox.json` (URL, session secret,
  folder, pid) into the data folder and removes it when the shell ends (a
  killed process leaves it behind, so check the pid). The
  window title and a banner in the app say it's a sandbox.
- **Launching it from a script**: pass `--sandbox-dir <folder>` so the folder
  is known, then poll `<folder>/sandbox.json` and `GET /health` (the file is
  written before the server answers; check its pid). A refused or failed
  launch ends the shell with the reason on stderr and in
  `%TEMP%\Beatuploader-sandbox-error.txt` (a release build has no console, so
  stderr only helps when the launcher redirects it): exit code 2 for bad
  flags or folder, 3 when the app couldn't start.
- **FL Studio is the exception**: a render is not faked. It runs on this PC and
  publishes nothing, but it opens the real FL Studio, and rendering a project
  FL has closed temporarily changes FL's saved export settings (see "FL
  Studio"). Don't render in a sandbox unless that is what's being tested.

### Updates and releases

The app checks for updates on launch and from tray → "Check for updates",
using `tauri-plugin-updater` and the `latest.json` of the latest GitHub
release. Install downloads the update first, so a failed download stops
nothing. If an upload or FL Studio render is running (`GET /api/activity`),
it asks before stopping it ("Install anyway" / "Later"). Only then does it
stop the sidecar and run the installer.

Pushing a `v*` tag runs `desktop-release.yml`, which:

1. checks the tag matches the version in `tauri.conf.json`, `Cargo.toml` and
   `desktop/package.json`;
2. builds the UI, the sidecar and the shell, and signs the update;
3. publishes the release and `latest.json`;
4. uploads the installer again as `Beatuploader-setup.exe`, the fixed name
   the website links to.

So **publishing a release is shipping the update to every install.** The
steps and the things that can go wrong are in the `release` skill
(`.claude/skills/release/SKILL.md`). Two facts worth knowing:

- The update signing key is `~/.tauri/beatuploader-updater.key`, stored as
  the repo secret `TAURI_SIGNING_PRIVATE_KEY`. If it's lost, no install can
  update again.
- The repo has to stay public, so release downloads work without signing in.

After an update, Windows may keep showing the old icon in the taskbar and on
shortcuts: it caches the icon of the Start menu shortcut by path (matched by
the app ID `app.beatuploader.desktop`). New installs aren't affected.

## Security

On the desktop:

- The backend listens on 127.0.0.1 only, and refuses any request whose `Host`
  isn't its own loopback address (this blocks DNS rebinding).
- Every `/api/*` request must carry the per-launch secret in
  `X-Beatuploader-Session`. The page gets it from a `<meta>` tag injected into
  `index.html`. OAuth callbacks are the exception: their signed `state` is the
  credential.
- The pages the sidecar serves have **no access to Tauri's IPC**; only the
  bundled splash does, and its one command (Restart) refuses any other
  page. The FL companion's windows are pages too, so the shell
  reads their state from the sidecar instead of taking commands from them.
- Sharing with friends is the one thing that listens beyond this PC, and only
  once it's turned on. Someone who isn't a friend or a member of a shared
  track can only ask to be friends. Everything a peer sends is validated: only
  signed records count, and a file name must be a plain `.wav` or `.mp3` name,
  so it can't leave its folder or be a program.

Everywhere:

- Platform tokens are encrypted at rest (Fernet) and never sent to the page.
- Errors never include exception text; the details go to the log.
- Every user-typed field has a length limit, and uploaded files are checked
  against an extension allowlist and per-role size limits.
- OAuth `state` tokens are short-lived and carry a nonce. A platform-connect
  `state` is accepted only for the platform it was made for, and is distinct
  from the hosted sign-in `state`.
- Every OAuth platform returns to one route, `GET
  /platforms/{provider}/callback`.

Hosted only: bcrypt password hashes, constant-time login, tokens issued before
a password change are rejected, and CORS allows explicit origins only.

Rules: `backend/CLAUDE.md` (Security), `desktop/CLAUDE.md`.

## An upload, start to finish

An upload is one `UploadJob` per beat with up to five files: the tagged MP3
(required), the master, stems, cover art and a video. The code is
`api/uploads.py` and `services/jobs.py`; the rules for changing it are in
`backend/app/services/CLAUDE.md`.

1. **Stored.** `POST /api/uploads` saves the files under
   `storage/{user}/{job}/{role}/` with the producer's own file names
   (BeatStars shows them), and keeps the request (`UploadCreate`) as
   `payload_json` for retries.
2. **Run.** The job runs as an `asyncio` task in the sidecar. There's no
   separate worker, so quitting the app stops it. On the next start, jobs left
   unfinished are marked failed with a note saying to check the platform
   before retrying.
3. **Each platform in turn.** BeatStars goes first, so its link can fill
   `{beatstars_link}` in the YouTube description. Each connector reports
   progress, written to the database only when it moves a whole point.
   Uploads to the same BeatStars account take turns.
4. **Results.** Any success creates a `Beat`. Once every platform has the
   beat, its audio, stems and video are deleted. The cover art stays for the
   upload list until 90 days after that (`services/artwork_cleanup.py`, at
   startup; the list then shows its placeholder). While any platform has
   failed, everything is kept for Retry.
5. **Watching.** The UI polls `GET /uploads` every 2 s while a job runs.
6. **Retry** (`POST /uploads/{id}/retry`) runs only the platforms that failed.
   A finished platform is never uploaded to twice, and a BeatStars draft from
   the first attempt is finished rather than created again. A YouTube upload
   the app quit during is checked first: if YouTube already has the video,
   it's recorded, not uploaded again. A running job can't be removed.

The upload's description is the **YouTube** description. It starts as the
producer's template from Settings, with placeholders (`{title}` `{bpm}`
`{key}` `{tags}` `{beatstars_link}`) that are filled in when it uploads.

## Platforms

Connectors are in `backend/app/services/platforms/`: one file per platform,
listed in `registry.py`. A platform that needs credentials we don't have
reports `configured: false`; during the beta the UI hides those everywhere,
through one hook (`usePlatforms()` in `frontend/src/lib/platforms.ts`, the only
way the UI gets the list).

| Platform | Status |
|---|---|
| YouTube | Working. Videos are uploaded **private**. |
| BeatStars | Working, verified live from the desktop app. |
| SoundCloud | Built, not live: needs app credentials, which need an Artist Pro account. |
| Spotify / Audiomack / Bandcamp | Not started (names only). |

The full rules for each connector are in
`backend/app/services/platforms/CLAUDE.md`. The essentials:

**YouTube** only accepts video, so without one the app makes it: the cover
art (or black) as a 1920×1080 still over the master WAV, or over the MP3 when
there's no WAV. Only a sign-in Google actually refuses asks the producer to
reconnect (Platforms then shows Reauthorize); a network problem just fails
the upload. A connection dropped mid-upload resumes the upload session
instead, which also picks up a video that finished while its answer was lost.
The upload session's link is saved on the job (encrypted, never shown to the
page) before the video goes up, so after a quit or crash, Retry asks YouTube
whether that upload finished. Finished: the video is recorded. Unfinished or
expired: it uploads afresh. No answer: Retry fails and can be pressed again.

**Connecting YouTube.** Google blocks sign-in inside embedded web views, so
Connect opens the system browser and the app waits until the connection
appears. This needs a Google OAuth client of type **Desktop app**. While the
Google app is in **Testing** mode, only listed test users can connect, and
their sign-in expires after 7 days, so they reconnect weekly. Anyone else gets
Google's "has not completed the Google verification process" page, so the app
first asks for their Google account:

- Until they've asked, the Upload page's YouTube toggle reads "Request
  access" and opens a small form, and a one-time welcome dialog
  (`components/welcome-dialog.tsx`) asks the same; both use
  `components/youtube-access.tsx`.
- The form goes to the sidecar (`POST /platforms/youtube/access-request`,
  rate-limited), which forwards it to the hosted waitlist (`WAITLIST_URL`)
  with `source="app"`, waiting up to 75 s for the free host to wake up. Only
  on success does it save `youtube_access_email` and
  `youtube_access_requested_at` in the prefs; the toggle then shows the
  normal Connect.
- **This is the only user data the app ever sends us**, and only when the
  producer presses Request. "Email us from Gmail instead" sends nothing.
- The owner adds the account under Google Auth Platform → Audience → Test
  users, in the project that owns the release's client ID.

**BeatStars** signs in with email and an SMS code, in the app's own dialog. A
mistyped code can be retyped (3 tries per SMS); BeatStars limits how many
codes an account gets per day. Its sign-in rotates on every use, which is why
uploads to one account take turns and why the app saves the new sign-in the
moment it changes.

### What each platform accepts

The rules live in one place, `backend/app/schemas/limits.py`, with a
hand-kept copy for the UI in `frontend/src/lib/limits.ts`.

| | YouTube | BeatStars | Beatuploader allows |
|---|---|---|---|
| Title | 100 characters | 60 characters | **60**: one title goes everywhere |
| Tags | 500 characters in total (a comma between tags, quotes around a tag with a space) | the first 3 tags of 2–25 characters | YouTube's 500; BeatStars gets its first 3 that fit |
| Description | 5000 UTF-8 **bytes** | not sent | 5000 bytes once placeholders are filled, keeping 128 characters per `{beatstars_link}` |

An upload outside these is refused before anything uploads, with a message
naming the limit; the FL companion's runs are checked the same way before FL
renders. In the form, the title, key and genre stop at their limits, tags
BeatStars won't get are greyed with the reason on hover, and over-limit tags
or descriptions are listed under "Before you upload". A Retry of an older
upload isn't re-checked, and the connectors still trim to fit.

## FL Studio

Both features are desktop-only. Rules for changing them:
`backend/app/services/CLAUDE.md` and, for the companion's windows,
`desktop/CLAUDE.md`.

### Render from FL Studio

On the Upload page, "Render from FL Studio" takes the Title, BPM and Key and
fills the MP3, Master and Stems slots. If FL is open, its current project is
rendered as it is now, unsaved changes included (the page asks first, naming
it from FL's title bar). Otherwise the producer picks an `.flp` and the app
opens it, which needs the install: the newest FL edition in Windows'
uninstall list (a custom folder too), else under
`Program Files\Image-Line`. Renders run one at a time; the page polls
`GET /fl-studio/renders/{id}` and then downloads the files. Code:
`api/fl_studio.py`, `services/fl_render.py`, `services/fl_package.py`.

**Why it drives FL's own window.** FL's command line (`FL64.exe /R`) can
render MP3 and WAV but ignores "Split mixer tracks". So the app uses FL's
export dialog the way a producer would:

1. *(Opening a project only)* Refuse if FL is already running. Set FL's
   saved export settings to the profile (WAV 32-bit float, MP3 320 kbps,
   64-point sinc), to be put back afterwards. Start FL with the project and
   dismiss "Problems loading the project" (missing plugins).
2. Press Ctrl+R, and put the output path into the Save As box.
3. In "Rendering to…", tick WAV, MP3 and Split mixer tracks, and on FL 2026
   its "Include: Master" (off, a split render has no master). The dialog's
   positions were measured on FL 2025 and FL 2026, whose dialog is taller by
   that row, and are scaled to its real size (the dialog's shape picks the
   version; any other shape stops the render rather than clicking blind, and
   so does a window covering it); each option is checked by whether its light
   **changed** when clicked, since FL's themes colour them differently.
   That click also teaches the app the theme's on and off colours, so later
   renders leave an option that's already on alone instead of clicking it
   off and on again; a theme it hasn't seen is clicked and learned.
4. Press Start. FL creates every output empty, fills them, then deletes the
   silent ones; the render is done when the master and MP3 are there, nothing
   is empty, and FL has closed them all. No files within 30 s means the render
   never started, and a missing master or MP3 once there are files means its
   option is off: both stop the render at once with a message.
5. *(Opening a project only)* End FL without going through its save prompt,
   so the project file is never written. When the project was already open,
   FL is left open with the producer's own export settings.

The files are named the producer's way: MP3 and the `_Master.wav` mix become
`<name> [<bpm>bpm, <key>]`; stems keep FL's names; a copy of the WAV and the
stems go in `<name> [stems]/`, zipped as `<name> [stems].zip`.

### The FL companion

A bubble pinned to FL Studio's bottom-right corner that renders the open
project and uploads it or shares it with friends ("Sharing with friends"),
without opening the main window. Code:
`desktop/src-tauri/src/companion.rs` (the window), `api/companion.py`,
`frontend/src/pages/companion.tsx`.

It's behind the `companion` feature flag, on in releases. Without the flag
there's no bubble, no banner and no tray item, and Settings hides its
switches. The Upload page's own "Render from FL Studio" works either way. To
try a build without it: `BEATUPLOADER_FEATURES=-companion`.

**The window** is a second, borderless, transparent, always-on-top window,
hidden from the taskbar and Alt+Tab. It shows the `/companion` page, which
has three looks: the logo, the logo with the project name (on hover), and the
panel. The shell long-polls `GET /api/companion/window` to learn which look
to show (`mode`: `collapsed`, `hover` or `expanded`), whether it's `enabled`
and whether a render is `driving` FL, and every 16 ms keeps it
pinned 16 px in from FL's corner. It appears only while FL is the active app
(or the companion itself is), and only when FL's window is visible. It never
takes focus from FL, except while the panel is open so typing works; clicking
back into FL collapses it.

**Out of FL's way while it's driven.** Every render, the Upload page's too,
hides the bubble before touching FL's windows, because the render clicks
positions and reads pixels. While a render runs, a second window shows a
banner centred at the top of FL ("Exporting <project>, this will only take a
few seconds", with a lilac fill that eases forward, since FL doesn't report
progress; the phase moves from `driving` to `rendering` once FL renders on
its own), then "Done!" or the error, for `EXPORT_LINGER` seconds after. The
state lives in `services/companion_window.py`. The banner
ignores clicks and never takes focus.

**The form** is the companion's own, separate from the Upload page's draft:
`GET/PUT /companion/form` (saved as typed in
`<data_dir>/companion/form.json`) and `PUT/GET/DELETE /companion/artwork`
(one cover, kept for the next beat).
When FL has a different project open, the per-beat fields (title, BPM, key,
description) reset, while tags, platforms and genre carry over.

**A run** (`POST /companion/runs`, followed with `GET /companion/runs/{id}`)
is the same open-project render as the
Upload page's, then an ordinary upload made straight from the rendered files
on disk. From there it's the normal pipeline: a failed upload offers "Retry
upload" (only the failed platforms run again); a failed render offers "Try
again".

The producer can turn the bubble off in Settings or from the tray ("Show
bubble in FL Studio", the `companion_enabled` pref); changing it wakes the
shell's long-poll, so the two stay in step.

## Sharing with friends

Producers send each other tracks from FL Studio, PC to PC: the companion's
Share tab renders the open project and shares the MP3, WAV and stems, and
friends get them in a folder to drag into their own project. Code:
`services/collab/`, `api/collab.py`, `frontend/src/components/collab.tsx` and
`share-panel.tsx`, `pages/friends.tsx`. It comes with the `companion` flag.

It's **off until the producer turns it on**, and nothing connects before that.
Turning it on makes an Ed25519 key, stored encrypted like a platform token.
The public half is the producer's **friend code**. Two people are friends once
each has added the other.

**The connection** (`iroh_transport.py`) is [iroh](https://iroh.computer):
encrypted end to end and authenticated by the friend code. iroh's public
relays introduce the two PCs, which then connect directly; when their networks
don't allow that, the encrypted traffic goes through the relay. `node.py`
visits each friend every 20 s while they're online, backing off to every 5
minutes, and at once when something changes here.

**Nothing clashes, because nothing is edited.** Every share is a new version
(`v3 Sam`) with its own folder, so two people sharing at once both keep
theirs. "I'm working on it" is a mark the others see; it locks nothing, and
sharing a version clears it.

**What members tell each other** is signed records (`records.py`): the track
(its title and members, signed by whoever started it), versions and marks.
Members pass on each other's, so a version reaches everyone even if its author
has gone offline, and nobody can change or invent one. A new track is accepted
only from a friend, and versions only from the track's members.

**Files** come only when the producer presses Get files, from any online
member who has them. A dropped transfer resumes, and each file's SHA-256 is
checked before the version is moved into `Documents\Beatuploader`.

## The app

Desktop pages: `/upload` (home), `/dashboard` (Overview), `/platforms`,
`/library`, `/friends` and `/settings`, reached from a 64px icon rail with the
light/dark toggle at its foot. There's no account UI. During the beta, controls that
don't work yet are hidden (`SHOW_UNFINISHED` is `false`). When a page's data
can't be loaded, it says so and offers Retry instead of showing it as empty.
Rules for changing the UI: `frontend/CLAUDE.md`.

**The Upload page** reads in order: 1 Add files, 2 Details, then 3 Send to
and the Upload button in a bar pinned to the bottom of the window (`<PageBar>`,
a slot the layout owns), beside the
latest upload (earlier ones are a click away). It fits a short window without
scrolling.

- Upload is never greyed out. Pressed with something missing (the MP3, a
  platform, a tag BeatStars can use, a limit exceeded), it lists what to fix
  and marks those fields.
- Platforms that aren't connected show a Connect button that works like the
  Platforms page's (`components/connect-platform.tsx`).
- When FL Studio is installed, "Render from FL Studio" sits beside the drop
  zone and names the open project (`GET /fl-studio/open`, every 4 s).
- Uploading a title that already went up (`UploadOut.title`, from the stored
  request) asks first: it would make a second listing and video, not replace
  them.

**The draft can't be lost.** The form lives above the pages (switching pages
keeps it) and is mirrored to the sidecar as it changes, so closing the app, a
reload or a crash keeps it. Added files are copied into the data folder;
fields save shortly after typing stops. On launch the draft comes back;
restored files are marked "Saved copy · <time>", with a reminder to drop
re-exported files in, so an old export isn't uploaded by mistake. If a file
or the details can't be saved, the page says so. Starting the upload clears
the draft. If the saved draft can't be read at launch (after three tries),
it's left untouched for the next start: the page says so and saves nothing
that session.

**The YouTube description** starts as the producer's template, as real,
editable text: a new draft holds `description: null` until the template loads,
then takes it. While it still matches the template, saving a new template in
Settings replaces it; once edited or emptied, it's the producer's. "Reset to
template" puts the template back.

**Overview and Library counts** cover every row: `GET /api/stats` (uploads,
this week, beats, drafts, plays) and `GET /api/library/count?q=`, not the
lists, which are capped (`GET /uploads` returns the latest 100). The Library
loads 50 beats at a time, with "Load more" while there are more.

**The look** is soft material in light or dark, with one lilac accent. The app
follows Windows' theme until the producer picks one (`lib/theme.ts`), then
remembers it through `/api/prefs`. The
brand mark is the wave (`public/logo-wave.svg`); the app icon is the wave on a
rounded dark tile (`desktop/src-tauri/app-icon.svg`, see `brand/README.md`).

## The website

`beatuploader.app` (`/`, `/early-access`, `/privacy`, `/terms`, `/devlog`) is
the same frontend built for the web. It's a light cut-paper collage
(`pages/landing.css`, chrome in `components/site-chrome.tsx`, skies generated
by `lib/collage-sky.ts`). It uses Vercel Web Analytics; the app doesn't.

- **Readable without JavaScript.** `npm run build` prerenders every page to
  `dist/<route>.html` (`src/entry-server.tsx`, `scripts/prerender.mjs`, served
  by Vercel's `cleanUrls`), and the browser renders over it. Each page's title
  comes from `WEBSITE_PAGES` in `App.tsx`, with a canonical link to
  `www.beatuploader.app`; the home page also has `SoftwareApplication`
  structured data.
- **The landing page is a download funnel.** The Download button is a plain
  link to the installer. With JavaScript, a click offers YouTube access
  first. Skip starts the download immediately. Submitting the form posts
  to the waitlist with `source="download"`. The page ends with an early-release
  signup (`EarlyReleaseSignup`) for visitors not ready to download. The site
  doesn't link to the GitHub repo.
- **Fast first paint.** The typefaces are files in `src/fonts/` (`src/fonts.css`),
  not Google Fonts, so no page load contacts a third party; the prerender
  preloads the first screen's faces. The skies take about a second of noise
  maths each, so `paintSkyInWorker` computes them in `lib/sky.worker.ts`, only
  once a section is within 1200px of the screen, and the section shows its
  sky's two colours as a gradient until then.
- `VITE_DOWNLOAD_URL` overrides the installer link; without
  `VITE_DONATE_URL` the donate ask is hidden.
- **The devlog** gets an entry with every release.
- **The demo video** (`public/demo.{webm,mp4}`) is rendered, not recorded:
  `tools/demo` drives the real UI with mocked data on a virtual clock, then
  encodes AV1 and H.264 at 1920×1080, 60 fps.
- **The FL companion block** on the landing page (`public/companion-*`)
  shows a real run (`tools/screens/README.md`). The companion is in the free
  download, so the block has no "Supporter only" note; a test checks it
  stays out.

## Developing

- `npm run dev` (repo root) runs the hosted API and the website together;
  `dev:api` / `dev:web` run one. For the desktop app, see `desktop/README.md`.
- The backend dev port is **8001** (Windows leaves stale listeners on 8000):
  `BACKEND_BASE_URL=http://localhost:8001`, and in `frontend/.env.local`
  `VITE_API_BASE=http://127.0.0.1:8001/api`.
- Backend lint and tests: `cd backend && ruff check . && python -m pytest
  tests/`. Tests can't reach the network: `conftest.no_network` refuses any
  non-loopback lookup or connect. `test_codebase_rules.py` and
  `test_app_rules.py` check the repo's mechanical rules (the second builds the
  desktop app in a subprocess to inspect its routes); the models are checked
  against the migrations there too. `test_properties.py` (Hypothesis) checks
  description rendering, YouTube's metadata, upload limits and prefs updates
  over generated input; `test_publish_exactly_once.py` breaks an upload at
  every step.
- Frontend lint and tests: `cd frontend && npx eslint . && npm test` (ESLint
  runs only the repo's rules; Vitest, React Testing Library,
  jsdom). `*.desktop.test.tsx` runs as the desktop build, other `*.test.tsx`
  as the website; both mock `lib/api.ts` (`lib/api.test.tsx`, which tests it,
  stubs `fetch`), never the network.
- CI (`.github/workflows/ci.yml`) runs the backend, frontend and desktop jobs
  on Windows on every PR, each one group of `tools/check_all.py` (ruff and
  pytest; ESLint, Vitest, both builds and no analytics in the desktop bundle;
  `cargo check`); the `main` ruleset requires all three. A `backend-linux` job
  runs the backend group on Ubuntu too, so a Windows-only test without its
  `skipif` fails there instead of in an agent's Linux run. `npm run check`
  runs the same script locally, so a green run there means CI's checks
  passed. Off Windows it reports `cargo check` as not run (the shell's crate
  only builds for Windows) without failing.
  `protected-paths.yml` labels a PR `touches-rules` when it changes a path in
  `.github/protected-paths.txt`, deletes a test, or leaves a test file with
  fewer assertions; the same path list is an "ask" rule in the checked-in
  `.claude/settings.json`, so agents stop for the owner before editing one.
- `tools/harness_metrics.py` prints merged PRs, reverts, escaped bugs (issues
  labelled `escaped-bug`) and review catches (`review-catch`) per week; both
  labels have an issue template.
- `beatuploader --sandbox` is how to run the app without real accounts (see
  "Sandbox"); the `verify` skill uses it.
- `GET /health` is a liveness check; `/health/ready` also checks the
  database.
- Outside debug mode the backend refuses to start with weak secrets; in debug
  it only warns, so dev runs with no `.env`.

## Infrastructure

| Piece | Where | Notes |
|---|---|---|
| Website | Vercel (Hobby), root `frontend/` | `www` is primary; the bare domain redirects. |
| Installer and update feed | GitHub Releases | Built by `desktop-release.yml`. |
| Hosted API (legacy) | Render free web service `beatuploader-api` (Docker) | `api.beatuploader.app` |
| Hosted database (legacy) | Neon Postgres, project `misty-voice-04631137`, branch `production` | Linked via `.neon` (gitignored). |
| Email | Resend | Hosted transactional mail. |
| `hello@beatuploader.app` | Cloudflare Email Routing → the owner's Gmail; Gmail "Send mail as" over Resend SMTP | |
| DNS | Cloudflare, every record **DNS-only (grey cloud)** | Proxying breaks Vercel's and Render's TLS and the OAuth redirects. |

- **Use Neon's direct host, not the `-pooler` one**: the pooler breaks
  asyncpg's prepared statements. Render's `DATABASE_URL` is set by hand.
- The database connection picks its TLS mode from the host's shape: a
  single-label host (Render's private network) uses TLS without verification,
  a public host verified TLS, localhost none.
- Render's free tier blocks outbound SMTP, so email goes through Resend's
  HTTPS API when `SMTP_HOST` is `smtp.resend.com`. It has no persistent disk
  and no pre-deploy step, so migrations run when the service starts.
- The Docker image is `mcr.microsoft.com/playwright/python:v1.49.0-noble`
  (Python 3.11 or newer is required), and Playwright is pinned to
  `>=1.49,<1.50` to match it.
- Gmail's "Send mail as" uses its own Resend key (`gmail-send-as`). If sends
  hang with nothing in Resend's log, re-enter it in Gmail.
- Hosted, the rate limiter keys on Cloudflare's `CF-Connecting-IP`, since
  Cloudflare fronts the API.

Step-by-step deployment: `DEPLOY.md`.

## Hosted mode (legacy)

When `LOCAL_MODE` isn't set, the backend is a multi-user API with accounts on
Postgres, Google sign-in and email. **New features don't build on it.**

The hosted API handles the **waitlist** (`POST /api/waitlist`,
`GET /api/waitlist/count`). It's fed by the website's download dialog, the
app's YouTube access request (`source="app"`) and `/early-access`, and during
the beta it's also the list of people waiting for YouTube tester access.

- A new address notifies the owner (`WAITLIST_NOTIFY_TO`). A tester request
  (`download` or `app`) also gets a short note from hello@.
- An address's first tester request (`tester_requested_at`) sends both, even
  if it was already on the list (for example from `/early-access`); any other
  repeat sends nothing. The response is the same either way, and the emails go
  out in the background.
- Render deploys `main` automatically, so a new `source` must be merged before
  a desktop release that sends it.

The website sends a bodyless `POST /api/downloads/click` when it requests
the installer, including Skip and retry clicks. The hosted API checks the
origin and limits notices to five per IP every five minutes. It emails
`WAITLIST_NOTIFY_TO` in the background. The notification is independent of
signups and cannot block the installer. Direct GitHub downloads, updates and
browsers without JavaScript send no notice.

Google Cloud: the YouTube Data API v3, with scopes `youtube.upload` and
`youtube.readonly` (plus `openid email profile` for hosted sign-in). The
hosted client is a **Web application**; the desktop client is a separate
**Desktop app**. The project is in **Testing** mode.

## Known gaps

Roughly by impact.

- **Google OAuth verification.** Until it's done, YouTube works only for test
  users, who reconnect weekly. Review takes 4–6 weeks.
- **A real YouTube upload from the desktop app** isn't confirmed live yet
  (the generated video is verified locally).
- **Windows code signing.** The installer is unsigned, so SmartScreen warns.
- **`VITE_DONATE_URL`** isn't set in Vercel, so donate links are hidden.
- **No worker queue**: quitting loses in-flight uploads (they're marked failed
  on the next start, so they can be retried; a YouTube upload whose session
  expired before Retry can't be checked, so it uploads again).
- **More platforms**: SoundCloud needs credentials; the rest aren't started.
- **macOS build**: possible, but the shell's dev path assumes `.venv/Scripts`.
- **FL Studio render**: it uses the project's own Mode and Tail, and on the
  open-project path the producer's own bit depth and resampling. The dialog
  is measured on FL 2025 and FL 2026 (other versions may need re-measuring),
  and FL's window titles are matched in English. The companion finds FL's
  window by its class name, seen on FL 2025 and FL 2026.
- **Sharing with friends** needs a sender and a receiver online at the same
  time. It relies on iroh's public relays, which are free, rate-limited and
  without guarantees: a relay of our own is the fix if they become a problem.
  Stems go as FL renders them (32-bit WAV), often over 1 GB a version, so a
  slow upload takes a while. A track whose starter has left can't change who's
  in it. Not tested yet between two homes, only between two copies of the app
  on one PC.
- **The re-upload title check** sees only the latest 100 uploads (`GET
  /uploads` is capped), so an older duplicate title isn't flagged.
- **"Start with Windows" outlives an uninstall**: the uninstaller doesn't
  remove the startup entry.
- **Hosted only:** a shared (Redis) rate limiter before running several
  workers; object storage instead of local disk; HttpOnly cookies if user HTML
  ever ships; billing (`User.plan` isn't enforced).
