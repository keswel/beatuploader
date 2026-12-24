"""Turn an FL Studio "split mixer tracks" render into the files Beatuploader uploads.

FL writes, for a project rendered as ``<stem>.wav`` with MP3 also ticked:
``<stem>.mp3`` (the full mix), ``<stem>_Master.wav`` (the full mix) and one
``<stem>_<mixer track>.wav`` per mixer track that had audio.

The producer's naming convention:
- MP3 and WAV become ``<name> [<bpm>bpm, <key>]``, e.g. ``tascam [129bpm, E min]``;
- the stems keep FL's names;
- the stems and a copy of the WAV go in a ``<name> [stems]`` folder, zipped.
"""
from __future__ import annotations

import re
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path

# Windows refuses these in file names; control characters too.
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class PackageError(Exception):
    """The render folder doesn't hold what a split render should."""


@dataclass(frozen=True)
class Package:
    mp3: Path
    wav: Path
    stems_zip: Path


def safe_name(text: str) -> str:
    """Make ``text`` usable as a Windows file name, keeping what the producer typed."""
    cleaned = _FORBIDDEN.sub("", text).strip().rstrip(". ")
    if not cleaned:
        raise PackageError("The beat name has no characters a file name can use")
    return cleaned


def beat_file_stem(name: str, bpm: int, key: str) -> str:
    return safe_name(f"{name} [{bpm}bpm, {key}]")


def find_render_outputs(render_dir: Path, stem: str) -> tuple[Path, Path, list[Path]]:
    """Return (mp3, master wav, stems) from a split render of ``<stem>.wav``."""
    mp3 = render_dir / f"{stem}.mp3"
    master = render_dir / f"{stem}_Master.wav"
    for required in (mp3, master):
        if not required.is_file() or required.stat().st_size == 0:
            raise PackageError(f"FL Studio didn't produce {required.name}")
    prefix = f"{stem}_"
    stems = sorted(
        p
        for p in render_dir.glob("*.wav")
        if p.name.startswith(prefix) and p != master and p.stat().st_size > 0
    )
    if not stems:
        # Split mixer tracks writes a file per mixer track, so a sound routed
        # straight to the Master has none.
        raise PackageError(
            "FL Studio didn't make any stems. In FL Studio, route each sound you want "
            "as a stem to its own mixer track, then render again."
        )
    return mp3, master, stems


def package_render(
    render_dir: Path, stem: str, out_dir: Path, *, name: str, bpm: int, key: str
) -> Package:
    """Rename, collect and zip a split render into ``out_dir``."""
    mp3_src, master_src, stems = find_render_outputs(render_dir, stem)
    base = beat_file_stem(name, bpm, key)
    folder_name = safe_name(f"{name} [stems]")

    out_dir.mkdir(parents=True, exist_ok=True)
    mp3 = out_dir / f"{base}.mp3"
    wav = out_dir / f"{base}.wav"
    shutil.move(mp3_src, mp3)
    shutil.move(master_src, wav)

    folder = out_dir / folder_name
    folder.mkdir()
    shutil.copy2(wav, folder / wav.name)
    for stem_file in stems:
        shutil.move(stem_file, folder / stem_file.name)

    stems_zip = out_dir / f"{folder_name}.zip"
    # The zip holds the folder itself, so unzipping gives "<name> [stems]/...".
    with zipfile.ZipFile(stems_zip, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for item in sorted(folder.iterdir()):
            zf.write(item, f"{folder_name}/{item.name}")
    shutil.rmtree(folder)
    return Package(mp3=mp3, wav=wav, stems_zip=stems_zip)
