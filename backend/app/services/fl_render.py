"""Render an FL Studio project to MP3, WAV and stems by driving FL's own export.

FL's command line (``FL64.exe /R``) renders MP3 and WAV but ignores "Split
mixer tracks", so stems need the export dialog. This does what a producer
does: open the project, press Ctrl+R, name the file, tick MP3 and Split mixer
tracks, press Start. Windows-only (ctypes + winreg); everything blocks, so
callers run it in a thread.

Before launching, FL's saved export settings are set to the producer profile
(WAV 32-bit float, MP3 320 kbps, 64-point sinc). FL reads those when the
dialog opens. Split mixer tracks and the MP3 format aren't taken from there,
so those two are clicked. The originals are put back afterwards.

FL is closed by ending its process, never through its save prompt, so the
project file is never written.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

log = logging.getLogger(__name__)

StatusCallback = Callable[[str], None]


class FlRenderError(Exception):
    """A render failure with a message that's safe to show the producer."""


@dataclass(frozen=True)
class FlInstall:
    exe: Path
    name: str  # e.g. "FL Studio 2025"
    registry_key: str  # e.g. r"Software\Image-Line\FL Studio 25"


# ---------------------------------------------------------------- install

def _registry_name(folder_name: str) -> str | None:
    """'FL Studio 2025' -> 'FL Studio 25'; 'FL Studio 21' -> 'FL Studio 21'."""
    m = re.fullmatch(r"FL Studio (\d+)", folder_name)
    if not m:
        return None  # "FL Studio BETA", "FL Studio ASIO", ...
    version = int(m.group(1))
    if version >= 2000:
        version -= 2000
    return f"FL Studio {version}"


_UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"


def _uninstall_entries() -> list[tuple[str, str]]:
    """(DisplayName, UninstallString) of every program in Windows' uninstall
    list, machine-wide (both registry views) and per user. Read-only."""
    if sys.platform != "win32":
        return []
    import winreg

    entries: list[tuple[str, str]] = []
    roots = (
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, 0),
    )
    for hive, view in roots:
        try:
            uninstall = winreg.OpenKey(hive, _UNINSTALL_KEY, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with uninstall:
            for i in range(winreg.QueryInfoKey(uninstall)[0]):
                try:
                    with winreg.OpenKey(uninstall, winreg.EnumKey(uninstall, i)) as k:
                        name = winreg.QueryValueEx(k, "DisplayName")[0]
                        command = winreg.QueryValueEx(k, "UninstallString")[0]
                except OSError:
                    continue
                if isinstance(name, str) and isinstance(command, str):
                    entries.append((name, command))
    return entries


def _uninstaller_folder(command: str) -> Path | None:
    """The folder of an UninstallString's program: FL's uninstall.exe sits in
    its install folder. Quoted or not, arguments or not."""
    command = command.strip()
    if command.startswith('"'):
        exe = command[1:].split('"', 1)[0]
    else:
        m = re.match(r"(.+?\.exe)\b", command, re.IGNORECASE)
        exe = m.group(1) if m else command
    # A registry value is a Windows path whatever the host, so the tests can run anywhere.
    return Path(PureWindowsPath(exe).parent) if exe else None


def find_install(program_files: Path | None = None) -> FlInstall | None:
    """The newest FL Studio installed, if any.

    Windows' uninstall list knows where each edition went (a custom folder
    too); Program Files\\Image-Line is the fallback for an install it lacks."""
    candidates: list[tuple[str, Path]] = []
    for name, command in _uninstall_entries():
        folder = _uninstaller_folder(command)
        if folder is not None:
            candidates.append((name, folder))
    if program_files is None and os.environ.get("ProgramFiles"):
        program_files = Path(os.environ["ProgramFiles"])
    root = program_files / "Image-Line" if program_files else None
    if root is not None and root.is_dir():
        candidates.extend((folder.name, folder) for folder in root.iterdir())

    best: tuple[int, FlInstall] | None = None
    for name, folder in candidates:
        reg = _registry_name(name)
        exe = folder / "FL64.exe"
        if reg is None or not exe.is_file():
            continue
        version = int(reg.rsplit(" ", 1)[1])
        install = FlInstall(exe=exe, name=name, registry_key=rf"Software\Image-Line\{reg}")
        if best is None or version > best[0]:
            best = (version, install)
    return best[1] if best else None


def _pids(image: str) -> list[int]:
    """Processes running ``image`` (e.g. "FL64.exe"), from Windows' process
    list. Asked often (the Upload page and the FL companion poll whether FL
    is open), so it reads the list directly: running ``tasklist`` for it took
    ~300 ms and a new process each time; this takes a few ms."""
    if sys.platform != "win32":
        return []
    snapshot = _kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, -1, ctypes.c_void_p(-1).value):
        return []
    entry = _PROCESSENTRY32W(dwSize=ctypes.sizeof(_PROCESSENTRY32W))
    found: list[int] = []
    try:
        more = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() == image.lower():
                found.append(entry.th32ProcessID)
            more = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snapshot)
    return found


