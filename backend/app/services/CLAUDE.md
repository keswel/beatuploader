# Services: upload pipeline and FL Studio rules

How these work, for people: `ARCHITECTURE.md`, "An upload, start to finish"
and "FL Studio". Connector rules: `platforms/CLAUDE.md`.

## Upload pipeline (`jobs.py`, `api/uploads.py`, `storage.py`)

- **Keep the producer's file names.** Files are stored as
  `storage/{user_id}/{job_id}/{role}/<original name>`; connectors upload under
  that name and BeatStars shows it. Per-role extensions and size limits are
  `storage.ROLE_LIMITS`.
- **There is no worker queue**: `start_job` runs a job as an `asyncio` task,
  so quitting loses it. A job no worker will finish must never stay
  `queued`/`uploading`: `recover_interrupted_jobs` (at startup) and the
  worker's catch-all (`_fail_unfinished`) fail its unfinished targets with a
  message that says to check the platform before retrying.
- **Mid-upload writes (progress, a draft id, a rotated session) use their own
  short-lived session and a targeted UPDATE**, never the job's session. A
  failed write there would leave the job's session needing a rollback, its
  final commit would fail, and a published beat would be recorded as failed.
- Progress is written only when the percentage moves a whole point or the
  detail line changes. `job.progress` averages the targets.
- Re-encrypt returned session data onto the connection **after** the
  success/failure decision, so a failed save can't fail a published target.
- Delete a job's stored audio, stems and video only once **every** platform
  has the beat. Keep the cover art (the upload list shows it) until
  `artwork_cleanup` clears it `MAX_AGE_DAYS` later, at startup. While any
  platform has failed, keep everything.
- **The description is the YouTube description.** Set `meta.description` for
  YouTube only, rendered after BeatStars so `{beatstars_link}` resolves. Fill
  placeholders with `limits.fill_placeholders` only; **never `str.format`** (it
  breaks on braces producers really type). `""` means no description; only
  `None` falls back to the Settings template. Never invent one.
- **Retry re-runs only the failed platforms.** Done targets keep their
  `external_id`/`public_url` and are skipped, so a beat is never published
  twice; a done BeatStars target still fills `{beatstars_link}`. Nothing
  failed → 409. Claim the job with one conditional UPDATE
  (`status NOT IN (queued, uploading)`) so two retries start one worker.
  Validate the stored payload first, with `context={"stored": True}` (it was
  accepted under the rules of its day).
- **Drafts are finished, not repeated.** Every reset of a target goes through
  `keep_draft` (`recover_interrupted_jobs` too), so a retry gets
  `meta.draft_id` back. `uploads._serialize` strips `draft_id`: YouTube's is
  an encrypted upload-session link, a credential.
- **A beat is published exactly once, whatever breaks.**
  `tests/test_publish_exactly_once.py` fails or quits an upload at every
  step, recovers and retries, and asserts one publish per platform and no
  remade draft. A new step where a platform does something (creates,
  uploads, publishes) gets a step there.
- **A running job can't be removed** (409): its platforms may still publish.
  Removing a finished one skips files Windows won't delete.
- JSON columns: reassign (`job.targets = dict(targets)`), never mutate in
  place.

## FL Studio render (`fl_render.py`, `fl_package.py`, `api/fl_studio.py`)

Local mode only. Renders run one at a time.

- `FL64.exe /R` ignores "Split mixer tracks", so the render drives FL's own
  export dialog. Everything below is about doing that safely.
- **Never hardcode what one machine looked like** (theme, language, scale,
  version). Judge by change or by the user's own state.
- **Judge an export LED by its colour changing, never by a colour.** FL themes
  colour LEDs differently (green by default). Sample, click with the cursor
  moved off, sample again: no change means the click missed (stop); duller
  means it was already on (click it back). A confirmed click is remembered as
  that theme's off/on pair (`local_state.fl_led_colours`); a later render
  skips the click for an LED in a remembered lit colour, and falls back to
  clicking for any colour it doesn't recognise (a new theme) or that two
  remembered themes disagree on. A missing output forgets them all.
