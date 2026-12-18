# Desktop shell: rules

Tauri v2 (Rust): `src-tauri/src/main.rs` (startup, tray, updater),
`companion.rs` (the FL companion's windows), `job.rs` (the sidecar's Job
Object), `src/features.rs`. `splash/` is the bundled splash page. Build and
run: `README.md`. How it fits together, for people: `ARCHITECTURE.md`, "The
desktop app". Check: `npm run check desktop` from the repo root (`cargo
check`). The served UI getting no IPC, the companion never taking focus and
build-time feature flags are also checked, in
`backend/tests/test_codebase_rules.py`.

## Never break these

- **The served UI gets no Tauri IPC**; only the bundled splash does. That
  includes the companion's windows: the shell reads their state from the
  sidecar (long-polling `GET /api/companion/window` with the session secret),
  it never takes commands from a page. Don't expose commands to the loopback
  origin; a splash command (`restart_backend`) also checks it's called from
  the splash.
- **Hand the splash a message only once it has loaded** (`Splash`,
  `on_page_load`): WebView2 drops an eval that runs before the page's script,
  and a failed spawn happens within milliseconds of launch.
- **If the sidecar exits after startup, say so** (`watch_backend` brings back
  the splash with Restart); never restart it silently, or a crash loop hides
  behind a page that keeps reloading.
- **The sidecar exits when its stdin closes**, and the shell holds that pipe,
  so the backend can't outlive the shell and hold file locks the updater
  needs. Don't remove either side.
- **The sidecar runs in a kill-on-close Job Object** (`job.rs`), spawned
  suspended so nothing it starts escapes; `stop_backend` ends the whole job.
  Killing only the sidecar would leave ffmpeg or a rendering FL Studio
  running, holding files the installer replaces.
- **An update downloads before it stops anything** and asks first while
  `GET /api/activity` reports an upload or render: stopping the sidecar ends
  them.
- Each launch picks a free loopback port and a new session secret. The
  YouTube OAuth client is compiled in from
  `BEATUPLOADER_YOUTUBE_CLIENT_ID/SECRET` (`option_env!`).
- `BEATUPLOADER_SHELL_EXE` (for the "Start with Windows" entry) is passed in
  release builds only, so a dev build never registers itself.
- **Feature flags are fixed at build time**: `features.json` is read with
  `include_str!`; `BEATUPLOADER_FEATURES` overrides it for one build
  (`companion`, `-companion`). Gate shell parts with
  `features::enabled(name)`. Never read a flag from a file on the user's PC.
  A supporter build would also need its own updater feed, or updating from the
  public `latest.json` would replace it.

## Sandbox (`sandbox.rs`)

`--sandbox [--sandbox-dir <folder>] [--sandbox-fail <modes>]`: fake platforms
in a data folder of its own. How it works, for people: `ARCHITECTURE.md`,
"Sandbox".

- **A sandbox never touches the producer's real app.** Refuse the real data
  folder (or one around or inside it) and any folder with files in it that
  the sandbox didn't make (`.sandbox`), before anything starts. The backend
  checks too; don't drop either side.
- **Everything the real app does on its own is off in a sandbox**: the
  single-instance plugin (it would hand the launch to the real app), the
  updater, "Start with Windows", the compiled-in YouTube credentials and
  the file log (it logs to the console). A new such behaviour gets the same
  check on `sandbox::active()`.
- **A sandbox that can't start says why and ends**: stderr, `report_failure`'s
  file in `%TEMP%` (a release build has no console) and exit code 2 (flags) or
  3 (startup), because no one is at the splash to press Restart.
- FL Studio rendering stays real in a sandbox (it opens the producer's FL), so
  "never touches the real app" covers data, accounts and updates, not FL.

## Releases

Use the `release` skill (`.claude/skills/release/SKILL.md`). In short:
**pushing a `v*` tag publishes an update to every install. Only do it when
asked**, and never without a version bump in all three of `tauri.conf.json`,
`Cargo.toml` and `package.json`: a run at an existing version publishes into
that release and replaces the installer the website links to. A force-pushed
tag counts as a push.

## FL companion windows (`companion.rs`)

Behind the `companion` flag (off in releases). The page side is
`frontend/src/pages/companion.tsx`.

- Show the bubble only while `enabled`, not `driving`, FL's main window
  (class `TFruityLoopsMainForm`) is visible and not minimised, and the
  foreground window belongs to FL's process or to the companion (its own
  popups count, via the root owner).
- **Keep the window panel-sized and clip it** with a window region to what
  the page shows (bubble, pill or panel, from the bottom-right). **Don't
  resize it per mode**: the window moves at once but the web view redraws
  later, so the content jumps. The clip grows at once and shrinks only after
  `SHRINK_DELAY` (the page's collapse animation). Animations, `Mode::size`,
  `SHRINK_DELAY` and `PANEL_CORNER` change together with the page.
- **Never activate it**: show and move it with `SetWindowPos(…
  SWP_NOACTIVATE)` (Tauri's `show()` takes focus from FL); it's
  `WS_EX_NOACTIVATE` except while expanded.
- **Never let Windows paint a frame**: it's a plain `WS_POPUP` and
  `no_frame_paint` passes `WM_NCACTIVATE` with `lParam = -1` and skips
  `WM_NCPAINT`, or a title bar shows through the transparent edges.
- The export banner (`/companion/banner`) shows while the window state has an
  `export`, from a render's start until `EXPORT_LINGER` seconds after it
  ends. It's click-through
  (`set_ignore_cursor_events`), never activated, and sits top-centre on FL's
  window, above FL's centred export dialogs.

---

Keep this file current: when a change adds a rule here or makes one wrong,
edit it in the same change. One imperative bullet with its reason, in the
style above; change or delete the old line rather than adding another.
