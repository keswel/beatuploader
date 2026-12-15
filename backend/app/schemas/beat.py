from datetime import datetime

from pydantic import BaseModel, ConfigDict


class BeatOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    bpm: int | None
    music_key: str | None
    tags: list[str]
    price_cents: int | None
    plays: int
    platform_statuses: dict
    released_at: datetime | None
    created_at: datetime
    # The beat's latest upload job that has cover art (GET /uploads/{id}/artwork).
    artwork_upload_id: int | None = None


class BeatCount(BaseModel):
    total: int
