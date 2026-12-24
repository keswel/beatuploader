"""Two sign-ins for one platform finishing at the same instant (#192).

They run on a temporary file database with a normal pool, like the app: the
shared in-memory fixture gives every session one connection, so the two could
never overlap."""

import asyncio
from pathlib import Path

import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base, get_db
from app.main import app
from app.models.platform import PlatformConnection, PlatformProvider
from app.models.user import User
from app.services.platforms import _oauth_state, get_connector

YT = PlatformProvider.youtube


@pytest_asyncio.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'app.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    finally:
        await engine.dispose()


async def test_two_callbacks_at_once_leave_one_connection(client, sessions, monkeypatch):
    async with sessions() as db:
        user = User(email="p@example.com", handle="producer", password_hash="x")
        db.add(user)
        await db.commit()

    async def own_session():
        async with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, own_session)

    async def complete_authorize(*, code, state):
        return {
            "access_token_encrypted": f"access-{code}",
            "refresh_token_encrypted": f"refresh-{code}",
        }

    monkeypatch.setattr(get_connector(YT), "complete_authorize", complete_authorize)

    async def callback(code: str) -> str:
        res = await client.get(
            "/api/platforms/youtube/callback",
            params={"code": code, "state": _oauth_state.make_state(user.id, YT)},
        )
        return res.headers["location"]

    landed = await asyncio.gather(*(callback(c) for c in "abcd"))

    assert all("status=connected" in where for where in landed), landed
    async with sessions() as db:
        rows = (await db.scalars(select(PlatformConnection))).all()
    assert len(rows) == 1
    # One sign-in's tokens, whole: never one's access with another's refresh.
    assert rows[0].access_token_encrypted[-1] == rows[0].refresh_token_encrypted[-1]


async def test_migrating_merges_duplicates_an_older_version_left(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'old.db').as_posix()}")
    cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))

    def upgrade(sync_conn, revision: str) -> None:
        cfg.attributes["connection"] = sync_conn
        command.upgrade(cfg, revision)

    # (id, user, provider, status, connected_at)
    before = [
        (1, 1, "youtube", "connected", "2026-01-01"),
        (2, 1, "youtube", "connected", "2026-03-01"),  # the latest sign-in
        (3, 1, "youtube", "error", "2026-04-01"),  # later, but needs a reconnect
        (4, 1, "youtube", "connected", None),
        (5, 1, "beatstars", "error", "2026-01-01"),  # alone: kept, whatever its state
        (6, 2, "youtube", "connected", "2026-01-01"),  # someone else's
    ]
    try:
        async with engine.begin() as conn:
            await conn.run_sync(upgrade, "b81e19d2ac34")
            for user_id in (1, 2):
                await conn.execute(
                    text(
                        "INSERT INTO users (id, email, handle, plan) "
                        "VALUES (:id, :id || '@example.com', 'p' || :id, 'free')"
                    ),
                    {"id": user_id},
                )
            for row in before:
                await conn.execute(
                    text(
                        "INSERT INTO platform_connections "
                        "(id, user_id, provider, status, connected_at) VALUES (:i, :u, :p, :s, :c)"
                    ),
                    dict(zip("iupsc", row, strict=True)),
                )
            await conn.run_sync(upgrade, "head")
            kept = (
                await conn.scalars(text("SELECT id FROM platform_connections ORDER BY id"))
            ).all()
    finally:
        await engine.dispose()

    assert kept == [2, 5, 6]
