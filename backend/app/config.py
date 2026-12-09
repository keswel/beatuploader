import os
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


DEV_JWT_SECRET = "dev-only-change-me"
# Valid Fernet key (base64 of "dev-only-change-me-32-bytes-base") — same derivation
# the old security code produced from the previous dev default, so tokens encrypted
# pre-upgrade still decrypt. THIS IS DEV-ONLY; prod must set its own.
DEV_TOKEN_ENCRYPTION_KEY = "ZGV2LW9ubHktY2hhbmdlLW1lLTMyLWJ5dGVzLWJhc2U="


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # `debug=True` is dev-mode — relaxes secret-strength checks and surfaces
    # more error detail. Defaults to True for smooth local onboarding; MUST
    # be False in production for real users.
    debug: bool = True

    database_url: str = "sqlite+aiosqlite:///./beatuploader.db"

    jwt_secret: str = DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    backend_base_url: str = "http://localhost:8000"
    frontend_base_url: str = "http://localhost:5173"

    token_encryption_key: str = DEV_TOKEN_ENCRYPTION_KEY

    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    soundcloud_client_id: str = ""
    soundcloud_client_secret: str = ""

    # BeatStars transport. True (default) drives BeatStars over its private HTTP
    # API (httpx) — no browser, tiny footprint, works on free-tier hosting.
    # Set False to fall back to the legacy Playwright headless flow (needs
    # Chromium + ~1GB RAM; kept as a safety net if the HTTP API drifts).
    beatstars_use_http: bool = True

    storage_dir: str = Field(default="./storage")

    # Run `alembic upgrade head` on app boot. Safe for single-worker setups
    # (the default — see Dockerfile). For multi-worker / multi-instance deploys,
    # set RUN_MIGRATIONS_ON_BOOT=false and instead run `python -m app.migrate`
    # as a pre-deploy job so the version lock isn't raced.
    run_migrations_on_boot: bool = True

    # OAuth state JWT lifetime (security: short window between start and callback)
    oauth_state_expire_seconds: int = 600

    # Password-reset link lifetime. Short on purpose — emailed links should be
    # claimed quickly, not weeks later.
    password_reset_expire_seconds: int = 1800  # 30 min

    # Email-verification link lifetime. Longer than reset: users sometimes click
    # verify days later, and an expired verify link is just an annoying re-send,
    # not a security problem.
    email_verify_expire_seconds: int = 60 * 60 * 24 * 7  # 7 days

    # Outbound email (used by password reset, future verification). If
    # `smtp_host` is empty, EmailService logs the email to stdout instead of
    # sending — fine for dev. Set all four in prod.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "Beatuploader <noreply@example.com>"
    # Where new waitlist/download signups are announced. Empty = no notice.
    waitlist_notify_to: str = ""
    # Desktop: where a YouTube tester request is sent (the hosted waitlist).
    waitlist_url: str = "https://api.beatuploader.app/api/waitlist"

    # Sentry error tracking. Empty DSN = disabled (no-op). Don't fail-soft on
    # the DSN format — sentry-sdk raises a clean error on init if it's bad.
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
    # Port the desktop backend listens on. Set by the shell at launch.
    local_port: int = 0
    # Per-launch secret the shell generates; every /api call must echo it in
    # X-Beatuploader-Session. Stops other websites in the user's browser from
    # driving the local API (CSRF / DNS rebinding).
    local_session_token: str = ""
    # Built desktop frontend (vite build --mode desktop). Served at / in local mode.
    frontend_dist_dir: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    s = Settings()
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

    data_dir = Path(s.data_dir) if s.data_dir else default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    s.data_dir = str(data_dir)
    s.database_url = f"sqlite+aiosqlite:///{(data_dir / 'beatuploader.db').as_posix()}"
    s.storage_dir = str(data_dir / "storage")
    s.jwt_secret = secrets.token_urlsafe(48)
    s.token_encryption_key = get_or_create_encryption_key(data_dir)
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
        except Exception:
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
