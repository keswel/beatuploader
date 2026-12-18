---
name: verify
description: How to run the Beatuploader desktop app headlessly and drive its UI to verify a change (throwaway data dir, no real browser tabs, no publishing).
---

# Verifying Beatuploader desktop changes

## Launch the sidecar (serves the desktop UI + API)

1. Build the UI first: `cd frontend && npm run build:desktop` (the sidecar
   serves `frontend/dist-desktop`). In a git worktree, run `npm ci` there;
   the main checkout's `node_modules` may lack newer deps.
2. Start `python -m app.desktop` from `backend/` with the backend venv and:
   - `BEATUPLOADER_PORT=<free port>`, `BEATUPLOADER_SESSION=<random>`;
   - `DATA_DIR=<mkdtemp>`. **Always.** The default is the user's real
     `%APPDATA%\Beatuploader` (their DB and connected accounts);
   - `SANDBOX=1` (the sidecar side of `beatuploader --sandbox`): BeatStars
     and YouTube are fakes, already connected, and nothing is sent anywhere.
     Prefer it to everything below that fakes platforms. Without it, set
     `YOUTUBE_CLIENT_ID=dummy.apps.googleusercontent.com`,
     `YOUTUBE_CLIENT_SECRET=x`, or YouTube is "not configured" and simple
     mode hides it. `SANDBOX_FAIL=beatstars=expired,youtube=slow` sets what
     the fakes do (`ARCHITECTURE.md`, "Sandbox");
   - `BROWSER=powershell -NoProfile -ExecutionPolicy Bypass -File "<dir>/logurl.ps1" %s`
     with `logurl.ps1` = `param($u) Add-Content -LiteralPath $env:URL_LOG -Value $u`
     and `URL_LOG=<file>`. The sidecar's `webbrowser.open` (OAuth connect,
     YouTube request-access) then logs the URL instead of opening a tab.
     **Don't use a Python script as BROWSER.** The nested Store-Python
     child stalls and blocks the event loop, so every request hangs.
   - Keep its stdin as a pipe; closing it shuts the sidecar down.
3. Poll `GET /health` until it answers.

## Drive

- Playwright (backend venv) with `chromium.launch(channel="chrome")`. The
  venv's Playwright doesn't match the downloaded Chromium build.
- Open `http://127.0.0.1:<port>/dashboard`, `/upload`, `/platforms`,
  `/library`. The session meta tag is injected into the page; raw API calls
  need the `X-Beatuploader-Session` header.
- Upload pipeline without publishing: run with `SANDBOX=1`. The real job
  runner uploads to the fakes, so the page shows real progress, results and
  errors. Change what they do with `PUT /api/sandbox/mode` (`{"provider":
  "beatstars", "mode": "expired"}`; modes: `ok`, `slow`, `expired`,
  `unreachable`, `refused`, `crash`), read what was published with
  `GET /api/sandbox`, and start over with `POST /api/sandbox/reset`. Don't
  mock `/api/platforms` or insert connection rows by hand.
- To run the whole app instead of the sidecar: `beatuploader --sandbox
  [--hidden]` (the shell picks the port, and the sidecar writes `sandbox.json`
  with the URL and session secret in its data folder; pass `--sandbox-dir` to
  know where, and poll `/health`). In dev: `npm run dev -- -- -- --sandbox`.
- The dashboard scrolls inside a layout container, so `full_page`
  screenshots miss content below the fold. Screenshot the element instead.

## Never live

Real BeatStars/YouTube connect or upload publishes or sends SMS codes
(capped per day). Only with the user's explicit OK.
