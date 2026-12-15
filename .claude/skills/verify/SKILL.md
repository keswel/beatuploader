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
   - `YOUTUBE_CLIENT_ID=dummy.apps.googleusercontent.com`,
     `YOUTUBE_CLIENT_SECRET=x`. Without them YouTube is "not configured" and
     simple mode hides it;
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
- Upload pipeline without publishing: `page.route("**/api/platforms", ...)`
  to report platforms as connected, so Start upload enables. The real job
  runner sees no connections and fails each target with "Platform not
  connected".
- The dashboard scrolls inside a layout container, so `full_page`
  screenshots miss content below the fold. Screenshot the element instead.

## Never live

Real BeatStars/YouTube connect or upload publishes or sends SMS codes
(capped per day). Only with the user's explicit OK.