def _fl_pids() -> list[int]:
    return _pids("FL64.exe")


def is_fl_running() -> bool:
    return bool(_fl_pids())


@dataclass(frozen=True)
class OpenProject:
    pid: int
    window: int
    name: str | None  # None for a project that has never been saved


def project_name_from_title(title: str) -> str | None:
    """'my beat.flp - FL Studio 2025' -> 'my beat'; 'FL Studio 2025' -> None."""
    m = re.match(r"^(.+)\.flp - FL Studio", title)
    return m.group(1) if m else None


def find_open_project() -> OpenProject | None:
    """The project in the running FL Studio, from its main window's title."""
    if sys.platform != "win32":
        return None
    for pid in _fl_pids():
        for hwnd, title, _cls in _windows(pid):
            if "FL Studio" in title and not title.startswith("Rendering to"):
                return OpenProject(pid=pid, window=hwnd, name=project_name_from_title(title))
    return None


# ------------------------------------------------------- saved settings

# (subkey, value name, value) FL reads when the export dialog opens.
# Indices are FL's own: WFBox 2 = 32-bit float, MP3BitrateSlider 13 = 320 kbps,
# IPBox 5 / Interpolation 6 = 64-point sinc.
EXPORT_PROFILE: tuple[tuple[str, str, str], ...] = (
    ("General\\WAVRenderForm", "WFBox", "2"),
    ("General\\WAVRenderForm", "MP3BitrateSlider", "13"),
    ("General\\WAVRenderForm", "IPBox", "5"),
    ("General\\Render (master)", "Interpolation", "6"),
)


class SavedSettings:
    """Set FL's export profile for one render and put the originals back."""

    def __init__(self, registry_key: str) -> None:
        self._key = registry_key
        self._original: list[tuple[str, str, object | None, int | None]] = []

    def __enter__(self) -> SavedSettings:
        import winreg

        for sub, name, value in EXPORT_PROFILE:
            path = f"{self._key}\\{sub}"
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
                try:
                    old, kind = winreg.QueryValueEx(k, name)
                except FileNotFoundError:
                    old, kind = None, None
                self._original.append((path, name, old, kind))
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        return self

    def __exit__(self, *exc: object) -> None:
        import winreg

        for path, name, old, kind in reversed(self._original):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_WRITE) as k:
                    if old is None:
                        winreg.DeleteValue(k, name)
                    else:
                        winreg.SetValueEx(k, name, 0, kind, old)
            except OSError:
                log.exception("Couldn't restore FL setting %s\\%s", path, name)


# ------------------------------------------------------------- win32

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32")
    _kernel32 = ctypes.WinDLL("kernel32")
    _dwmapi = ctypes.WinDLL("dwmapi")

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _gdi32.GetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.GetPixel.restype = wintypes.DWORD

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
        ]

    _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi32.CreateCompatibleDC.restype = wintypes.HDC
    _gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    _gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.UINT,
    ]
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.DeleteDC.argtypes = [wintypes.HDC]
    _user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    _user32.SendMessageTimeoutW.restype = wintypes.LPARAM
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _user32.WaitForInputIdle.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _user32.WaitForInputIdle.restype = wintypes.DWORD
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND

    class _GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND),
            ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND),
            ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND),
            ("hwndCaret", wintypes.HWND),
            ("rcCaret", wintypes.RECT),
        ]

    _user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


