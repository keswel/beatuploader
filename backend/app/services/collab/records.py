"""The records members of a shared track pass to each other.

Each is signed by its author, so a member can pass on someone else's (they may
never be online together) and nobody can change or invent one. Everything here
arrives from another PC: it's validated before it's used."""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import BaseModel, Field, StringConstraints, ValidationError, field_validator

from app.schemas import limits
from app.services.storage import safe_filename

PeerId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$", max_length=64)]
RecordId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$", max_length=32)]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=limits.NAME_MAX_CHARS),
]

MAX_MEMBERS = 50
MAX_FILE_BYTES = 4 * 1024**3
_RESERVED = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?", re.IGNORECASE)


class BadRecord(Exception):
    """A record that's malformed or not signed by who it says."""


def windows_safe(name: str) -> bool:
    return name == safe_filename(name) and not _RESERVED.fullmatch(name)


class Member(BaseModel):
    id: PeerId
    name: Name


class TrackBody(BaseModel):
    """What a track is called and who's in it. Signed by its owner; the
    highest ``rev`` counts."""

    kind: Literal["track"] = "track"
    id: RecordId
    title: str = Field(min_length=1, max_length=limits.TITLE_INPUT_MAX_CHARS)
    rev: int = Field(ge=1)
    members: list[Member] = Field(min_length=1, max_length=MAX_MEMBERS)

    def has(self, peer: str) -> bool:
        return any(m.id == peer for m in self.members)


class SharedFile(BaseModel):
    kind: Literal["mp3", "wav", "stem"]
    name: str = Field(min_length=5, max_length=200)
    size: int = Field(ge=1, le=MAX_FILE_BYTES)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("name")
    @classmethod
    def _plain_audio_file(cls, name: str) -> str:
        # It becomes a file on this PC: no folders, nothing Windows treats
        # specially, and only audio.
        if not windows_safe(name) or not name.lower().endswith((".wav", ".mp3")):
            raise ValueError("not a plain audio file name")
        return name

    @property
    def relative(self) -> str:
        return f"Stems/{self.name}" if self.kind == "stem" else self.name


class VersionBody(BaseModel):
    """One shared render. Never changes once shared."""

    kind: Literal["version"] = "version"
    id: RecordId
    track_id: RecordId
    # One more than the highest its author knew of. Two people sharing at once
    # both make, say, v3: the author's name tells them apart.
    number: int = Field(ge=1, le=100_000)
    author_name: Name
    created_at: int = Field(ge=0, le=2**53)
    note: str = Field(default="", max_length=limits.NOTE_MAX_CHARS)
    bpm: int = Field(ge=limits.BPM_MIN, le=limits.BPM_MAX)
    music_key: str = Field(min_length=1, max_length=limits.KEY_MAX_CHARS)
    files: list[SharedFile] = Field(min_length=1, max_length=600)

    @field_validator("files")
    @classmethod
    def _one_of_each(cls, files: list[SharedFile]) -> list[SharedFile]:
        if len({f.relative.casefold() for f in files}) != len(files):
            raise ValueError("two files with the same name")
        return files

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)


class MarkBody(BaseModel):
    """"I'm working on it". Each member signs their own; the latest counts."""

    kind: Literal["mark"] = "mark"
    track_id: RecordId
    on: bool
    at: int = Field(ge=0, le=2**53)


Body = TrackBody | VersionBody | MarkBody


class Record(BaseModel):
    by: PeerId
    sig: str = Field(pattern=r"^[0-9a-f]{128}$")
    body: Annotated[Body, Field(discriminator="kind")]


def peer_id(key: Ed25519PrivateKey) -> str:
    return key.public_key().public_bytes_raw().hex()


def _signed_bytes(body: dict) -> bytes:
    return b"beatuploader-collab-1:" + json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def sign(key: Ed25519PrivateKey, body: Body) -> dict:
    data = body.model_dump(mode="json")
    return {"by": peer_id(key), "sig": key.sign(_signed_bytes(data)).hex(), "body": data}


def verify(raw: object) -> Record:
    try:
        record = Record.model_validate(raw)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(record.by)).verify(
            bytes.fromhex(record.sig), _signed_bytes(record.body.model_dump(mode="json"))
        )
    except (ValidationError, InvalidSignature, ValueError) as exc:
        raise BadRecord(type(exc).__name__) from None
    return record
