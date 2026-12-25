from typing import Literal

from pydantic import BaseModel, Field

from app.schemas import limits

FlFileRole = Literal["tagged", "master", "stems"]


class FlStudioOut(BaseModel):
    installed: bool
    name: str | None = None  # e.g. "FL Studio 2025"


class FlOpenOut(BaseModel):
    running: bool
    # The open project's name; None if FL isn't running or the project was
    # never saved.
    project: str | None = None


class FlPickOut(BaseModel):
    path: str | None  # None when the producer cancelled the picker


class FlRenderCreate(BaseModel):
    # None renders the project open in FL Studio right now.
    project_path: str | None = Field(default=None, min_length=1, max_length=1024)
    title: str = Field(min_length=1, max_length=limits.TITLE_INPUT_MAX_CHARS)
    bpm: int = Field(ge=limits.BPM_MIN, le=limits.BPM_MAX)
    music_key: str = Field(min_length=1, max_length=limits.KEY_MAX_CHARS)


class FlRenderFile(BaseModel):
    role: FlFileRole
    name: str
    size_bytes: int


class FlRenderOut(BaseModel):
    id: str
    status: Literal["rendering", "done", "failed"]
    message: str
    files: list[FlRenderFile] = Field(default_factory=list)
