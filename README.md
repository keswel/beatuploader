# Beatuploader

[![Demo: rendering a beat from FL Studio, pressing Upload, and watching BeatStars and YouTube both finish](docs/demo.gif)](https://beatuploader.app)

Beatuploader is a free, donation-supported desktop app for Windows 10 and 11. It renders the MP3, WAV and stems of a beat from FL Studio and uploads the beat to BeatStars and YouTube in one go. Download it at [beatuploader.app](https://beatuploader.app).

The app runs on the producer's PC, and nothing is stored on our servers. There is no Beatuploader account. The app never stores platform passwords. It keeps the BeatStars session and the YouTube tokens on the PC, encrypted with a key held in Windows Credential Manager. It sends no analytics, telemetry or crash reports.

- The shell is Tauri v2, written in Rust. It runs the backend as a local sidecar and shows the UI in its window.
- The backend is FastAPI with async SQLAlchemy 2.0 and Pydantic v2. In the app it serves the UI on `127.0.0.1` and keeps its SQLite database, files and logs in `%APPDATA%\Beatuploader`.
- The frontend is Vite, React 19, TypeScript, Tailwind v4, motion and TanStack Query. It builds twice, once as the website and once as the app's UI.
- The older hosted multi-user API runs on Render with Postgres on Neon. It handles waitlist signups and emails the owner when GitHub counts a website installer download.

[`ARCHITECTURE.md`](./ARCHITECTURE.md) explains how the pieces fit, the security model and the known gaps. [`AGENTS.md`](./AGENTS.md) has the rules for changing the code.

## Status

- YouTube works. The app uploads each beat as a private video. Without a video file, it makes one from the cover art, or a black frame, over the audio. While the Google app is in Testing mode, only listed test users can connect, so the app asks other producers for their Google account first.
- BeatStars works. The producer signs in with email, password and an SMS code in the app's own dialog. The upload sends the audio, stems and cover art, turns on the licenses that match the files, at the producer's own BeatStars prices, and publishes the beat.
- On the Upload page, "Render from FL Studio" renders the open project, or an `.flp` the producer picks, and fills the MP3, Master and Stems slots.
- SoundCloud is built but not live. It needs app credentials, which need an Artist Pro account.
- Spotify, Audiomack and Bandcamp are names only.

## Quickstart (local dev)

To work on the desktop app, follow [`desktop/README.md`](./desktop/README.md).

To run the hosted API and the website, do the one-time setup below, then run both dev servers from the repo root:

```powershell
npm install
npm run dev
```

The backend runs on port **8001** with uvicorn, which reloads on changes. The frontend runs on port **5173** with Vite. Both run in one terminal, and Ctrl+C stops both. `npm run dev:api` or `npm run dev:web` runs one of them.

`npm run check` runs every check CI runs.

### Manual

Backend, with Python 3.11 or newer:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -e .
playwright install chromium               # ~150 MB; only for the Playwright BeatStars fallback (BEATSTARS_USE_HTTP=false)
uvicorn app.main:app --reload --port 8001  # http://localhost:8001
```

Frontend, with Node 20 or newer:

```powershell
cd frontend
npm install
npm run dev                                # http://localhost:5173
```

### First-run setup

- The backend runs in dev without `backend/.env`. To override a default, copy `backend/.env.example` to `backend/.env` and uncomment the setting.
- YouTube uploads need a Google Cloud OAuth client. The hosted API uses a Web application client, set up as in [`DEPLOY.md`](./DEPLOY.md#2-set-up-google-cloud-oauth-production). The desktop app uses a separate Desktop app client. For a desktop dev build, set `YOUTUBE_CLIENT_ID` and `YOUTUBE_CLIENT_SECRET` in your shell.
- The backend applies database migrations on boot with `init_db()`, which runs `alembic upgrade head`. `RUN_MIGRATIONS_ON_BOOT=false` turns this off.

## Deploying

[`DEPLOY.md`](./DEPLOY.md) is the runbook for the hosted parts, the website on Vercel and the legacy API on Render. Pushing a `v*` tag publishes a desktop release to every install. The steps are in [`desktop/README.md`](./desktop/README.md) and the `release` skill.

## Repository layout

```
beatuploader/
├── desktop/          Tauri v2 shell (Rust): window, tray, updater, sidecar
├── backend/          FastAPI app: the desktop sidecar and the legacy hosted API
│   ├── app/
│   │   ├── api/          HTTP routers
│   │   ├── models/       SQLAlchemy ORM
│   │   ├── schemas/      Pydantic request and response models, upload limits
│   │   ├── services/     Platform connectors, upload jobs, FL Studio render, video, email, rate limiting
│   │   ├── desktop.py    Sidecar entrypoint
│   │   └── main.py       FastAPI app
│   ├── alembic/      Database migrations
│   ├── desktop.spec  PyInstaller build of the sidecar
│   └── Dockerfile    Hosted API image
├── frontend/         Vite + React app: the website and the desktop UI
│   ├── src/
│   │   ├── pages/        Route components (upload, library, platforms, settings, landing, devlog)
│   │   ├── components/   Reusable UI
│   │   └── lib/          API client, auth context, types
│   ├── public/       Static files, including the demo video
│   └── vercel.json   Vercel deploy config
├── tools/            check_all.py (npm run check), the demo video renderer, PR metrics
├── docs/             This README's demo GIF
├── AGENTS.md         Agent guide and repo rules (CLAUDE.md loads it)
├── ARCHITECTURE.md   How the pieces fit
├── DEPLOY.md         Hosted deploy runbook
├── render.yaml       Render Blueprint for the hosted API
├── neon.ts           Neon config for the hosted database
├── package.json      Dev scripts (npm run dev, npm run check)
└── README.md         This file
```

## License

MIT. See [`LICENSE`](./LICENSE).
