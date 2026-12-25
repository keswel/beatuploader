import asyncio
import logging
import sys
from contextlib import asynccontextmanager

# On Windows, set the Proactor event loop policy BEFORE importing anything that
# might create a loop. Playwright launches Chromium as a subprocess, and the
# default Selector loop doesn't support subprocesses on Windows.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import hmac
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.router import api_router
from app.config import get_settings
from app.db import init_db
from app.deps import ensure_local_user
from app.models.platform import PlatformProvider
from app.services.artwork_cleanup import clear_old_artwork
from app.services.collab.instance import get_collab, start_sandbox_friend
from app.services.collab.node import CollabError
from app.services.collab.transport import PeerUnreachable
from app.services.diagnostics_cleanup import prune_diagnostics
from app.services.jobs import recover_interrupted_jobs
from app.services.platforms import sandbox

# uvicorn only configures its own loggers; without this the app's INFO lines
# ("Sent email to …") never reach the hosted logs. On desktop, app/desktop.py
# sets up the root logger before importing this module, so this is a no-op.
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

log = logging.getLogger(__name__)
settings = get_settings()
if not settings.debug and not settings.local_mode and not settings.smtp_host:
    log.warning("SMTP_HOST is unset: emails are NOT being sent, only logged.")


def _init_sentry() -> None:
    """Initialize Sentry if SENTRY_DSN is set.

    Imported late so sentry-sdk stays optional: it's only needed to send events.
    """
    if not settings.sentry_dsn:
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration
    except ImportError:
        log.warning(
            "SENTRY_DSN is set but sentry-sdk isn't installed. "
            "Run: pip install 'sentry-sdk[fastapi]'"
        )
        return

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment,
        # Errors only: traces are noisy and costly on the free tier.
        traces_sample_rate=0.0,
        # Requests can carry sensitive data (login passwords), so keep PII out
        # of events.
        send_default_pii=False,
        integrations=[
            StarletteIntegration(transaction_style="endpoint"),
            FastApiIntegration(transaction_style="endpoint"),
        ],
    )
    log.info("Sentry initialized (environment=%s)", settings.sentry_environment)


