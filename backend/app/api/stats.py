from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from sqlalchemy import func, select

from app.deps import CurrentUser, DbSession
from app.models.beat import Beat
from app.models.upload import UploadJob
from app.schemas.stats import StatsOut

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("", response_model=StatsOut)
async def get_stats(user: CurrentUser, db: DbSession) -> StatsOut:
    week_ago = datetime.now(UTC) - timedelta(days=7)
    uploads, uploads_this_week = (
        await db.execute(
            select(
                func.count(UploadJob.id),
                func.count(UploadJob.id).filter(UploadJob.created_at >= week_ago),
            ).where(UploadJob.user_id == user.id)
        )
    ).one()
    # count(column) skips NULLs, so the difference is the unreleased beats.
    beats, released, plays = (
        await db.execute(
            select(
                func.count(Beat.id),
                func.count(Beat.released_at),
                func.coalesce(func.sum(Beat.plays), 0),
            ).where(Beat.user_id == user.id)
        )
    ).one()
    return StatsOut(
        uploads=uploads,
        uploads_this_week=uploads_this_week,
        beats=beats,
        drafts=beats - released,
        plays=plays,
    )
