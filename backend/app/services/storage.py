from __future__ import annotations

import re
from pathlib import Path

import aiofiles
from fastapi import HTTPException, UploadFile, status

from app.config import get_settings

# Per-role limits + allowed extensions. The frontend already enforces these via
# its dropzone, but never trust the client.
ROLE_LIMITS: dict[str, tuple[int, frozenset[str]]] = {
    "master":  (250 * 1024 * 1024, frozenset({".wav", ".wave", ".flac"})),
    "tagged":  (100 * 1024 * 1024, frozenset({".mp3"})),
    "stems":   (1024 * 1024 * 1024, frozenset({".zip", ".rar"})),  # stems can be big
    "artwork": (10 * 1024 * 1024,  frozenset({".png", ".jpg", ".jpeg", ".webp"})),
    "video":   (2 * 1024 * 1024 * 1024, frozenset({".mp4", ".mov", ".webm", ".m4v"})),
}


def storage_root() -> Path:
    root = Path(get_settings().storage_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root


def validate_upload(file: UploadFile, role: str) -> None:
    limit, allowed = ROLE_LIMITS.get(role, (0, frozenset()))
    name = (file.filename or "").lower()
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if ext not in allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{role}: extension {ext or 'unknown'!r} not allowed (expected one of {sorted(allowed)})",
        )
    # Best-effort size check via the Content-Length / .size attribute. The real
    # check happens in save_upload below, which aborts if the stream grows past
    # the limit.
    declared = getattr(file, "size", None)
    if declared is not None and declared > limit:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"{role} exceeds size limit ({limit // (1024*1024)} MB)",
        )


# Characters Windows refuses in a file name, plus control characters.
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(filename: str) -> str:
    """The producer's file name, minus any folders and what Windows refuses."""
    # Last path segment by either slash (not Path.name: on Windows "a:b" reads
    # as a drive), then only the characters Windows refuses are dropped.
    base = re.split(r"[\\/]", filename)[-1]
    return _FORBIDDEN.sub("", base).strip().rstrip(". ") or "upload.bin"


def upload_path(user_id: int, job_id: int, filename: str, role: str = "master") -> Path:
    """Where a job's file is stored: ``<user>/<job>/<role>/<the producer's name>``.

    The name is kept as the producer gave it ("tascam [129bpm, E min].mp3"):
    connectors upload under the stored file's name, and BeatStars shows it to
    buyers. The role folder keeps one job's files from colliding.
    """
    name = safe_filename(filename)
    role_dir = storage_root() / str(user_id) / str(job_id) / role
    role_dir.mkdir(parents=True, exist_ok=True)
    return role_dir / name


async def save_upload(
    user_id: int, job_id: int, file: UploadFile, role: str = "master"
) -> tuple[Path, int]:
    """Stream incoming UploadFile to disk. Returns (path, bytes_written).

    `role` is one of 'master' | 'tagged' | 'stems' | 'artwork' — affects the
    filename so multiple files for the same job don't collide.

    Validates extension before saving and enforces the per-role byte limit
    while streaming. If the stream exceeds the limit, the partial file is
    deleted before raising.
    """
    validate_upload(file, role)
    target = upload_path(user_id, job_id, file.filename or "upload.bin", role=role)
    written = await write_limited(file, target, role)
    return target, written


async def write_limited(file: UploadFile, target: Path, role: str) -> int:
    """Stream ``file`` to ``target`` under the role's byte limit; returns bytes
    written. A partial file is deleted before any error propagates."""
    limit = ROLE_LIMITS[role][0]
    written = 0
    try:
        async with aiofiles.open(target, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > limit:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=f"{role} exceeds size limit ({limit // (1024 * 1024)} MB)",
                    )
                await out.write(chunk)
    except Exception:
        # Clean up the partial file so we don't leak disk on rejection
        if target.exists():
            try:
                target.unlink()
            except OSError:
                pass
        raise
    return written


def remove_upload(path: str | None) -> None:
    if not path:
        return
    p = Path(path)
    if p.exists():
        p.unlink()
    # Drop the now-empty <role>/ and <job>/ folders (files stored before the
    # folder layout sit directly in the user's folder; leave that alone).
    if p.parent.name in ROLE_LIMITS:
        for folder in (p.parent, p.parent.parent):
            try:
                folder.rmdir()
            except OSError:
                break
