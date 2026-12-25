"""The app's own Collab, and in the sandbox a fake friend to share with."""

from __future__ import annotations

import os
import sys
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db import AsyncSessionLocal, Base
from app.services.collab.node import Collab
from app.services.collab.transport import LocalNetwork, Transport
from app.services.fl_package import Package

# The sandbox's whole network: its two PCs live in this process.
_sandbox_network = LocalNetwork()
sandbox_friend: Collab | None = None


def _documents() -> Path:
    """The Documents folder, wherever the user (or OneDrive) has put it."""
    if sys.platform == "win32":
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                return Path(os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0]))
        except OSError:
            pass
    return Path.home() / "Documents"


def _transport() -> Transport:
    if get_settings().sandbox:
        return _sandbox_network.transport()
    # Imported only once sharing is on: it loads iroh's 15 MB library.
    from app.services.collab.iroh_transport import IrohTransport

    return IrohTransport()


@lru_cache
def get_collab() -> Collab:
    settings = get_settings()
    data = Path(settings.data_dir)
    if settings.shared_dir:
        files = Path(settings.shared_dir)
    elif settings.sandbox:
        files = data / "Shared"
    else:
        files = _documents() / "Beatuploader"
    return Collab(AsyncSessionLocal, _transport, files, data / "collab")


async def start_sandbox_friend() -> None:
    """"Sam", who accepts every friend request (api/sandbox.py makes them share)."""
    global sandbox_friend
    root = Path(get_settings().data_dir) / "sandbox-friend"
    root.mkdir(exist_ok=True)
    engine = create_async_engine(f"sqlite+aiosqlite:///{(root / 'friend.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    sandbox_friend = Collab(
        sessions, _sandbox_network.transport, root / "Shared", root / "work", accept_everyone=True
    )
    await sandbox_friend.set_profile("Sam", True)


async def sandbox_friend_shares() -> None:
    """Sam shares a small made-up render with the producer."""
    if sandbox_friend is None:
        return
    me = get_collab().me
    shared = await sandbox_friend.tracks_with(me)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        out = Path(tmp)
        mp3, wav, stems = out / "Sandbox.mp3", out / "Sandbox.wav", out / "Sandbox [stems].zip"
        mp3.write_bytes(b"mp3")
        wav.write_bytes(b"wav")
        with zipfile.ZipFile(stems, "w") as zf:
            for stem in ("Drums", "Bass", "Melody"):
                zf.writestr(f"{stem}.wav", stem * 1000)
        await sandbox_friend.share(
            Package(mp3=mp3, wav=wav, stems_zip=stems),
            track_id=shared[0] if shared else None,
            title="Sandbox track",
            friends=[] if shared else [me],
            bpm=140,
            music_key="A min",
            note="From the sandbox",
            project=None,
        )
