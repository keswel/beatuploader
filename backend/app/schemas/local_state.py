from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.platform import PlatformProvider
from app.schemas import limits

DraftRole = Literal["tagged", "master", "stems", "artwork", "video"]


class DraftMeta(BaseModel):
    """The Upload form as typed, before validation: BPM is still text, tags
    still the comma-separated string, so a half-filled form round-trips."""

    title: str = Field(default="", max_length=limits.TITLE_INPUT_MAX_CHARS)
    tags: str = Field(default="", max_length=limits.TAGS_INPUT_MAX_CHARS)
    bpm: str = Field(default="", max_length=8)
    music_key: str = Field(default="", max_length=limits.KEY_MAX_CHARS)
    price: str = Field(default="", max_length=16)
    license_type: str = Field(default="AUTO", max_length=32)
    genre: str = Field(default="", max_length=limits.GENRE_MAX_CHARS)
    # None until the form fills in the producer's template; "" is an emptied field.
    description: str | None = Field(default=None, max_length=limits.YOUTUBE_DESCRIPTION_MAX_BYTES)
    targets: list[PlatformProvider] = Field(default_factory=list, max_length=10)


class DraftFileOut(BaseModel):
    role: DraftRole
    name: str
    size_bytes: int
    # When the copy was made: a re-export after this isn't what's in the slot.
    saved_at: datetime


class DraftOut(BaseModel):
    meta: DraftMeta | None
    files: list[DraftFileOut]


class PrefsOut(BaseModel):
    theme: Literal["light", "dark"] | None = None
    dev_notice_dismissed: bool = False
    # The first-launch welcome was closed.
    welcome_seen: bool = False
    # Set by POST /platforms/youtube/access-request once the hosted waitlist
    # took the request; not writable through PATCH /prefs.
    youtube_access_email: str | None = None
    youtube_access_requested_at: datetime | None = None
    # The bubble over FL Studio (tray menu and Settings).
    companion_enabled: bool = True
    # Start in the tray when Windows starts (services/autostart.py).
    start_with_windows: bool = False


class PrefsUpdate(BaseModel):
    # Only the fields sent are applied (exclude_unset), so these defaults are
    # never written. null means "follow Windows" for theme; the switches are
    # on/off, so a null there is a 422 rather than a value prefs.json can't hold.
    theme: Literal["light", "dark"] | None = None
    dev_notice_dismissed: bool = False
    welcome_seen: bool = False
    companion_enabled: bool = True
    start_with_windows: bool = False
