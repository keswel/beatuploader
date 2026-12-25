from typing import Literal

from pydantic import BaseModel

from app.models.platform import PlatformProvider


class SandboxPublished(BaseModel):
    provider: str
    external_id: str
    title: str
    tags: list[str]
    description: str | None
    files: dict[str, int]
    at: str


class SandboxOut(BaseModel):
    data_dir: str
    # Platform -> mode, for the platforms not in "ok".
    modes: dict[str, str]
    published: list[SandboxPublished]
    # The fake friend's code: they accept any request.
    friend_code: str


class SandboxMode(BaseModel):
    provider: PlatformProvider
    mode: Literal["ok", "slow", "expired", "unreachable", "refused", "crash"]
