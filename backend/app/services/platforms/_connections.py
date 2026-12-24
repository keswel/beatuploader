"""Saving a platform connection: one row per user and platform, however many
sign-ins for it finish at once."""

from datetime import UTC, datetime

from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus

_INSERT = {"sqlite": sqlite.insert, "postgresql": postgresql.insert}


async def upsert_connection(
    db: AsyncSession, *, user_id: int, provider: PlatformProvider, **fields
) -> None:
    """Create or update the user's connection to ``provider`` as connected,
    with ``fields`` (encrypted tokens, session, label) set on it. The caller
    commits.

    One statement, not a select and then an insert: two sign-ins landing
    together would both find no row and both insert. The last one wins whole,
    so its tokens are never mixed with the other's."""
    values = {
        **fields,
        "status": PlatformStatus.connected,
        "last_error": None,
        "connected_at": datetime.now(UTC),
    }
    insert = _INSERT[db.get_bind().dialect.name]
    await db.execute(
        insert(PlatformConnection)
        .values(user_id=user_id, provider=provider, **values)
        .on_conflict_do_update(index_elements=["user_id", "provider"], set_=values)
    )
