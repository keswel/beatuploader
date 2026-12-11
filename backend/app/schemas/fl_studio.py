from typing import Literal

from pydantic import BaseModel, Field

FlFileRole = Literal["tagged", "master", "stems"]


class FlStudioOut(BaseModel):
    installed: bool
    name: str | None = None  # e.g. "FL Studio 2025"
    # The FL companion is in this build (Settings shows its switches).
    companion: bool = False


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
    title: str = Field(min_length=1, max_length=200)
    bpm: int = Field(ge=20, le=400)
    music_key: str = Field(min_length=1, max_length=16)


class FlRenderFile(BaseModel):
    role: FlFileRole
    name: str
    size_bytes: int


class FlRenderOut(BaseModel):
    id: str
    status: Literal["rendering", "done", "failed"]
    message: str
    files: list[FlRenderFile] = Field(default_factory=list)
