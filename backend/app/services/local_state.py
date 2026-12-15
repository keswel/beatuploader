"""Desktop state that must outlive the window: the Upload draft and UI prefs.

The shell serves the app on a new random port every launch, so the page's own
storage (localStorage, IndexedDB) starts empty each time. Anything the
producer expects to still be there after a restart lives here instead, in the
app's data folder:

    <data_dir>/draft/meta.json        the Upload form's fields
    <data_dir>/draft/<role>/<name>    one file per slot, under its own name
    <data_dir>/companion/form.json    the FL companion's form
    <data_dir>/companion/artwork/<name>  its cover art
    <data_dir>/prefs.json             theme, dismissed notices

Writes go to a temporary file first and are then renamed into place, so a
crash or power cut mid-write leaves the previous version, never half a file.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

from fastapi import UploadFile
from pydantic import ValidationError

from app.config import get_settings
from app.schemas.local_state import PrefsOut
from app.services.storage import ROLE_LIMITS, safe_filename, validate_upload, write_limited

log = logging.getLogger(__name__)

ROLES = tuple(ROLE_LIMITS)


def _data_dir() -> Path:
    return Path(get_settings().data_dir)


def draft_dir() -> Path:
    return _data_dir() / "draft"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        log.exception("Couldn't read %s; ignoring it", path.name)
        return None
    return data if isinstance(data, dict) else None


# ------------------------------------------------------------------ draft

def read_meta() -> dict | None:
    return _read_json(draft_dir() / "meta.json")


def write_meta(meta: dict) -> None:
    _write_json(draft_dir() / "meta.json", meta)


def draft_file(role: str) -> Path | None:
    """The file in a slot, if there is one."""
    return _slot_file(draft_dir() / role)


def _slot_file(folder: Path) -> Path | None:
    if not folder.is_dir():
        return None
    files = [p for p in folder.iterdir() if p.is_file() and not p.name.endswith(".partial")]
    return files[0] if files else None


def draft_files() -> list[tuple[str, Path]]:
    return [(role, path) for role in ROLES if (path := draft_file(role)) is not None]


async def save_draft_file(role: str, file: UploadFile) -> Path:
    """Put ``file`` in a slot, replacing whatever was there."""
    return await _save_slot(draft_dir() / role, role, file)


async def _save_slot(folder: Path, role: str, file: UploadFile) -> Path:
    """Put ``file`` in ``folder`` as its only file.

    The new file is written beside the old one and only then swapped in, so
    the slot is never empty if the copy fails part-way.
    """
    validate_upload(file, role)
    folder.mkdir(parents=True, exist_ok=True)
    name = safe_filename(file.filename or "upload.bin")
    partial = folder / f"{name}.partial"
    await write_limited(file, partial, role)
    for old in folder.iterdir():
        if old != partial and old.is_file():
            old.unlink()
    target = folder / name
    os.replace(partial, target)
    return target


def remove_draft_file(role: str) -> None:
    shutil.rmtree(draft_dir() / role, ignore_errors=True)


def clear_draft() -> None:
    shutil.rmtree(draft_dir(), ignore_errors=True)


# -------------------------------------------------------------- companion
# The FL companion's form and cover, kept apart from the Upload draft.

def _companion_dir() -> Path:
    return _data_dir() / "companion"


def read_companion_form() -> dict | None:
    return _read_json(_companion_dir() / "form.json")


def write_companion_form(form: dict) -> None:
    _write_json(_companion_dir() / "form.json", form)


def companion_artwork() -> Path | None:
    return _slot_file(_companion_dir() / "artwork")


async def save_companion_artwork(file: UploadFile) -> Path:
    return await _save_slot(_companion_dir() / "artwork", "artwork", file)


def remove_companion_artwork() -> None:
    shutil.rmtree(_companion_dir() / "artwork", ignore_errors=True)


# ------------------------------------------------------------------ prefs

def read_prefs() -> PrefsOut:
    try:
        return PrefsOut.model_validate(_read_json(_data_dir() / "prefs.json") or {})
    except ValidationError:
        log.warning("Ignoring unreadable prefs")
        return PrefsOut()


def write_prefs(prefs: PrefsOut) -> None:
    _write_json(_data_dir() / "prefs.json", prefs.model_dump(mode="json"))


def update_prefs(**changes) -> PrefsOut:
    """Merge `changes` into the saved prefs and write them back."""
    prefs = read_prefs().model_copy(update=changes)
    write_prefs(prefs)
    return prefs


# ------------------------------------------------------------------ FL LEDs

def fl_led_colours() -> list[dict]:
    """The FL render dialog's LED colours seen so far, as {"off": rgb, "on":
    rgb} pairs: one per theme the render has met (services/fl_render.py)."""
    pairs = (_read_json(_data_dir() / "fl_leds.json") or {}).get("pairs")
    return pairs if isinstance(pairs, list) else []


def save_fl_led_colours(pairs: list[dict]) -> None:
    _write_json(_data_dir() / "fl_leds.json", {"pairs": pairs})
