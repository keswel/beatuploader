from typing import Annotated, Literal

from pydantic import BaseModel, Field, ValidationInfo, model_validator

from app.models.platform import PlatformProvider
from app.schemas import limits
from app.schemas.upload import BeatDescription, BeatTags, BeatTitle, description_fits

# collapsed: the logo; hover: the logo with the project name; expanded: the
# panel. The shell sizes the window to match.
CompanionMode = Literal["collapsed", "hover", "expanded"]


class CompanionForm(BaseModel):
    """The FL companion's own form, kept apart from the Upload page's draft.
    Saved as typed (BPM is still text, tags the comma-separated string)."""

    # The FL project the per-beat fields (title, BPM, key, description) were
    # typed for. The page resets those when FL has another project open.
    project: str | None = Field(default=None, max_length=limits.PROJECT_MAX_CHARS)
    title: str = Field(default="", max_length=limits.TITLE_INPUT_MAX_CHARS)
    bpm: str = Field(default="", max_length=8)
    music_key: str = Field(default="", max_length=limits.KEY_MAX_CHARS)
    tags: str = Field(default="", max_length=limits.TAGS_INPUT_MAX_CHARS)
    targets: list[PlatformProvider] = Field(default_factory=list, max_length=10)
    genre: str = Field(default="", max_length=limits.GENRE_MAX_CHARS)
    # None until the page fills in the Settings template; "" is an emptied field.
    description: str | None = Field(default=None, max_length=limits.YOUTUBE_DESCRIPTION_MAX_BYTES)


class CompanionArtworkOut(BaseModel):
    name: str
    size_bytes: int


class CompanionFormOut(BaseModel):
    form: CompanionForm
    artwork: CompanionArtworkOut | None


# driving: FL's windows are being driven. rendering: FL renders on its own.
# done / failed: shown for a moment after the render ends.
ExportPhase = Literal["driving", "rendering", "done", "failed"]


class CompanionExportOut(BaseModel):
    project: str
    phase: ExportPhase


class CompanionWindowOut(BaseModel):
    # Bumped on every change; the shell long-polls with the last one it saw.
    version: int
    mode: CompanionMode
    # True while a render drives FL's windows: the bubble must be out of the
    # way and must not take focus.
    driving: bool
    # From a render's start until a moment after it ends: the export banner
    # ("Exporting <project>…"), so a producer knows why their cursor moves.
    export: CompanionExportOut | None = None
    # The "Show bubble in FL Studio" pref.
    enabled: bool
    # The theme chosen in the main window (None: follow Windows), so the
    # companion's windows switch with it.
    theme: Literal["light", "dark"] | None = None


class CompanionWindowUpdate(BaseModel):
    mode: CompanionMode


class CompanionRunCreate(BaseModel):
    # The upload's own rules (schemas/upload.py), checked here so a title or
    # tags a platform won't take fail before FL renders, not after.
    title: Annotated[BeatTitle, Field(min_length=1)]
    bpm: int = Field(ge=limits.BPM_MIN, le=limits.BPM_MAX)
    music_key: str = Field(min_length=1, max_length=limits.KEY_MAX_CHARS)
    tags: BeatTags = Field(default_factory=list)
    targets: list[PlatformProvider] = Field(min_length=1, max_length=10)
    genre: str | None = Field(default=None, max_length=limits.GENRE_MAX_CHARS)
    description: BeatDescription | None = None

    @model_validator(mode="after")
    def _description_fits(self, info: ValidationInfo) -> "CompanionRunCreate":
        description_fits(self, info)
        return self


class CompanionRunOut(BaseModel):
    id: str
    # rendering: FL is exporting. uploading: the upload job exists (follow it
    # through GET /uploads/{upload_id}). failed: before the upload started.
    phase: Literal["rendering", "uploading", "failed"]
    message: str
    upload_id: int | None = None
