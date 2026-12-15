from fastapi import APIRouter
from sqlalchemy import desc, func, select

from app.deps import CurrentUser, DbSession
from app.models.beat import Beat
from app.models.upload import UploadJob
from app.schemas.beat import BeatOut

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
    stmt = stmt.order_by(desc(Beat.created_at)).limit(limit).offset(offset)
    beats = (await db.scalars(stmt)).all()

    # The art is stored on the upload job, not the beat; a beat uploaded more
    # than once shows its latest.
    artwork_jobs = dict(
        (
            await db.execute(
                select(UploadJob.beat_id, func.max(UploadJob.id))
                .where(
                    UploadJob.user_id == user.id,
                    UploadJob.beat_id.in_([b.id for b in beats]),
                    UploadJob.artwork_storage_path.is_not(None),
                )
                .group_by(UploadJob.beat_id)
            )
        ).all()
    )
    out = []
    for beat in beats:
        item = BeatOut.model_validate(beat)
        item.artwork_upload_id = artwork_jobs.get(beat.id)
        out.append(item)
    return out
