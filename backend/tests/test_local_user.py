"""The desktop app's implicit local user.

Since the FL companion, two windows (the main one and the bubble) load at the
same moment, each asking for the user first. Two requests both creating it can
fail one with SQLite's "database is locked", so startup makes it first.

These run on a temporary file database with a normal pool, like the app: the
shared in-memory fixture gives every session one connection, so one session's
rollback would undo another's insert."""

import asyncio

import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import deps
from app import main as app_main
from app.db import Base
from app.deps import get_local_user
from app.models.user import User


@pytest_asyncio.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'app.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    finally:
        await engine.dispose()


async def _user_count(sessions) -> int:
    async with sessions() as db:
        return await db.scalar(select(func.count()).select_from(User))


async def test_startup_makes_the_user_so_first_lookups_at_once_agree(sessions, monkeypatch):
    monkeypatch.setattr(app_main.settings, "local_mode", True)
    monkeypatch.setattr(app_main.settings, "run_migrations_on_boot", False)
    monkeypatch.setattr(app_main, "prune_diagnostics", lambda: None)

    async def no_recovery():
        pass

    monkeypatch.setattr(app_main, "recover_interrupted_jobs", no_recovery)
    monkeypatch.setattr(deps, "AsyncSessionLocal", sessions)

    async with app_main.lifespan(app_main.app):
        assert await _user_count(sessions) == 1

        async def lookup() -> int:
            async with sessions() as db:
                return (await get_local_user(db)).id

        first, second = await asyncio.gather(lookup(), lookup())

    assert first == second
    assert await _user_count(sessions) == 1


async def test_a_missing_user_is_still_made_on_lookup(sessions):
    async with sessions() as db:
        user = await get_local_user(db)
    async with sessions() as db:
        assert (await get_local_user(db)).id == user.id
    assert await _user_count(sessions) == 1