_KEYUP = 0x0002
_UNICODE = 0x0004
_VK_CONTROL, _VK_RETURN, _VK_F24 = 0x11, 0x0D, 0x87


def _send(*inputs: object) -> None:
    arr = (_INPUT * len(inputs))(*inputs)
    _user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))


def _key(vk: int, up: bool = False) -> object:
    return _INPUT(type=1, u=_INPUTUNION(ki=_KEYBDINPUT(wVk=vk, dwFlags=_KEYUP if up else 0)))


def _press(vk: int, *, ctrl: bool = False) -> None:
    keys = [_key(vk), _key(vk, up=True)]
    if ctrl:
        keys = [_key(_VK_CONTROL), *keys, _key(_VK_CONTROL, up=True)]
    _send(*keys)


def _type(text: str) -> None:
    units = text.encode("utf-16-le")
    for i in range(0, len(units), 2):
        code = int.from_bytes(units[i : i + 2], "little")
        _send(
            _INPUT(type=1, u=_INPUTUNION(ki=_KEYBDINPUT(wScan=code, dwFlags=_UNICODE))),
            _INPUT(type=1, u=_INPUTUNION(ki=_KEYBDINPUT(wScan=code, dwFlags=_UNICODE | _KEYUP))),
        )


_WM_SETTEXT, _WM_GETTEXT = 0x000C, 0x000D
_SMTO_ABORTIFHUNG = 0x0002


