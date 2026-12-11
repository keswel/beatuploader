"""What the FL companion's window should look like, for the shell's
long-poll (``api/companion.py``). Shared with ``api/fl_studio.py``: every FL
render, the Upload page's too, moves the bubble aside while it drives FL."""
from __future__ import annotations

import asyncio

from app.schemas.companion import CompanionMode, CompanionWindowOut
from app.services import local_state


class Window:
    """Every change bumps ``version`` and wakes the long-poll."""

    def __init__(self) -> None:
        self.version = 0
        self.mode: CompanionMode = "collapsed"
        self.driving = False
        self._changed = asyncio.Event()

    def out(self) -> CompanionWindowOut:
        return CompanionWindowOut(
            version=self.version,
            mode=self.mode,
            driving=self.driving,
            enabled=local_state.read_prefs().companion_enabled,
        )

    def set(self, *, mode: CompanionMode | None = None, driving: bool | None = None) -> None:
        if mode is not None:
            self.mode = mode
        if driving is not None:
            self.driving = driving
        self.version += 1
        self._changed.set()
        self._changed = asyncio.Event()

    async def wait(self, since: int, timeout: float) -> None:
        if since != self.version:
            return
        try:
            await asyncio.wait_for(self._changed.wait(), timeout)
        except asyncio.TimeoutError:
            pass


window = Window()
