import os
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-change-me"
# A valid Fernet key (base64 of "dev-only-change-me-32-bytes-base"). It equals
# the key older code derived from the previous dev default, so dev tokens
# encrypted back then still decrypt. DEV ONLY; production must set its own.
DEV_TOKEN_ENCRYPTION_KEY = "ZGV2LW9ubHktY2hhbmdlLW1lLTMyLWJ5dGVzLWJhc2U="


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Dev mode: weak or default secrets only warn, and no HSTS. True by default
    # so a fresh checkout runs; MUST be False in production.
    debug: bool = True

    database_url: str = "sqlite+aiosqlite:///./beatuploader.db"

    jwt_secret: str = DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    backend_base_url: str = "http://localhost:8001"
    frontend_base_url: str = "http://localhost:5173"

    token_encryption_key: str = DEV_TOKEN_ENCRYPTION_KEY

    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    soundcloud_client_id: str = ""
    soundcloud_client_secret: str = ""

    # BeatStars transport. True (default) uses HTTP (httpx): no browser, small
    # footprint. False falls back to headless Playwright (needs Chromium and
    # ~1GB RAM), kept in case the HTTP API changes.
    beatstars_use_http: bool = True

    storage_dir: str = Field(default="./storage")

    # Run `alembic upgrade head` on boot. Safe with one worker (the Dockerfile's
    # setting). With more workers or instances, set it false and run
    # `python -m app.migrate` before deploying so they don't race the version
    # lock. Always on in desktop mode.
    run_migrations_on_boot: bool = True

    # OAuth state JWT lifetime. Short, to limit the window between start and
    # callback.
    oauth_state_expire_seconds: int = 600

    # Password-reset link lifetime. Short on purpose: emailed links should be
    # used quickly, not weeks later.
    password_reset_expire_seconds: int = 1800  # 30 min

    # Email-verification link lifetime. Longer than reset: users sometimes click
    # days later, and a stale verify link isn't a security risk.
    email_verify_expire_seconds: int = 60 * 60 * 24 * 7  # 7 days

    # Outbound email (hosted). With no `smtp_host`, emails are logged instead
    # of sent, which is fine for dev. Set all four in production.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "Beatuploader <noreply@example.com>"
    # Recipient for signups and website installer downloads. Empty = no notice.
    waitlist_notify_to: str = ""
    # Desktop: where a YouTube tester request is sent (the hosted waitlist).
    waitlist_url: str = "https://api.beatuploader.app/api/waitlist"

    # Sentry error tracking; empty disables it. The DSN isn't validated here
    # because sentry-sdk raises a clear error on init if it's bad.
    sentry_dsn: str = ""
    sentry_environment: str = "development"

    # ── Desktop (local) mode ────────────────────────────────────────────────
    # The desktop app (Tauri shell + this backend as a sidecar, see
    # app/desktop.py) runs single-user on 127.0.0.1. LOCAL_MODE=true turns off
    # accounts/JWT login, keeps all data under DATA_DIR, keeps the token
    # encryption key in the OS credential vault, and serves the built frontend.
    local_mode: bool = False
    # Defaults to %APPDATA%\Beatuploader (or ~/.beatuploader) in local mode.
    data_dir: str = ""
    # Where tracks shared with friends are kept. Empty: Documents\Beatuploader.
    shared_dir: str = ""
    # Port the desktop backend listens on. Set by the shell at launch.
    local_port: int = 0
    # Per-launch secret the shell generates; every /api call must echo it in
    # X-Beatuploader-Session. Stops other websites in the user's browser from
    # driving the local API (CSRF / DNS rebinding).
    local_session_token: str = ""
    # Sandbox mode (`beatuploader --sandbox`, set by the shell): the platform
    # connectors are fakes that never leave the PC, so agents and tests can run
    # the whole upload pipeline. See app/sandbox.py.
    sandbox: bool = False
    # What the fakes do at launch, e.g. "beatstars=expired,youtube=slow"
    # (services/platforms/sandbox.py has the modes).
    sandbox_fail: str = ""
    # The build's feature flags, e.g. {"companion": false}. Set by the shell
    # (FEATURES, JSON) from desktop/features.json; see desktop features.rs.
    # Served at GET /api/features. Empty means every feature is off.
    features: dict[str, bool] = {}
    # Built desktop frontend (vite build --mode desktop). Served at / in local mode.
    frontend_dist_dir: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.sandbox and not s.local_mode:
        raise RuntimeError("SANDBOX only runs in the desktop app's local mode.")
    if s.local_mode:
        _apply_local_mode(s)
    _validate_secrets(s)
    return s


def default_data_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Beatuploader"
    return Path.home() / ".beatuploader"


def _apply_local_mode(s: Settings) -> None:
    """Derive every path/secret for the single-user desktop app.

    Nothing here comes from a server: the DB + files live in the user's data
    dir, the Fernet key lives in the OS credential vault, and the JWT secret
    (only used to sign OAuth state now) is random per process.
    """
    from app.local_secrets import get_or_create_encryption_key

    if s.sandbox:
        from app.sandbox import claim_data_dir

        # Never the default: that is the producer's real data.
        data_dir = claim_data_dir(s.data_dir, default_data_dir())
    else:
        data_dir = Path(s.data_dir) if s.data_dir else default_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
    s.data_dir = str(data_dir)
    s.database_url = f"sqlite+aiosqlite:///{(data_dir / 'beatuploader.db').as_posix()}"
    s.storage_dir = str(data_dir / "storage")
    s.jwt_secret = secrets.token_urlsafe(48)
    s.token_encryption_key = get_or_create_encryption_key(data_dir, use_vault=not s.sandbox)
    s.run_migrations_on_boot = True

    base = f"http://127.0.0.1:{s.local_port}"
    s.backend_base_url = base
    s.frontend_base_url = base
    # Frontend is served from the same origin — no cross-origin callers allowed.
    s.cors_origins = ""


def _validate_secrets(s: Settings) -> None:
    """Refuse to boot in prod if secrets are at their dev defaults or obviously weak.

    In debug mode we only warn — useful for first-run setups before the user has
    generated proper secrets. In prod (`DEBUG=false`), missing/weak secrets are
    fatal because they'd silently expose every encrypted token and every JWT.
    """
    import logging

    log = logging.getLogger(__name__)
    problems: list[str] = []

    if s.jwt_secret == DEV_JWT_SECRET or len(s.jwt_secret) < 32:
        problems.append(
            "JWT_SECRET is unset or too short (need >= 32 chars). "
            "Generate: python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
    if s.token_encryption_key == DEV_TOKEN_ENCRYPTION_KEY:
        problems.append(
            "TOKEN_ENCRYPTION_KEY is unset. Generate: "
            "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )
    else:
        # A real Fernet key is 32 url-safe-base64 bytes (= 44 chars including padding).
        from cryptography.fernet import Fernet

        try:
            Fernet(s.token_encryption_key.encode())
        except ValueError:
            problems.append(
                "TOKEN_ENCRYPTION_KEY isn't a valid Fernet key. Generate: "
                "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            )

    if not problems:
        return
    if s.debug:
        for p in problems:
            log.warning("INSECURE CONFIG (debug mode tolerated): %s", p)
        return
    msg = "Refusing to boot — insecure config:\n  - " + "\n  - ".join(problems)
    raise RuntimeError(msg)
