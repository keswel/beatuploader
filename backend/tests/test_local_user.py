"""The desktop app's implicit local user, created on first use.

Since the FL companion, two windows (the main one and the bubble) load at the
same moment, each asking for the user first. On a new install both find no
user and both create one."""

import asyncio

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.deps import get_local_user
from app.models.user import User


async def test_two_first_lookups_at_once_get_the_same_user(db_engine):
    sessions = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)

    async def lookup() -> int:
        async with sessions() as db:
            return (await get_local_user(db)).id

    first, second = await asyncio.gather(lookup(), lookup())

    assert first == second
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(User)) == 1
