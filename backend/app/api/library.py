from fastapi import APIRouter
from sqlalchemy import desc, func, select

from app.deps import CurrentUser, DbSession
from app.models.beat import Beat
from app.schemas.beat import BeatCount, BeatOut

router = APIRouter(prefix="/library", tags=["library"])


@router.get("", response_model=list[BeatOut])
async def list_beats(
    user: CurrentUser,
    db: DbSession,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[BeatOut]:
    stmt = select(Beat).where(Beat.user_id == user.id)
    if q:
        stmt = stmt.where(Beat.title.ilike(f"%{q}%"))
    # id breaks ties, so "Load more" pages never repeat or skip a beat.
    stmt = stmt.order_by(desc(Beat.created_at), desc(Beat.id)).limit(limit).offset(offset)
    rows = await db.scalars(stmt)
    return [BeatOut.model_validate(r) for r in rows]


@router.get("/count", response_model=BeatCount)
async def count_beats(user: CurrentUser, db: DbSession, q: str | None = None) -> BeatCount:
    """What the list above would return without a limit, so the Library can
    show the real total and offer "Load more" only when there is more."""
    stmt = select(func.count(Beat.id)).where(Beat.user_id == user.id)
    if q:
        stmt = stmt.where(Beat.title.ilike(f"%{q}%"))
    return BeatCount(total=await db.scalar(stmt))