_init_sentry()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Migrating on boot is safe with one worker (the Dockerfile's setting).
    # With more workers or instances they'd race the alembic version lock, so
    # set RUN_MIGRATIONS_ON_BOOT=false and run `python -m app.migrate` first.
    if settings.run_migrations_on_boot:
        await init_db()
    else:
        log.info(
            "RUN_MIGRATIONS_ON_BOOT=false — skipping migrations. "
            "Ensure they were applied by a pre-deploy job."
        )
    # Before any request: two windows asking at once on a new install would
    # race to create the local user. Best-effort: a request still makes it.
    if settings.local_mode:
        try:
            await ensure_local_user()
        except Exception:
            log.exception("creating the local user failed at startup")
    if settings.sandbox:
        log.warning("SANDBOX: fake platforms; no real platform is contacted.")
        await sandbox.connect_all()
        await start_sandbox_friend()
    # Best-effort: keep going if the prune fails.
    try:
        prune_diagnostics()
    except Exception:
        log.exception("diagnostics cleanup failed at startup")
    # Upload jobs run in this process, so any left queued/uploading were cut
    # off by the last shutdown. Best-effort, like the prune.
    try:
        await recover_interrupted_jobs()
    except Exception:
        log.exception("recovering interrupted uploads failed at startup")
    try:
        await clear_old_artwork()
    except Exception:
        log.exception("artwork cleanup failed at startup")
    # In the background: it waits on the network, and the page mustn't.
    sharing = asyncio.create_task(_start_sharing()) if settings.local_mode else None
    yield
    if sharing is not None:
        sharing.cancel()
        await get_collab().stop()


async def _start_sharing() -> None:
    try:
        await get_collab().start()
    except (PeerUnreachable, CollabError):
        log.exception("connecting to friends failed at startup")


app = FastAPI(
    title="Beatuploader API",
    version="0.0.1",
    lifespan=lifespan,
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Baseline security headers on every response.

    No HSTS in debug or desktop mode: both run over plain-http loopback, and an
    HSTS pin there can wedge browser state.
    """

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        # Stops an uploaded "artwork" file from being sniffed and run as JS.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        # Clickjacking: nothing here ever needs to be framed.
        response.headers.setdefault("X-Frame-Options", "DENY")
        # Don't leak full URLs (with query params) to other origins.
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy",
            "geolocation=(), microphone=(), camera=(), usb=(), payment=()",
        )
        if not settings.debug and not settings.local_mode:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response


class LocalSessionMiddleware(BaseHTTPMiddleware):
    """Desktop-mode gate: only the app's own window may call the local API.

    1. Host must be our loopback origin — defeats DNS rebinding, where a
       hostile site re-points its own hostname at 127.0.0.1 to become
       "same-origin" with us.
    2. /api/* must carry the per-launch session token, which only reaches the
       app's own page (injected into index.html, unreadable cross-origin).

    OAuth callbacks are exempt from (2): the system browser lands on them
    without the token, and their signed `state` JWT is the credential.
    """

    # Every platform's path, so a new OAuth platform needs no change here. The
    # route itself refuses platforms that don't use OAuth.
    _CALLBACKS = frozenset(f"/api/platforms/{p.value}/callback" for p in PlatformProvider)

    async def dispatch(self, request: Request, call_next):
        port = settings.local_port
        if request.headers.get("host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return PlainTextResponse("Forbidden host", status_code=403)
        path = request.url.path
        if path.startswith("/api/") and path not in self._CALLBACKS:
            supplied = request.headers.get("x-beatuploader-session", "")
            if not hmac.compare_digest(supplied, settings.local_session_token):
                return PlainTextResponse("Unauthorized", status_code=401)
        return await call_next(request)


app.add_middleware(SecurityHeadersMiddleware)
if settings.local_mode:
    if not settings.local_session_token:
        raise RuntimeError("LOCAL_MODE requires LOCAL_SESSION_TOKEN (set by the desktop shell)")
    app.add_middleware(LocalSessionMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.get("/health", tags=["meta"])
async def health() -> dict:
    """Liveness probe: ok whenever the process is up.

    Render's health check hits this. It doesn't check the DB (that's
    /health/ready), so a DB outage doesn't get the container restarted; the DB
    may recover and the app should stay up to retry.
    """
    return {"status": "ok"}


@app.get("/health/ready", tags=["meta"])
async def health_ready() -> dict:
    """Readiness probe: checks the DB is reachable, for deploy gates, so
    traffic doesn't move to a container that can't reach its DB."""
    from sqlalchemy import text

    from app.db import engine

    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        log.warning("readiness probe failed: %s", exc)
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="database unreachable") from None
    return {"status": "ok"}


if settings.local_mode and settings.frontend_dist_dir:
    _dist = Path(settings.frontend_dist_dir).resolve()
    _index_html = (_dist / "index.html").read_text(encoding="utf-8")

    def _desktop_index() -> str:
        """index.html with the session token and the saved prefs, so the page
        starts in the producer's theme instead of flashing the default."""
        from app.services.local_state import read_prefs

        prefs = read_prefs()
        tags = f'<meta name="beatuploader-session" content="{settings.local_session_token}">'
        if prefs.theme:
            tags += f'<meta name="beatuploader-theme" content="{prefs.theme}">'
        if settings.sandbox:
            tags += '<meta name="beatuploader-sandbox" content="1">'
        if prefs.dev_notice_dismissed:
            tags += '<meta name="beatuploader-dev-notice" content="dismissed">'
        return _index_html.replace("</head>", tags + "</head>", 1)

    @app.get("/{path:path}", include_in_schema=False)
    async def desktop_frontend(path: str):
        """Serve the built SPA. Real files as-is; every other path gets
        index.html (client-side routing) with the session token injected."""
        if path.startswith("api/"):
            return PlainTextResponse("Not found", status_code=404)
        if path:
            candidate = (_dist / path).resolve()
            if candidate.is_file() and candidate.is_relative_to(_dist):
                return FileResponse(candidate)
        return HTMLResponse(_desktop_index(), headers={"Cache-Control": "no-store"})
