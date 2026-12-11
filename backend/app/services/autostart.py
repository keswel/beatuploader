"""Start Beatuploader with Windows: the per-user Run entry for the shell.

The shell passes its own path as ``BEATUPLOADER_SHELL_EXE`` in installed
builds only, so a dev build never registers itself. It starts in the tray
when launched with ``--hidden``.
"""
from __future__ import annotations

import os
import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "Beatuploader"


class AutostartUnavailable(Exception):
    """This build can't register itself (dev build, or not Windows)."""


def shell_exe() -> str | None:
    return os.environ.get("BEATUPLOADER_SHELL_EXE") or None


def command(exe: str) -> str:
    return f'"{exe}" --hidden'


def set_enabled(enabled: bool) -> None:
    exe = shell_exe()
    if sys.platform != "win32" or exe is None:
        raise AutostartUnavailable
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command(exe))
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
