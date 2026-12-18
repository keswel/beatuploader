"""Sandbox mode: the app with fake platforms, for agents and tests.

`beatuploader --sandbox` (the shell sets SANDBOX=1) runs the whole app, upload
pipeline included, against fake BeatStars and YouTube connectors
(services/platforms/sandbox.py). Nothing leaves the PC and no real account is
read. This module keeps the sandbox from touching the producer's real data.
"""

from __future__ import annotations

from pathlib import Path

# Marks a folder as a sandbox's own, so a later launch may reuse it and a
# folder that is someone's can never be taken over.
MARKER = ".sandbox"


class SandboxRefused(Exception):
    """The sandbox won't start; the message says what to change."""


def claim_data_dir(requested: str, real_dir: Path) -> Path:
    """The sandbox's data folder, made and marked.

    Refuses the producer's real folder (or one inside it or around it) and any
    other folder that already holds files, so the sandbox can't mix into data
    that matters.
    """
    if not requested:
        raise SandboxRefused(
            "The sandbox needs its own data folder (DATA_DIR). "
            "It never uses the real Beatuploader one."
        )
    folder = Path(requested).resolve()
    real = real_dir.resolve()
    if folder == real or real in folder.parents or folder in real.parents:
        raise SandboxRefused(
            f"{folder} is, or holds, the real Beatuploader data folder. "
            "Pick another folder for the sandbox."
        )
    if folder.exists() and not folder.is_dir():
        raise SandboxRefused(f"{folder} is a file, not a folder. Pick a folder.")
    marked = (folder / MARKER).is_file()
    if folder.exists() and not marked and any(folder.iterdir()):
        raise SandboxRefused(
            f"{folder} already has files in it and isn't a sandbox folder. "
            "Pick an empty one."
        )
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MARKER).write_text("Beatuploader sandbox data. Safe to delete.\n", encoding="utf-8")
    return folder
