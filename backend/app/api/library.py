import json
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import String, cast, desc, func, or_, select

from app.deps import CurrentUser, DbSession
from app.models.beat import Beat
from app.models.upload import UploadJob
from app.schemas import limits
from app.schemas.beat import BeatCount, BeatOut

router = APIRouter(prefix="/library", tags=["library"])

# The longest text a search can match: one tag (a title is shorter).
_SEARCH_MAX = limits.YOUTUBE_TAGS_MAX_CHARS


def _matching(user_id: int, q: str | None) -> list:
    """The beats the Library shows for a search; the list and its count share
    it so they always agree."""
    where = [Beat.user_id == user_id]
    if q:
        match = Beat.title.ilike(f"%{q}%")
        # Tags are a JSON list, stored as json.dumps text on SQLite and
        # Postgres alike, so search that text for q encoded the same way:
        # "é" is stored as \u00e9, and a quote in q only matches a quote in
        # a tag. A q of just the list's punctuation would match every list.
        # ESCAPE '/' keeps the backslashes literal (Postgres escapes with \
        # by default).
        if q.strip("[], "):
            needle = json.dumps(q)[1:-1].replace("/", "//")
            match = or_(match, cast(Beat.tags, String).ilike(f"%{needle}%", escape="/"))
        where.append(match)
    return where


@router.get("", response_model=list[BeatOut])
async def list_beats(
    user: CurrentUser,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=_SEARCH_MAX)] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[BeatOut]:
    stmt = select(Beat).where(*_matching(user.id, q))
    # id breaks ties, so "Load more" pages never repeat or skip a beat.
    stmt = stmt.order_by(desc(Beat.created_at), desc(Beat.id)).limit(limit).offset(offset)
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


@router.get("/count", response_model=BeatCount)
async def count_beats(
    user: CurrentUser,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=_SEARCH_MAX)] = None,
) -> BeatCount:
    """What the list above would return without a limit, so the Library can
    show the real total and offer "Load more" only when there is more."""
    stmt = select(func.count(Beat.id)).where(*_matching(user.id, q))
    return BeatCount(total=await db.scalar(stmt))
