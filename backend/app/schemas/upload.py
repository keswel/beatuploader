from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationInfo
from pydantic_core import PydanticCustomError

from app.models.platform import PlatformProvider
from app.models.upload import UploadStatus
from app.schemas import limits


# What YouTube and BeatStars accept (schemas/limits.py), checked when an upload
# is created so the producer hears it up front instead of a platform cutting or
# refusing it. Retry validates its stored payload with context={"stored": True}
# and skips these: that payload was accepted under the rules of its day, and
# the connectors still trim to fit.
def _stored(info: ValidationInfo) -> bool:
    return bool(info.context and info.context.get("stored"))


def _check_title(title: str, info: ValidationInfo) -> str:
    if not _stored(info) and len(title.strip()) > limits.TITLE_MAX_CHARS:
        raise PydanticCustomError(
            "platform_limit",
            "{n} characters; BeatStars allows {max}, so keep it to {max}",
            {"n": len(title.strip()), "max": limits.TITLE_MAX_CHARS},
        )
    return title


def _check_tags(tags: list[str], info: ValidationInfo) -> list[str]:
    used = limits.youtube_tags_length(tags)
    if not _stored(info) and used > limits.YOUTUBE_TAGS_MAX_CHARS:
        raise PydanticCustomError(
            "platform_limit",
            "{n} characters; YouTube allows {max} in all, so remove a few",
            {"n": used, "max": limits.YOUTUBE_TAGS_MAX_CHARS},
        )
    return tags


def _check_description(text: str, info: ValidationInfo) -> str:
    used = limits.youtube_description_bytes(text)
    if not _stored(info) and used > limits.YOUTUBE_DESCRIPTION_MAX_BYTES:
        raise PydanticCustomError(
            "platform_limit",
            "too long for YouTube by {over} (emoji and accents count extra), so shorten it",
            {"over": used - limits.YOUTUBE_DESCRIPTION_MAX_BYTES},
        )
    return text


# Shared with the FL companion's run (schemas/companion.py), so both check the
# same rules before anything renders or uploads.
BeatTitle = Annotated[str, Field(max_length=255), AfterValidator(_check_title)]
# The caps only bound the input: YouTube's 500-character total (one tag, or
# 250 one-letter tags and their commas) is always the limit that's reached first.
BeatTags = Annotated[
    list[Annotated[str, Field(max_length=limits.YOUTUBE_TAGS_MAX_CHARS)]],
    Field(max_length=limits.YOUTUBE_TAGS_MAX_CHARS // 2),
    AfterValidator(_check_tags),
]
BeatDescription = Annotated[str, Field(max_length=5000), AfterValidator(_check_description)]


class UploadCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=512)
    size_bytes: int = Field(ge=0)
    targets: list[PlatformProvider] = Field(default_factory=list, min_length=1)
    title: BeatTitle | None = None
    tags: BeatTags | None = None
    bpm: int | None = Field(default=None, ge=20, le=400)
    music_key: str | None = Field(default=None, max_length=16)
    price_cents: int | None = Field(default=None, ge=0)
    # See UploadJob.license_type.
    license_type: str | None = Field(default="AUTO", max_length=32)
    # See UploadJob.genre.
    genre: str | None = Field(default=None, max_length=64)
    # The YouTube description. "" = none; None = the user's template.
    description: BeatDescription | None = None


class UploadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    size_bytes: int
    progress: int
    status: UploadStatus
    targets: dict
    error: str | None
    created_at: datetime
    updated_at: datetime
    # Set by the API when the job has cover art on disk; the thumbnail is
    # GET /api/uploads/{id}/artwork.
    has_artwork: bool = False
    # The title it was uploaded as (from the stored request), so the Upload
    # page can warn before the same beat goes up twice.
    title: str | None = None
