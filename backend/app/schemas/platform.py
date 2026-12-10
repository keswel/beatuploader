from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.platform import PlatformProvider, PlatformStatus


class PlatformOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider: PlatformProvider
    status: PlatformStatus
    account_label: str | None
    connected_at: datetime | None
    last_error: str | None
    # False until the operator sets this connector's credentials (e.g.
    # SOUNDCLOUD_CLIENT_ID). The UI then shows "Coming soon", not a broken
    # Connect button.
    configured: bool = True


class BeatStarsCredentials(BaseModel):
    # BeatStars signs in by email; 254 is RFC 5321's max length.
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class BeatStarsSmsSubmit(BaseModel):
    challenge_id: str = Field(min_length=1, max_length=64)
    # SMS codes are usually 4-8 digits.
    code: str = Field(min_length=1, max_length=16)


class YouTubeAccessRequest(BaseModel):
    # The Google account the producer uses for YouTube (RFC 5321 max length).
    email: EmailStr = Field(max_length=254)


class YouTubeAccessOut(BaseModel):
    email: str
    requested_at: datetime
