from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas import limits
from app.services.collab.records import MAX_MEMBERS, Name, PeerId, RecordId

FriendIds = Annotated[list[PeerId], Field(max_length=MAX_MEMBERS)]


class CollabProfileUpdate(BaseModel):
    name: Name
    enabled: bool


class CollabFriendAdd(BaseModel):
    code: str = Field(max_length=1000)


class CollabMembersUpdate(BaseModel):
    friends: FriendIds


class CollabWorkingUpdate(BaseModel):
    working: bool


class CollabShareCreate(BaseModel):
    # A new version of this track; without it, a new track for `friends`.
    track_id: RecordId | None = None
    friends: FriendIds = Field(default_factory=list)
    title: str = Field(min_length=1, max_length=limits.TITLE_INPUT_MAX_CHARS)
    bpm: int = Field(ge=limits.BPM_MIN, le=limits.BPM_MAX)
    music_key: str = Field(min_length=1, max_length=limits.KEY_MAX_CHARS)
    note: str = Field(default="", max_length=limits.NOTE_MAX_CHARS)
    # The project open in FL, to suggest this track for it next time.
    project: str | None = Field(default=None, max_length=limits.PROJECT_MAX_CHARS)


class CollabShareOut(BaseModel):
    id: str
    phase: Literal["rendering", "sharing", "done", "failed"]
    message: str


class CollabFriendOut(BaseModel):
    id: str
    name: str
    status: Literal["friend", "incoming", "outgoing"]
    online: bool


class CollabMemberOut(BaseModel):
    id: str
    name: str
    you: bool
    online: bool
    # Since when they've said they're working on it.
    working_since: datetime | None


class CollabVersionOut(BaseModel):
    id: str
    number: int
    author: str
    yours: bool
    created_at: datetime
    note: str
    bpm: int
    music_key: str
    size_bytes: int
    stems: int
    seen: bool
    # remote: a friend has the files. wanted: on their way. ready: here.
    state: Literal["remote", "wanted", "ready"]
    done_bytes: int
    # Why nothing is arriving yet.
    waiting: str | None


class CollabTrackOut(BaseModel):
    id: str
    title: str
    # Shared by you first, so you decide who's in it.
    yours: bool
    project: str | None
    members: list[CollabMemberOut]
    # Newest first.
    versions: list[CollabVersionOut]


class CollabOut(BaseModel):
    enabled: bool
    # Turned on, but this PC couldn't connect.
    failed: bool
    name: str
    # Yours, to give to friends. Empty until sharing is on.
    code: str
    friends: list[CollabFriendOut]
    tracks: list[CollabTrackOut]
