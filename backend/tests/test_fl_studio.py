"""FL Studio render packaging, install detection and saved-settings restore.

The window automation itself needs a real FL Studio, so it isn't covered here.
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

from app.services import fl_render
from app.services.fl_package import (
    PackageError,
    beat_file_stem,
    find_render_outputs,
    package_render,
    safe_name,
)

STEM = "where the wind blows"


def _fake_render(d: Path, stems: dict[str, bytes] | None = None) -> None:
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{STEM}.mp3").write_bytes(b"mp3")
    (d / f"{STEM}_Master.wav").write_bytes(b"master")
    if stems is None:
        stems = {"BASS": b"bass", "edge (kick)": b"kick"}
    for name, data in stems.items():
        (d / f"{STEM}_{name}.wav").write_bytes(data)


def test_beat_file_stem_uses_name_bpm_and_key():
    assert beat_file_stem("Dark Skies", 140, "C# min") == "Dark Skies [140bpm, C# min]"


def test_safe_name_drops_characters_windows_refuses():
    assert safe_name('a/b\\c:d*e?f"g<h>i|j. ') == "abcdefghij"


def test_safe_name_rejects_an_empty_result():
    with pytest.raises(PackageError):
        safe_name(" ?? ")


def test_package_renames_mp3_and_wav_and_zips_stems_with_the_wav(tmp_path):
    raw, out = tmp_path / "fl", tmp_path / "out"
    _fake_render(raw)

    pkg = package_render(raw, STEM, out, name="Dark Skies", bpm=140, key="C# min")

    assert pkg.mp3.name == "Dark Skies [140bpm, C# min].mp3"
    assert pkg.wav.name == "Dark Skies [140bpm, C# min].wav"
    assert pkg.mp3.read_bytes() == b"mp3"
    assert pkg.wav.read_bytes() == b"master"
    assert pkg.stems_zip.name == "Dark Skies [stems].zip"
    with zipfile.ZipFile(pkg.stems_zip) as zf:
        assert sorted(zf.namelist()) == [
            "Dark Skies [stems]/Dark Skies [140bpm, C# min].wav",
            f"Dark Skies [stems]/{STEM}_BASS.wav",
            f"Dark Skies [stems]/{STEM}_edge (kick).wav",
        ]
        assert zf.read(f"Dark Skies [stems]/{STEM}_BASS.wav") == b"bass"
    # Only the three upload files are left; the stems folder was zipped and removed.
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [pkg.mp3.name, pkg.wav.name, pkg.stems_zip.name]
    )


def test_outputs_skip_empty_placeholders_and_other_projects(tmp_path):
    _fake_render(tmp_path, {"BASS": b"bass", "Insert 12": b""})
    (tmp_path / "other project_BASS.wav").write_bytes(b"x")

    _, _, stems = find_render_outputs(tmp_path, STEM)

    assert [p.name for p in stems] == [f"{STEM}_BASS.wav"]


@pytest.mark.parametrize("missing", [f"{STEM}.mp3", f"{STEM}_Master.wav"])
def test_outputs_require_mp3_and_master(tmp_path, missing):
    _fake_render(tmp_path)
    (tmp_path / missing).unlink()
    with pytest.raises(PackageError):
        find_render_outputs(tmp_path, STEM)


def test_outputs_require_stems(tmp_path):
    _fake_render(tmp_path, {})
    with pytest.raises(PackageError, match="stems"):
        find_render_outputs(tmp_path, STEM)


@pytest.mark.parametrize(
    ("folder", "expected"),
    [
        ("FL Studio 2025", "FL Studio 25"),
        ("FL Studio 2024", "FL Studio 24"),
        ("FL Studio 21", "FL Studio 21"),
        ("FL Studio BETA", None),
        ("FL Studio ASIO", None),
    ],
)
def test_registry_name(folder, expected):
    assert fl_render._registry_name(folder) == expected


def test_find_install_picks_the_newest_version(tmp_path, monkeypatch):
    monkeypatch.setattr(fl_render, "_uninstall_entries", lambda: [])
    for folder in ("FL Studio 21", "FL Studio 2025", "FL Studio 2024", "FL Studio BETA"):
        (tmp_path / "Image-Line" / folder).mkdir(parents=True)
        (tmp_path / "Image-Line" / folder / "FL64.exe").write_bytes(b"")

    install = fl_render.find_install(tmp_path)

    assert install is not None
    assert install.name == "FL Studio 2025"
    assert install.registry_key == r"Software\Image-Line\FL Studio 25"


def test_find_install_without_fl_studio(tmp_path, monkeypatch):
    monkeypatch.setattr(fl_render, "_uninstall_entries", lambda: [])
    assert fl_render.find_install(tmp_path) is None


def test_find_install_finds_a_custom_folder_through_the_uninstall_list(tmp_path, monkeypatch):
    custom = tmp_path / "D" / "Music apps" / "FL"
    custom.mkdir(parents=True)
    (custom / "FL64.exe").write_bytes(b"")
    (tmp_path / "Image-Line" / "FL Studio 21").mkdir(parents=True)
    (tmp_path / "Image-Line" / "FL Studio 21" / "FL64.exe").write_bytes(b"")
    monkeypatch.setattr(fl_render, "_uninstall_entries", lambda: [
        ("Some other app", str(tmp_path / "other" / "uninstall.exe")),
        ("FL Studio 2025", f'"{custom / "uninstall.exe"}"'),
        ("FL Studio 2026", str(tmp_path / "gone" / "uninstall.exe")),  # folder deleted since
    ])

    install = fl_render.find_install(tmp_path)

    assert install is not None
    assert install.exe == custom / "FL64.exe"
    assert install.name == "FL Studio 2025"
    assert install.registry_key == r"Software\Image-Line\FL Studio 25"


@pytest.mark.parametrize(
    ("command", "folder"),
    [
        (r'"C:\FL Studio 2025\uninstall.exe"', r"C:\FL Studio 2025"),
        (r'"C:\FL Studio 2025\uninstall.exe" /S', r"C:\FL Studio 2025"),
        (r"C:\Program Files\Image-Line\FL Studio 2025\uninstall.exe", r"C:\Program Files\Image-Line\FL Studio 2025"),
        (r"C:\Apps\FL\uninstall.exe /quiet", r"C:\Apps\FL"),
    ],
)
def test_uninstaller_folder(command, folder):
    assert fl_render._uninstaller_folder(command) == Path(folder)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_saved_settings_are_restored_exactly(monkeypatch):
    import winreg

    key = r"Software\Beatuploader-test-fl-settings"
    form = rf"{key}\General\WAVRenderForm"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, form) as k:
        winreg.SetValueEx(k, "WFBox", 0, winreg.REG_SZ, "0")  # 16-bit, the producer's own
    try:
        with fl_render.SavedSettings(key):
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, form) as k:
                assert winreg.QueryValueEx(k, "WFBox")[0] == "2"
                assert winreg.QueryValueEx(k, "IPBox")[0] == "5"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, form) as k:
            assert winreg.QueryValueEx(k, "WFBox")[0] == "0"
            with pytest.raises(FileNotFoundError):  # didn't exist before, so removed
                winreg.QueryValueEx(k, "IPBox")
    finally:
        for sub in (form, rf"{key}\General\Render (master)", rf"{key}\General", key):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("where the wind blows.flp - FL Studio 2025", "where the wind blows"),
        ("my.beat v2.flp - FL Studio 2024", "my.beat v2"),
        ("FL Studio 2025", None),  # never saved
    ],
)
def test_project_name_from_title(title, expected):
    assert fl_render.project_name_from_title(title) == expected


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process list")
def test_pids_finds_running_processes_by_image_name():
    import ctypes
    import os
    from ctypes import wintypes

    # This process's real image, asked from Windows: sys.executable can be a
    # launcher (a venv's python.exe runs a Store Python's python3.11.exe).
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    buf = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(len(buf))
    assert kernel32.QueryFullProcessImageNameW(
        kernel32.GetCurrentProcess(), 0, buf, ctypes.byref(size)
    )
    image = Path(buf.value).name
    assert os.getpid() in fl_render._pids(image)
    assert os.getpid() in fl_render._pids(image.upper())  # Windows names ignore case
    assert fl_render._pids("no-such-program-here.exe") == []


def _solid(rgb: tuple[int, int, int]) -> fl_render.Patch:
    return (rgb,) * 25


OFF_GREY = _solid((70, 74, 78))
LIT = {
    "pink": _solid((235, 90, 160)),
    "green (FL default)": _solid((120, 220, 60)),
    "white": _solid((235, 235, 235)),
    "dim orange": _solid((170, 110, 40)),
}


@pytest.mark.parametrize("lit", LIT.values(), ids=LIT.keys())
def test_a_lit_led_is_a_change_and_more_vivid_in_any_theme(lit):
    assert fl_render._changed(OFF_GREY, lit)
    assert fl_render._vividness(lit) > fl_render._vividness(OFF_GREY)


def test_a_few_noisy_pixels_are_not_a_change():
    noisy = ((80, 80, 80),) * 3 + OFF_GREY[3:]
    assert not fl_render._changed(OFF_GREY, noisy)


class _FakeLed:
    """An LED in FL's render window: a click flips it unless it misses."""

    def __init__(self, on: bool, misses: bool = False) -> None:
        self.on, self.misses, self.clicks = on, misses, 0

    def install(self, monkeypatch) -> None:
        from types import SimpleNamespace

        def click(_x, _y):
            self.clicks += 1
            if not self.misses:
                self.on = not self.on

        monkeypatch.setattr(fl_render, "_frame", lambda _h: (0, 0, 433, 600))
        monkeypatch.setattr(fl_render, "_focus", lambda _h: None)
        monkeypatch.setattr(fl_render, "_click", click)
        monkeypatch.setattr(fl_render, "_patch", lambda _x, _y: LIT["green (FL default)"] if self.on else OFF_GREY)
        monkeypatch.setattr(fl_render, "_user32", SimpleNamespace(SetCursorPos=lambda _x, _y: None), raising=False)
        monkeypatch.setattr(fl_render.time, "sleep", lambda _s: None)


def test_ensure_on_turns_an_off_led_on(monkeypatch):
    led = _FakeLed(on=False)
    led.install(monkeypatch)
    fl_render._ensure_on(1, fl_render._MP3_LED, "MP3")
    assert led.on and led.clicks == 1


def test_ensure_on_leaves_an_on_led_on(monkeypatch):
    led = _FakeLed(on=True)
    led.install(monkeypatch)
    fl_render._ensure_on(1, fl_render._MP3_LED, "MP3")
    assert led.on and led.clicks == 2


def test_ensure_on_fails_when_the_click_misses(monkeypatch):
    led = _FakeLed(on=False, misses=True)
    led.install(monkeypatch)
    with pytest.raises(fl_render.FlRenderError, match="MP3"):
        fl_render._ensure_on(1, fl_render._MP3_LED, "MP3")