def _message(hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
    """SendMessage that gives up after 2 s instead of hanging on a stuck FL."""
    result = ctypes.c_size_t()
    return bool(_user32.SendMessageTimeoutW(
        hwnd, msg, wparam, lparam, _SMTO_ABORTIFHUNG, 2000, ctypes.byref(result)
    ))


def _focused_control(hwnd: int) -> int | None:
    """The control with keyboard focus in ``hwnd``'s thread (another process's)."""
    thread = _user32.GetWindowThreadProcessId(hwnd, None)
    info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
    if not thread or not _user32.GetGUIThreadInfo(thread, ctypes.byref(info)):
        return None
    return info.hwndFocus


def _fill_focused_field(dialog: int, text: str) -> None:
    """Put ``text`` in the dialog's focused text box in one step.

    Typing it key by key took a second or two, and any key the producer pressed
    meanwhile went into the path. WM_SETTEXT replaces the whole text at once
    without the keyboard or the clipboard; reading it back confirms it took.
    If the focused control isn't a text box, fall back to typing."""
    field = _focused_control(dialog)
    if field:
        cls = ctypes.create_unicode_buffer(64)
        _user32.GetClassNameW(field, cls, 64)
        if cls.value == "Edit":
            value = ctypes.create_unicode_buffer(text)
            _message(field, _WM_SETTEXT, 0, ctypes.addressof(value))
            back = ctypes.create_unicode_buffer(len(text) + 2)
            _message(field, _WM_GETTEXT, len(back), ctypes.addressof(back))
            if back.value == text:
                return
    log.warning("Couldn't set the export path directly; typing it instead")
    _press(ord("A"), ctrl=True)
    _type(text)


def _click(x: int, y: int) -> None:
    _user32.SetCursorPos(x, y)
    time.sleep(0.1)
    # SendInput presses the physical button, so with the buttons swapped (a
    # left-handed mouse) the left one would right-click.
    swapped = _user32.GetSystemMetrics(23)  # SM_SWAPBUTTON
    press, release = (0x0008, 0x0010) if swapped else (0x0002, 0x0004)
    down = _INPUT(type=0, u=_INPUTUNION(mi=_MOUSEINPUT(dwFlags=press)))
    up = _INPUT(type=0, u=_INPUTUNION(mi=_MOUSEINPUT(dwFlags=release)))
    _send(down)
    time.sleep(0.05)
    _send(up)


def _windows(pid: int) -> list[tuple[int, str, str]]:
    """Visible top-level windows of ``pid``: (hwnd, title, class name)."""
    found: list[tuple[int, str, str]] = []

    def visit(hwnd: int, _: int) -> bool:
        if _user32.IsWindowVisible(hwnd):
            owner = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid:
                title = ctypes.create_unicode_buffer(512)
                _user32.GetWindowTextW(hwnd, title, 512)
                cls = ctypes.create_unicode_buffer(256)
                _user32.GetClassNameW(hwnd, cls, 256)
                found.append((hwnd, title.value, cls.value))
        return True

    _user32.EnumWindows(_WNDENUMPROC(visit), 0)
    return found


def _wait_window(pid: int, match: Callable[[str, str], bool], timeout: float) -> int | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for hwnd, title, cls in _windows(pid):
            if match(title, cls):
                return hwnd
        time.sleep(0.5)
    return None


def _focus(hwnd: int) -> None:
    """Bring ``hwnd`` to the front. Windows only lets the process that had the
    last input do that, so join the foreground thread's input first."""
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    for _ in range(6):
        fg = _user32.GetForegroundWindow()
        fg_thread = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
        me = _kernel32.GetCurrentThreadId()
        attached = bool(fg_thread) and fg_thread != me and _user32.AttachThreadInput(me, fg_thread, True)
        _user32.SetForegroundWindow(hwnd)
        _user32.BringWindowToTop(hwnd)
        if attached:
            _user32.AttachThreadInput(me, fg_thread, False)
        time.sleep(0.3)
        if _user32.GetForegroundWindow() == hwnd:
            return
        # An unused key press counts as our input, which unlocks SetForegroundWindow.
        _press(_VK_F24)
    raise FlRenderError("Couldn't bring FL Studio to the front. Click its window and try again.")


def _frame(hwnd: int) -> tuple[int, int, int, int]:
    """The window's visible bounds (without the invisible resize border)."""
    rect = wintypes.RECT()
    if _dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        _user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


Patch = tuple[tuple[int, int, int], ...]


def _patch(x: int, y: int) -> Patch:
    """The screen's colours in a small grid around an LED, as (r, g, b).

    One copy of the 9 x 9 area (BitBlt), then every other pixel of it: a
    GetPixel per pixel costs ~7 ms each on a composited desktop, and reads
    are repeated until an LED holds still."""
    screen = _user32.GetDC(0)
    mem = _gdi32.CreateCompatibleDC(screen)
    bitmap = _gdi32.CreateCompatibleBitmap(screen, 9, 9)
    old = _gdi32.SelectObject(mem, bitmap)
    try:
        _gdi32.BitBlt(mem, 0, 0, 9, 9, screen, x - 4, y - 4, 0x00CC0020)  # SRCCOPY
        info = _BITMAPINFOHEADER(
            ctypes.sizeof(_BITMAPINFOHEADER), 9, -9, 1, 32, 0, 0, 0, 0, 0, 0
        )  # top-down, 32-bit BGRA
        buf = (ctypes.c_ubyte * (9 * 9 * 4))()
        _gdi32.GetDIBits(mem, bitmap, 0, 9, buf, ctypes.byref(info), 0)
        return tuple(
            (buf[i + 2], buf[i + 1], buf[i])
            for dy in range(0, 9, 2)
            for dx in range(0, 9, 2)
            for i in [(dy * 9 + dx) * 4]
        )
    finally:
        _gdi32.SelectObject(mem, old)
        _gdi32.DeleteObject(bitmap)
        _gdi32.DeleteDC(mem)
        _user32.ReleaseDC(0, screen)


def _settled_patch(x: int, y: int, timeout: float = 3.0, steady: int = 6) -> Patch:
    """The LED's colours once they've held still for ``steady`` reads in a row
    (50 ms apart): the dialog may still be painting (it appears before its
    options do, and a half-painted dialog holds still for a moment too).
    "Still" is no change a click would make: a real screen's pixels jitter a
    little, so exact equality would never come."""
    deadline = time.monotonic() + timeout
    last, same = _patch(x, y), 0
    while time.monotonic() < deadline and same < steady:
        time.sleep(0.05)
        now = _patch(x, y)
        same = same + 1 if not _changed(last, now) else 0
        last = now
    return last


# FL themes colour their LEDs differently (green by default, anything in a
# custom theme), so the LED's colour can't say on or off. A click that took
# changes it, and in every theme the lit LED is the brighter, more saturated
# of the two.
_CHANGE_THRESHOLD = 24


def _changed(a: Patch, b: Patch) -> bool:
    diff = sum(abs(p - q) for pa, pb in zip(a, b, strict=False) for p, q in zip(pa, pb, strict=False))
    return diff / len(a) > _CHANGE_THRESHOLD


# What the render has learned of each theme's LEDs: a confirmed click shows a
# theme's off and on colours, so later renders can tell an LED is already on
# without clicking it (which made it flicker on, off, on). Keyed by the colours
# themselves, so a new theme just isn't recognised until its first click.
_COLOUR_MATCH = 12  # largest channel difference still the same colour
_REMEMBERED_THEMES = 8


def _colour(patch: Patch) -> tuple[int, int, int]:
    return tuple(round(sum(px[i] for px in patch) / len(patch)) for i in range(3))  # type: ignore[return-value]


def _near(a, b) -> bool:
    return max(abs(p - q) for p, q in zip(a, b, strict=False)) <= _COLOUR_MATCH


def _remembered() -> list[dict]:
    try:
        from app.services.local_state import fl_led_colours

        return fl_led_colours()
    except Exception:  # the memory is a shortcut; without it, click and compare
        log.exception("Couldn't read the remembered LED colours")
        return []


def _remember(pairs: list[dict]) -> None:
    try:
        from app.services.local_state import save_fl_led_colours

        save_fl_led_colours(pairs[-_REMEMBERED_THEMES:])
    except Exception:
        log.exception("Couldn't save the LED colours")


def _known_on(colour) -> bool:
    """Whether ``colour`` is a remembered lit LED, and not also a remembered
    unlit one (two themes can't both be trusted then)."""
    pairs = _remembered()
    lit = any(_near(colour, p.get("on", ())) for p in pairs)
    unlit = any(_near(colour, p.get("off", ())) for p in pairs)
    return lit and not unlit


def _learn(off, on) -> None:
    pairs = [
        p for p in _remembered()
        if not (_near(p.get("off", ()), off) and _near(p.get("on", ()), on))
    ]
    _remember([*pairs, {"off": list(off), "on": list(on)}])


def forget_led_colours() -> None:
    """After a render that a remembered colour may have misled."""
    _remember([])


def _vividness(patch: Patch) -> float:
    # Brightness (the top channel) plus saturation (top minus bottom channel).
    return sum(2 * max(px) - min(px) for px in patch) / len(patch)


def _dpi_aware() -> None:
    # Pixel reads and clicks must use the same physical coordinates as the
    # window bounds; per-monitor-v2 awareness gives that.
    try:
        _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        pass


# ------------------------------------------------------------- render

# Positions in FL's render dialog, measured from its visible top-left corner
# on a 433 px wide dialog at 100% scale. Scaled to the real size.
_DIALOG_WIDTH = 433
_WAV_LED = (17, 134)
_MP3_LED = (71, 134)
_SPLIT_LED = (196, 423)


@dataclass(frozen=True)
class _Layout:
    start: tuple[int, int]
    # FL 2026's "Include: Master" under Split mixer tracks: off, a split
    # render has no _Master.wav.
    include_master: tuple[int, int] | None = None


# The dialog's height, by FL version. FL 2026 added the "Include: Master /
# Current" row (shown whether Split is on or off), so its dialog is 21 px
# taller and Start is lower.
_LAYOUTS = {
    611: _Layout(start=(391, 587)),  # FL Studio 2025
    632: _Layout(start=(391, 608), include_master=(257, 442)),  # FL Studio 2026
}
# Scaling only rounds, so a measured dialog keeps its shape to well within
# this; the closest two known shapes differ by 3.4%.
_SHAPE_TOLERANCE = 0.015


def _at(frame: tuple[int, int, int, int], point: tuple[int, int]) -> tuple[int, int]:
    left, top, right, _ = frame
    scale = (right - left) / _DIALOG_WIDTH
    return left + round(point[0] * scale), top + round(point[1] * scale)


def _check_layout(dialog: int) -> _Layout:
    """The positions only fit the dialogs they were measured on. Scaling keeps
    a dialog's shape, so an unknown shape means an unknown layout (another FL
    version): stop rather than click blind."""
    left, top, right, bottom = _frame(dialog)
    ratio = (bottom - top) / max(right - left, 1)
    for height, layout in _LAYOUTS.items():
        if abs(ratio / (height / _DIALOG_WIDTH) - 1) <= _SHAPE_TOLERANCE:
            return layout
    raise FlRenderError(
        "FL Studio's render window isn't laid out the way Beatuploader knows "
        "(another FL version?), so it stopped instead of clicking blind."
    )


def _check_uncovered(dialog: int, x: int, y: int) -> None:
    """Reads and clicks go to the screen, so whatever is on top at (x, y) gets
    them: a window over the dialog (an always-on-top overlay, a notification)
    or the dialog partly off-screen would be read or clicked instead."""
    hwnd = _user32.WindowFromPoint(wintypes.POINT(x, y))
    if not hwnd or _user32.GetAncestor(hwnd, 2) != dialog:  # GA_ROOT
        raise FlRenderError(
            "Something is covering FL Studio's render window. Move it out of the "
            "way, or bring the render window fully on screen, and try again."
        )


def _ensure_on(dialog: int, point: tuple[int, int], label: str) -> None:
    """Click the LED, then judge by how its colour changed: no change means
    the click missed; a duller colour means it was already on, so click it
    back. Unlike checking for one colour, this works with any FL theme."""
    frame = _frame(dialog)
    x, y = _at(frame, point)
    # Read colours with the cursor off the LED, so a hover highlight isn't
    # taken for a change. The middle of the title bar is safe to rest on.
    rest = ((frame[0] + frame[2]) // 2, frame[1] + 8)
    failed = FlRenderError(
        f"Couldn't turn on \"{label}\" in FL Studio's render window. "
        "This FL version's layout may differ."
    )

    def toggle(start: Patch) -> Patch:
        """Click, then wait for the LED to change (a slow repaint isn't a miss),
        and read it once it's settled. Unchanged after 2 s: the click missed."""
        _focus(dialog)
        _check_uncovered(dialog, x, y)
        _click(x, y)
        _user32.SetCursorPos(*rest)
        deadline = time.monotonic() + 2.0
        now = _patch(x, y)
        while not _changed(start, now) and time.monotonic() < deadline:
            time.sleep(0.05)
            now = _patch(x, y)
        return _settled_patch(x, y) if _changed(start, now) else now

    _user32.SetCursorPos(*rest)
    _check_uncovered(dialog, x, y)
    before = _settled_patch(x, y)
    if _known_on(_colour(before)):
        return  # this theme's lit colour, seen confirmed before: no click
    after = toggle(before)
    if not _changed(before, after):
        raise failed
    if _vividness(after) > _vividness(before):
        _learn(off=_colour(before), on=_colour(after))
        return
    # It was on and that click turned it off: turn it back on.
    if _changed(before, toggle(after)):
        raise failed
    _learn(off=_colour(after), on=_colour(before))


def _closed(path: Path) -> bool:
    """Whether no one has ``path`` open: FL holds each output open while it
    writes it, so this is FL's own "done" for that file."""
    if sys.platform != "win32":
        return True
    # GENERIC_READ with no sharing, OPEN_EXISTING: fails while FL has it open.
    handle = _kernel32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        return False
    _kernel32.CloseHandle(handle)
    return True


def _wait_for_render(
    out_dir: Path, stem: str, alive: Callable[[], bool], timeout: float, start_timeout: float = 30
) -> None:
    """FL creates every output file empty first and fills them at the end, then
    deletes the ones with no audio. Done = the master and MP3 have data, no
    empty files are left, FL has closed them all, and nothing changed since
    the last look (a second ago).

    FL creates all of its outputs the moment it starts, so no file soon after
    Start means it never started, and a missing master or MP3 once there are
    files means that option is off: both fail now, not after ``timeout``."""
    master = out_dir / f"{stem}_Master.wav"
    mp3 = out_dir / f"{stem}.mp3"
    started = time.monotonic()
    deadline = started + timeout
    first_files: float | None = None
    last: tuple | None = None
    while time.monotonic() < deadline:
        if not alive():
            raise FlRenderError("FL Studio closed before the render finished.")
        files = sorted((p.name, p.stat().st_size) for p in out_dir.iterdir() if p.is_file())
        sizes = dict(files)
        now = time.monotonic()
        if not files and now - started > start_timeout:
            raise FlRenderError("FL Studio's render didn't start. Check its window.")
        if files and first_files is None:
            first_files = now
        # A beat after the first files, the rest FL makes are there too.
        if first_files is not None and now - first_files >= 1:
            for name, what in ((master.name, "WAV"), (mp3.name, "MP3")):
                if name not in sizes:
                    forget_led_colours()  # in case a remembered colour misled us
                    raise FlRenderError(
                        f"FL Studio isn't rendering the {what}: its option in the render "
                        "window didn't stay on. Try again."
                    )
        ready = (
            sizes.get(master.name, 0) > 0
            and sizes.get(mp3.name, 0) > 0
            and all(size > 0 for _, size in files)
        )
        snapshot = tuple(files)
        if snapshot != last:
            last = snapshot
        elif ready and all(_closed(out_dir / name) for name, _ in files):
            return
        time.sleep(1)
    raise FlRenderError("FL Studio took too long to render. Check its window.")


def render_project(
    install: FlInstall,
    project: Path,
    out_dir: Path,
    on_status: StatusCallback = lambda _: None,
    *,
    load_timeout: float = 300,
    render_timeout: float = 1800,
) -> str:
    """Render ``project`` into the empty ``out_dir``. Returns the file stem FL
    used (the project's name); see ``fl_package`` for the files it makes."""
    if sys.platform != "win32":
        raise FlRenderError("Rendering from FL Studio works on Windows only.")
    if is_fl_running():
        raise FlRenderError("Close FL Studio first. Beatuploader opens your project itself.")
    _dpi_aware()
    stem = project.stem

    with SavedSettings(install.registry_key):
        on_status("Opening your project in FL Studio")
        proc = subprocess.Popen([str(install.exe), str(project)])
        try:
            main = _open_project(proc, project, on_status, load_timeout)
            _export(proc.pid, main, out_dir, stem, on_status)
            on_status("Rendering in FL Studio")
            _wait_for_render(out_dir, stem, lambda: proc.poll() is None, render_timeout)
        finally:
            # End FL without its save prompt, so the project file is never written.
            proc.kill()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                log.warning("FL Studio didn't exit after kill")
    return stem


def render_open_project(
    out_dir: Path,
    fallback_name: str,
    on_status: StatusCallback = lambda _: None,
    *,
    render_timeout: float = 1800,
    on_driven: Callable[[], None] = lambda: None,
) -> str:
    """Render the project open in FL Studio, as it is now (unsaved changes
    included), into the empty ``out_dir``. FL stays open and its export
    settings are the producer's own; only WAV, MP3 and Split mixer tracks are
    ticked. Returns the file stem: the project's name, or ``fallback_name``
    for a project that was never saved.

    ``on_driven`` runs once FL's windows have been driven and FL renders on
    its own: from then on, other windows may cover FL again."""
    if sys.platform != "win32":
        raise FlRenderError("Rendering from FL Studio works on Windows only.")
    open_project = find_open_project()
    if open_project is None:
        raise FlRenderError("FL Studio isn't open anymore.")
    _dpi_aware()
    stem = open_project.name or fallback_name
    pid = open_project.pid
    _export(pid, open_project.window, out_dir, stem, on_status)
    on_driven()
    on_status("Rendering in FL Studio")
    _wait_for_render(out_dir, stem, lambda: pid in _fl_pids(), render_timeout)
    # Leave the producer's FL as it was: close the render window if it lingers.
    for hwnd, title, _cls in _windows(pid):
        if title.startswith("Rendering to"):
            _user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    return stem


def _wait_idle(pid: int, timeout: float) -> None:
    """Until FL's UI is waiting for input (WaitForInputIdle), at most
    ``timeout``. Best-effort: a handle Windows won't give just doesn't wait."""
    handle = _kernel32.OpenProcess(0x0400 | 0x00100000, False, pid)  # QUERY_INFORMATION | SYNCHRONIZE
    if not handle:
        return
    try:
        _user32.WaitForInputIdle(handle, int(timeout * 1000))
    finally:
        _kernel32.CloseHandle(handle)


def _open_project(
    proc: subprocess.Popen,
    project: Path,
    on_status: StatusCallback,
    load_timeout: float,
) -> int:
    """Wait for FL (started by us) to load ``project``; return its main window."""
    pid = proc.pid
    loaded_title = f"{project.name} - "
    deadline = time.monotonic() + load_timeout
    main = None
    # The main window's title gains the project name once it has loaded. A
    # "Problems loading the project" box (missing plugins or samples) holds
    # that up; it's informational, so dismiss it the way a producer would.
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise FlRenderError("FL Studio closed while opening the project.")
        for hwnd, title, _cls in _windows(pid):
            if title.startswith("Problems loading"):
                on_status("FL Studio reported missing plugins or samples; continuing")
                _focus(hwnd)
                _press(_VK_RETURN)
            elif title.startswith(loaded_title):
                main = hwnd
        if main:
            break
        time.sleep(1)
    if not main:
        raise FlRenderError("FL Studio didn't finish opening the project. Check its window.")
    # Plugin windows open after the title changes; wait until FL is idle
    # before taking keyboard focus (a heavy project takes longer).
    _wait_idle(pid, timeout=30)
    return main


def _export(pid: int, main: int, out_dir: Path, stem: str, on_status: StatusCallback) -> None:
    """From FL's main window: Ctrl+R, name the file, tick the options, Start."""
    on_status("Starting the export")
    _focus(main)
    _press(ord("R"), ctrl=True)
    # Windows' own Save As (class #32770), whose title depends on the language.
    save_as = _wait_window(pid, lambda _t, cls: cls == "#32770", 20)
    if not save_as:
        raise FlRenderError("FL Studio's export window didn't open. Check its window.")
    _focus(save_as)
    _fill_focused_field(save_as, str(out_dir / f"{stem}.wav"))
    _press(_VK_RETURN)

    dialog = _wait_window(pid, lambda t, _cls: t.startswith("Rendering to"), 20)
    if not dialog:
        raise FlRenderError("FL Studio's render window didn't open. Check its window.")
    layout = _check_layout(dialog)
    # The dialog paints its options after it appears: read them once settled.
    frame = _frame(dialog)
    for point in (_WAV_LED, _MP3_LED, _SPLIT_LED):
        _settled_patch(*_at(frame, point))
    _ensure_on(dialog, _WAV_LED, "WAV")
    _ensure_on(dialog, _MP3_LED, "MP3")
    _ensure_on(dialog, _SPLIT_LED, "Split mixer tracks")
    if layout.include_master:
        # Greyed out while Split is off, so only after Split is on.
        _ensure_on(dialog, layout.include_master, "Include: Master")
    _focus(dialog)
    start = _at(_frame(dialog), layout.start)
    _check_uncovered(dialog, *start)
    _click(*start)


# ---------------------------------------------------------- file picker

def pick_project() -> Path | None:
    """Show Windows' Open dialog for an .flp; None if cancelled."""
    if sys.platform != "win32":
        return None

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", ctypes.c_void_p),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    buf = ctypes.create_unicode_buffer(1024)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    # Own it by whatever is in front (the app window the producer just clicked
    # in) so the dialog opens on top of it instead of behind.
    ofn.hwndOwner = _user32.GetForegroundWindow()
    ofn.lpstrFilter = "FL Studio projects (*.flp)\0*.flp\0"
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = len(buf)
    ofn.lpstrTitle = "Choose the beat to render"
    # OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_EXPLORER
    ofn.Flags = 0x1000 | 0x0800 | 0x0008 | 0x00080000
    if not ctypes.WinDLL("comdlg32").GetOpenFileNameW(ctypes.byref(ofn)):
        return None
    return Path(buf.value)
