"""What the FL companion's windows should show, for the shell's long-poll
(``api/companion.py``). Shared with ``api/fl_studio.py``: every FL render, the
Upload page's too, moves the bubble aside while it drives FL and shows the
export banner until it's done."""
from __future__ import annotations

import asyncio

from app.schemas.companion import (
    CompanionExportOut,
    CompanionMode,
    CompanionWindowOut,
    ExportPhase,
)
from app.services import local_state

# How long the banner stays up to say the export is done (or failed).
EXPORT_LINGER = 4.0


class Window:
    """Every change bumps ``version`` and wakes the long-poll."""

    def __init__(self) -> None:
        self.version = 0
        self.mode: CompanionMode = "collapsed"
        self.driving = False
        self._export: tuple[str, ExportPhase] | None = None
        # Which export a pending clear is for, so it can't clear a newer one.
        self._export_id = 0
        self._changed = asyncio.Event()

    def out(self) -> CompanionWindowOut:
        prefs = local_state.read_prefs()
        return CompanionWindowOut(
            version=self.version,
            mode=self.mode,
            driving=self.driving,
            export=CompanionExportOut(project=self._export[0], phase=self._export[1])
            if self._export
            else None,
            enabled=prefs.companion_enabled,
            theme=prefs.theme,
        )

    def set(self, *, mode: CompanionMode | None = None, driving: bool | None = None) -> None:
        if mode is not None:
            self.mode = mode
        if driving is not None:
            self.driving = driving
        self.version += 1
        self._changed.set()
        self._changed = asyncio.Event()

    def start_export(self, project: str) -> None:
        """A render is about to drive FL: the bubble moves aside and the
        banner says what's being exported."""
        self._export_id += 1
        self._export = (project, "driving")
        self.set(mode="collapsed", driving=True)

    def driven(self) -> None:
        """FL renders on its own now: the bubble may come back; the banner
        stays until the render is done."""
        if self._export and self._export[1] == "driving":
            self._export = (self._export[0], "rendering")
        self.set(driving=False)

    def finish_export(self, *, ok: bool) -> None:
        """The render ended: the banner says so for a moment, then goes."""
        if self._export:
            self._export = (self._export[0], "done" if ok else "failed")
        self.set(driving=False)
        export_id = self._export_id
        asyncio.get_running_loop().call_later(EXPORT_LINGER, self._clear_export, export_id)

    def _clear_export(self, export_id: int) -> None:
        if export_id == self._export_id and self._export is not None:
            self._export = None
            self.set()

    async def wait(self, since: int, timeout: float) -> None:
        if since != self.version:
            return
        try:
            await asyncio.wait_for(self._changed.wait(), timeout)
        except asyncio.TimeoutError:
            pass


window = Window()
