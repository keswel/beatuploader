# Backend: rules

FastAPI + async SQLAlchemy 2.0 + Alembic. On desktop it's the sidecar
(`app/desktop.py`, `LOCAL_MODE=true`); the hosted multi-user mode is legacy.
More specific rules: `app/services/CLAUDE.md` (upload pipeline, FL Studio) and
`app/services/platforms/CLAUDE.md` (connectors). How it fits together:
`ARCHITECTURE.md`.

Lint and tests: `ruff check .` (`--fix` sorts imports) and `python -m pytest
tests/` (venv: `.venv\Scripts`). Rules a program can check are enforced, not
just written here: banned APIs in `pyproject.toml` (ruff), source rules in
`tests/test_codebase_rules.py` (`# noqa` is banned), API rules in
`tests/test_app_rules.py`. Their failures say what to do. A reviewed
exception list in those tests is the owner's call. `tests/test_properties.py`
(Hypothesis) checks the rules past input bugs broke over generated text; a
new bug in handling what producers type gets a property there, with the
strategy biased toward the input that broke it.

## Code

- Async everywhere. Don't add sync DB sessions.
- Routers live in `app/api/` and are mounted in `app/api/router.py`. Decide
  explicitly whether a new router is mounted in local mode, hosted mode or
  both. **Desktop first**: don't build on hosted-only paths (accounts, email,
  Google sign-in).
- Use `DbSession` and `CurrentUser` from `deps.py`. In local mode
  `CurrentUser` (`deps.get_current_user`) is the one implicit local user.
  Branch on `settings.local_mode` (set by `config._apply_local_mode`).
- Request and response bodies are Pydantic schemas in `app/schemas/`. Never
  return ORM models; use a `_serialize` helper for derived fields (see
  `api/uploads.py`). **Every user-controlled string field gets a
  `max_length`.**
- Limits a platform imposes live in `app/schemas/limits.py`; use them, don't
  retype the numbers.
- **JSON columns:** always reassign (`job.targets = dict(targets)`), never
  mutate in place; SQLAlchemy won't notice.
- SQLite drops tzinfo on round-trip: coerce naive datetimes to UTC before
  comparing.
- **Errors:** never send exception text to the client. `log.exception(...)`
  and return a message that says what to do. In `app/api`, only exceptions
  whose every message we wrote may pass through (`_PRODUCER_MESSAGE_ERRORS` in
  `tests/test_codebase_rules.py`). A failed upload target shows a connector's
  `RuntimeError` message (`jobs._target_error`), so connectors raise those
  only with text we wrote.
- **Catch the precise exception**, not `Exception` or a bare `except:`: a
  catch-all hides bugs. Tests never use one (it can make a wrong test pass);
  `app/`'s existing ones are frozen at a count that only goes down.
- **Logs never hold credentials**: no sessions, tokens, passwords, env vars or
  request URLs (pre-signed upload links are credentials). `httpx`, `httpcore`
  and the Google client loggers stay at WARNING (`desktop._URL_LOGGERS`).
  Producers may share `backend.log`.
- Every schema change gets an Alembic migration in `backend/alembic/versions/`.
  It must work on **both SQLite (desktop) and Postgres (hosted)**. `init_db()`
  runs `alembic upgrade head` on boot (always on desktop; behind
  `RUN_MIGRATIONS_ON_BOOT` hosted).
- Rate-limit new unauthenticated or expensive endpoints with
  `limit_dependency(...)` (`services/rate_limit.py`). The limiter is
  in-memory. Hosted it keys on Cloudflare's `CF-Connecting-IP`, **never
  `request.client`** (uvicorn fills that from the client-controlled leftmost
  `X-Forwarded-For` entry);
  local mode keys on `request.client`.
- Keep `WindowsProactorEventLoopPolicy` at the top of `app/main.py`, before any
  other import (the default loop can't start subprocesses). Playwright is
  **sync, inside `asyncio.to_thread`**; don't switch to async Playwright.
- Hash passwords with bcrypt directly (`security.py`), not passlib.
- Platform tokens are Fernet-encrypted; use the key as-is, never pad or
  derive it.

## Local mode (desktop)

- Data is in `%APPDATA%\Beatuploader\`: `beatuploader.db`, `storage/`,
  `logs/`, `draft/`, `prefs.json`, `companion/`. Anything the producer expects
  to survive a restart goes through `api/local_state.py` (`/api/draft`,
  `/api/prefs`), which writes via temp-file-and-rename. The page's own storage
  is wiped every launch (new port).
- The Fernet key is in Windows Credential Manager (`app/local_secrets.py`),
  with a file fallback only when the vault is unavailable.
- Only `GET/PATCH /api/auth/me` of the account API is mounted.
- The only user data the app may send us is what the producer types and
  explicitly sends: today the YouTube tester request
  (`POST /platforms/youtube/access-request`, forwarded to the hosted
  waitlist). No analytics, telemetry or crash reports.

## Sandbox (`beatuploader --sandbox`)

The app against fake platforms: `settings.sandbox`, `app/sandbox.py`,
`services/platforms/sandbox.py`. How it works: `ARCHITECTURE.md`, "Sandbox".

- **Nothing in the sandbox reaches the network.** In the registry every
  connector is a fake; a route that signs in, sends or opens a browser branches
  on `get_settings().sandbox` before the call. `test_codebase_rules.py`
  lists every file that can reach the network: a new one is swapped for a fake
  or guarded, then listed, with a test in `tests/test_sandbox.py`.
- **A sandbox never reads or writes the real key or data.** `DATA_DIR` is
  required and checked (`claim_data_dir`), and the key stays in that folder,
  never the vault.
- **A fake keeps the connector contract**, so the real pipeline runs against
  it: progress, the draft reported before the files, a retry finishing
  `meta.draft_id`. A new connector rule gets the same in the fake.
- Routes that exist only in the sandbox (`api/sandbox.py`) are mounted only
  when `settings.sandbox` is on.

## Security (desktop)

- Bind 127.0.0.1 only. `LocalSessionMiddleware` rejects any `Host` other than
  the app's own loopback origin (DNS rebinding) and requires
  `X-Beatuploader-Session` (constant-time) on every `/api/*` request. OAuth
  callbacks are exempt: their signed `state` is the credential.
- **The sidecar exits when its stdin closes.** The shell holds that pipe, so
  the backend can't outlive it and lock files the updater replaces. Don't
  remove that.
- **Everything the sidecar starts ends with it** (the shell's Job Object).
  Open URLs with `webbrowser.open` only: on desktop it starts the browser
  outside the job (`desktop._BrowserOutsideTheJob`), so quitting never closes
  the producer's browser.

## Hosted (legacy)

`config._validate_secrets` refuses to boot with weak secrets when
`DEBUG=false` (it only warns when `DEBUG=true`). Email goes through
`send_email`, over Resend's HTTPS API on Render (its free tier blocks SMTP).
Use Neon's direct host, not `-pooler` (it breaks asyncpg prepared statements).
Keep `db._async_database_url`'s SSL-by-host-shape logic. Hosted only:
constant-time login, JWTs older than `password_changed_at` rejected (keep
`iat`), CORS with explicit origins.

---

Keep this file current: when a change adds a rule here or makes one wrong,
edit it in the same change. One imperative bullet with its reason, in the
style above; change or delete the old line rather than adding another.
