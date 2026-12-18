# Beatuploader desktop

Tauri v2 shell around the existing app. Nothing is hosted: the FastAPI backend
runs on the user's machine as a sidecar, serves the React UI on
`127.0.0.1:<random port>`, and keeps everything in `%APPDATA%\Beatuploader`
(SQLite DB, uploaded files, logs). The key that encrypts platform tokens lives
in Windows Credential Manager (`Beatuploader / token-encryption-key`).

```
beatuploader.exe (this crate)          tray icon, window, auto-updater
 └─ backend/beatuploader-backend.exe   PyInstaller build of backend/app/desktop.py
     └─ serves frontend/dist-desktop   `vite build --mode desktop`
```

## Dev

```powershell
cd frontend; npm run build:desktop      # the backend serves this build
cd ..\desktop; npm install; npm run dev  # spawns backend\.venv python -m app.desktop
```

Debug builds run the backend from the repo venv with a visible console. Set
`YOUTUBE_CLIENT_ID`/`YOUTUBE_CLIENT_SECRET` in your shell to test YouTube.

## Sandbox

`beatuploader.exe --sandbox` runs the app against fake BeatStars and YouTube
that are always connected, in a throwaway data folder: no accounts, nothing
sent anywhere. Flags: `--sandbox-dir <folder>` (keep and reuse its data),
`--sandbox-fail beatstars=expired,youtube=slow` (what the fakes do; modes in
`ARCHITECTURE.md`, "Sandbox") and `--hidden` (no window). The URL and session
secret are in `sandbox.json` in the data folder, which is in `%TEMP%` unless
you pass one. It runs next to the real app. In dev:
`npm run dev -- -- -- --sandbox` (arguments after the third `--` reach the app).

## Release build (local)

```powershell
cd frontend; npm run build:desktop
cd ..\backend; .venv\Scripts\pyinstaller desktop.spec --noconfirm
cd ..\desktop
$env:TAURI_SIGNING_PRIVATE_KEY = Get-Content -Raw ~\.tauri\beatuploader-updater.key
$env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = ""
$env:CARGO_BUILD_JOBS = 4   # parallel rustc on Windows can hit STATUS_DLL_INIT_FAILED
npm run build
# → src-tauri\target\release\bundle\nsis\Beatuploader_<ver>_x64-setup.exe (+ .sig)
```

## Shipping an update

Pushing a `v<version>` tag publishes the update to every install, so follow
the release checklist: `.claude/skills/release/SKILL.md` (version bump in all
three of `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml` and
`package.json`, the devlog entry, the tag, and checking the release).

The updater **public** key is in `tauri.conf.json`. The **private** key is
`~/.tauri/beatuploader-updater.key`, stored as the repo secret
`TAURI_SIGNING_PRIVATE_KEY`. Back it up: lose it and existing installs can
never auto-update again (they'd need a manual reinstall).

How the shell, the sidecar, YouTube sign-in and the security model work:
`../ARCHITECTURE.md`. Rules for changing the shell: `CLAUDE.md`.