- Dialog positions are measured per FL version (`_LAYOUTS`: FL 2025 433 x
  611, FL 2026 433 x 632) and **scaled to the dialog's real width**. Never
  use raw pixel offsets. The dialog's shape picks the layout; any other
  shape is an unknown layout: stop (`_check_layout`), don't click blind. A
  new FL version gets its own measured entry, so older ones keep working.
- **Check nothing covers a point before reading or clicking it**
  (`_check_uncovered`): the screen, not the dialog, gets the read or click.
- Match Save As by class (`#32770`), not by its localised title. Set the file
  name with one `WM_SETTEXT` and read it back, so keys pressed meanwhile can't
  change it; typing is only the fallback.
- **Opening a project (FL closed):** refuse if FL is running; set FL's saved
  export settings (`HKCU\Software\Image-Line\FL Studio <NN>\General`) to the
  profile (WAV 32-bit float, MP3 320 kbps, 64-point sinc) and **put them back
  afterwards**; dismiss "Problems loading" with Enter; at the end **end FL's
  process, never through its save prompt**, so the project file is never
  written.
- **The open project (FL running):** the producer's own export settings apply
  (only WAV, MP3 and Split mixer tracks are clicked), and **FL is left open**.
  A lingering render window gets `WM_CLOSE`.
- In the dialog, WAV, MP3 and Split mixer tracks are clicked: MP3 and Split
  don't follow the saved settings. On FL 2026 "Include: Master" is clicked
  too, after Split (greyed out until then): off, there's no `_Master.wav`.
- **Check that each step happened; never wait a guessed time.** Read an LED
  once it has held still (`_settled_patch`), wait for a click to change it,
  wait for FL to go idle (`_wait_idle`) after opening a project.
- Done = master and MP3 non-empty, no empty files, and FL has closed them
  (`_closed`). FL creates every output the moment it starts: no files within
  30 s = it never started; files but no master or MP3 = that option is off.
  Both fail at once.
- **Set the companion's `driving` state before touching FL's windows**
  (`fl_studio.begin_render`; the state is `services/companion_window.py`). The
  render clicks positions and reads pixels, so nothing may cover FL or take
  focus. `render_open_project` calls `on_driven` once FL renders on its own;
  any other end clears it too.
- Packaging is the producer's convention: MP3 and `_Master.wav` become
  `<name> [<bpm>bpm, <key>]`; stems keep FL's names; a WAV copy and the stems
  go in `<name> [stems]/`, zipped as `<name> [stems].zip`.

## Sharing with friends (`collab/`, `api/collab.py`)

How it works, for people: `ARCHITECTURE.md`, "Sharing with friends".

- **Nothing connects until the producer turns sharing on**, and turning it off
  disconnects. The privacy page promises it.
- **Never overwrite a version.** A share is a new version in a new folder
  (`_new_folder`), and "working on it" marks never block: that's how friends
  can't clash.
- **Trust nothing a peer sends.** Everything goes through `records.verify`,
  and a request from someone who isn't a friend or a track member gets
  `{"ok": False}`. A new record field gets a limit, a new request the same
  check, both with a test in `tests/test_collab.py`.
- Only `iroh_transport.py` touches the network; tests and the sandbox use
  `LocalNetwork`.
- A change to what peers send each other must still work with the versions
  friends are running, or change `ALPN` so the two don't talk past each other.

Known limits (also in `ARCHITECTURE.md`, Known gaps): FL's window titles are
matched in English, and the dialog is measured on FL 2025 and FL 2026 only.

---

Keep this file current: when a change adds a rule here or makes one wrong,
edit it in the same change. One imperative bullet with its reason, in the
style above; change or delete the old line rather than adding another.
