import ssl
from collections.abc import AsyncGenerator
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings

settings = get_settings()


def _async_database_url(url: str) -> str:
    """Turn a Postgres/SQLite URL into one the async engine accepts.

    1. Driver: managed Postgres hands out `postgres://` or `postgresql://`; the
       async engine needs `+asyncpg` (and SQLite needs `+aiosqlite`).
    2. libpq params such as `?sslmode=require`: asyncpg doesn't understand
       them, and ignoring sslmode would mean no TLS. They're stripped; TLS is
       set in connect_args below instead.
    """
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
        parts = urlsplit(url)
        q = parse_qs(parts.query, keep_blank_values=True)
        for k in ("sslmode", "channel_binding", "target_session_attrs", "gssencmode"):
            q.pop(k, None)
        url = urlunsplit(
            parts._replace(query=urlencode(q, doseq=True))
        )
        return url
    if url.startswith("sqlite://"):
        return "sqlite+aiosqlite://" + url[len("sqlite://"):]
    return url


_engine_kwargs: dict = {"echo": False, "future": True, "pool_pre_ping": True}

# asyncpg uses plaintext unless ssl is set in connect_args.
#   - Public hosts (Neon, Render's external URL): TLS, verified.
#   - Single-label hosts (Render's internal `dpg-<id>-a`): private network with
#     self-signed certs, so TLS without verification.
#   - localhost: no TLS, so dev works without certs.
_db_url = _async_database_url(settings.database_url)
if _db_url.startswith("postgresql+asyncpg://"):
    _host = urlsplit(_db_url).hostname or ""
    if _host and _host not in ("localhost", "127.0.0.1"):
        if "." not in _host:
            _ssl_ctx = ssl.create_default_context()
            _ssl_ctx.check_hostname = False
            _ssl_ctx.verify_mode = ssl.CERT_NONE
            _engine_kwargs["connect_args"] = {"ssl": _ssl_ctx}
        else:
            _engine_kwargs["connect_args"] = {"ssl": True}

engine = create_async_engine(_db_url, **_engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    """Base class for all ORM models."""


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """Run pending Alembic migrations. A no-op on a current DB.

    Runs on boot, which is safe with one worker; with several they'd race the
    alembic version lock (see RUN_MIGRATIONS_ON_BOOT).
    """
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))

    async with engine.begin() as conn:
        # env.py uses this sync view of our connection instead of opening its
        # own engine.
        def _upgrade(sync_conn) -> None:
            cfg.attributes["connection"] = sync_conn
            command.upgrade(cfg, "head")

        await conn.run_sync(_upgrade)
