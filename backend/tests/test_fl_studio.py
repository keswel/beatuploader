"""FL Studio render packaging, install detection and saved-settings restore.

The window automation itself needs a real FL Studio, so it isn't covered here.
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path, PureWindowsPath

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
    # What to do about it, not only what happened: FL leaves out sounds that
    # aren't on a mixer track (#174).
    with pytest.raises(PackageError, match="didn't make any stems.*mixer track.*render again"):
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
    assert PureWindowsPath(fl_render._uninstaller_folder(command)) == PureWindowsPath(folder)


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


@pytest.fixture(autouse=True)
def _no_led_memory_on_disk(monkeypatch):
    """The learned LED colours live in the data folder; tests keep them here."""
    store: list[dict] = []
    monkeypatch.setattr(fl_render, "_remembered", lambda: list(store))
    monkeypatch.setattr(fl_render, "_remember", lambda pairs: store.__init__(pairs))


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
        monkeypatch.setattr(fl_render, "_check_uncovered", lambda *_a: None)
        # The learned colours, kept here instead of in a data folder.
        self.memory: list[dict] = []
        monkeypatch.setattr(fl_render, "_remembered", lambda: list(self.memory))
        monkeypatch.setattr(fl_render, "_remember", lambda pairs: setattr(self, "memory", list(pairs)))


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


class _SlowLed(_FakeLed):
    """A busy machine: the LED repaints a few reads after the click, and the
    dialog shows a half-painted grey before its first real colour."""

    def __init__(self, on: bool, lag: int) -> None:
        super().__init__(on)
        self.lag, self.reads_since_click = lag, 0

    def install(self, monkeypatch) -> None:
        super().install(monkeypatch)
        shown = {"value": None}

        def patch(_x, _y):
            self.reads_since_click += 1
            if self.reads_since_click > self.lag:
                shown["value"] = LIT["green (FL default)"] if self.on else OFF_GREY
            return shown["value"] or _solid((20, 20, 20))  # still painting

        click = fl_render._click

        def slow_click(x, y):
            click(x, y)
            self.reads_since_click = 0

        monkeypatch.setattr(fl_render, "_patch", patch)
        monkeypatch.setattr(fl_render, "_click", slow_click)


def test_ensure_on_waits_for_a_slow_repaint_instead_of_calling_it_a_miss(monkeypatch):
    led = _SlowLed(on=False, lag=5)
    led.install(monkeypatch)
    fl_render._ensure_on(1, fl_render._MP3_LED, "MP3")
    assert led.on and led.clicks == 1


def test_ensure_on_reads_the_led_once_the_dialog_has_painted_it(monkeypatch):
    # Read too early, an on LED looks like the dark "still painting" grey; the
    # click then looks like it turned it on, and it's left off.
    led = _SlowLed(on=True, lag=5)
    led.install(monkeypatch)
    led.reads_since_click = 0
    fl_render._ensure_on(1, fl_render._MP3_LED, "MP3")
    assert led.on


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing")
def test_closed_is_false_while_a_file_is_open(tmp_path):
    f = tmp_path / "beat_Master.wav"
    f.write_bytes(b"RIFF")
    with open(f, "rb"):
        assert not fl_render._closed(f)
    assert fl_render._closed(f)


def test_the_render_is_done_once_fl_has_closed_its_files(tmp_path, monkeypatch):
    (tmp_path / "beat_Master.wav").write_bytes(b"RIFF")
    (tmp_path / "beat.mp3").write_bytes(b"ID3")
    held = {"open": 3}  # FL still writing for the first looks

    def closed(_path):
        held["open"] -= 1
        return held["open"] < 0

    sleeps: list[float] = []
    monkeypatch.setattr(fl_render, "_closed", closed)
    monkeypatch.setattr(fl_render.time, "sleep", sleeps.append)
    fl_render._wait_for_render(tmp_path, "beat", lambda: True, timeout=60)
    # Done right after FL let go of the files, not after six quiet seconds.
    assert len(sleeps) <= 4


class _Clock:
    """time.monotonic and time.sleep for _wait_for_render, without waiting."""

    def __init__(self, monkeypatch) -> None:
        self.now = 1000.0
        monkeypatch.setattr(fl_render.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(fl_render.time, "sleep", self.sleep)

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_a_render_that_never_starts_fails_in_seconds_not_half_an_hour(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    with pytest.raises(fl_render.FlRenderError, match="didn't start"):
        fl_render._wait_for_render(tmp_path, "beat", lambda: True, timeout=1800)
    assert clock.now - 1000 <= 32


def test_a_render_without_the_mp3_fails_as_soon_as_its_files_appear(tmp_path, monkeypatch):
    clock = _Clock(monkeypatch)
    (tmp_path / "beat_Master.wav").write_bytes(b"")
    (tmp_path / "beat_Insert 1.wav").write_bytes(b"")
    with pytest.raises(fl_render.FlRenderError, match="MP3"):
        fl_render._wait_for_render(tmp_path, "beat", lambda: True, timeout=1800)
    assert clock.now - 1000 <= 3


def test_a_jittering_screen_still_counts_as_settled_quickly(monkeypatch):
    # A real screen's pixels wobble by a few levels between reads; waiting for
    # them to be identical would sit out the whole timeout on every read.
    reads = iter(range(10_000))
    monkeypatch.setattr(fl_render, "_patch", lambda _x, _y: _solid((70 + next(reads) % 3, 74, 78)))
    clock = _Clock(monkeypatch)
    fl_render._settled_patch(0, 0)
    assert clock.now - 1000 < 0.5

def _screen(monkeypatch, frame, top_window_at):
    """A fake screen: the dialog's frame, and which root window is at a point."""
    from types import SimpleNamespace

    monkeypatch.setattr(fl_render, "_frame", lambda _h: frame)
    monkeypatch.setattr(fl_render, "wintypes", SimpleNamespace(POINT=lambda x, y: (x, y)), raising=False)
    monkeypatch.setattr(
        fl_render, "_user32",
        SimpleNamespace(WindowFromPoint=lambda pt: top_window_at(*pt), GetAncestor=lambda h, _f: h),
        raising=False,
    )


DIALOG = 7


def test_the_measured_dialog_passes_at_any_scale(monkeypatch):
    for w, h in ((433, 611), (650, 917)):  # 100% and 150%
        _screen(monkeypatch, (100, 50, 100 + w, 50 + h), lambda x, y: DIALOG)
        fl_render._check_layout(DIALOG)


def test_each_fl_versions_dialog_gets_its_own_layout(monkeypatch):
    # FL 2026's "Include: Master / Current" row makes its dialog 21 px taller,
    # and that Master LED must be on for a split render to have a master.
    for (w, h), start, include_master in (
        ((433, 611), (391, 587), None),  # FL 2025
        ((433, 632), (391, 608), (257, 442)),  # FL 2026
        ((650, 948), (391, 608), (257, 442)),  # FL 2026 at 150%
    ):
        _screen(monkeypatch, (100, 50, 100 + w, 50 + h), lambda x, y: DIALOG)
        layout = fl_render._check_layout(DIALOG)
        assert layout.start == start
        assert layout.include_master == include_master


def test_a_dialog_between_two_known_shapes_stops(monkeypatch):
    _screen(monkeypatch, (100, 50, 533, 671), lambda x, y: DIALOG)  # 433 x 621
    with pytest.raises(fl_render.FlRenderError, match="laid out"):
        fl_render._check_layout(DIALOG)


def test_a_differently_shaped_dialog_stops_instead_of_clicking_blind(monkeypatch):
    _screen(monkeypatch, (100, 50, 533, 561), lambda x, y: DIALOG)  # 433 x 511
    with pytest.raises(fl_render.FlRenderError, match="laid out"):
        fl_render._check_layout(DIALOG)


def test_a_point_another_window_covers_stops_the_render(monkeypatch):
    overlay = 99
    _screen(monkeypatch, (100, 50, 533, 661), lambda x, y: overlay if y < 300 else DIALOG)
    fl_render._check_uncovered(DIALOG, 150, 400)
    with pytest.raises(fl_render.FlRenderError, match="covering"):
        fl_render._check_uncovered(DIALOG, 150, 200)



def test_an_on_led_is_left_alone_once_its_theme_is_known(monkeypatch):
    led = _FakeLed(on=True)
    led.install(monkeypatch)
    fl_render._ensure_on(1, fl_render._WAV_LED, "WAV")  # first render: click, compare, learn
    assert led.on and led.clicks == 2
    fl_render._ensure_on(1, fl_render._WAV_LED, "WAV")  # next render: recognised, no flicker
    assert led.on and led.clicks == 2


def test_an_off_led_in_a_known_theme_is_clicked_once(monkeypatch):
    led = _FakeLed(on=True)
    led.install(monkeypatch)
    fl_render._ensure_on(1, fl_render._WAV_LED, "WAV")
    led.on, led.clicks = False, 0
    fl_render._ensure_on(1, fl_render._WAV_LED, "WAV")
    assert led.on and led.clicks == 1


@pytest.mark.parametrize("lit", ["white", "pink"])
def test_a_new_theme_falls_back_to_click_and_compare_then_is_learned(monkeypatch, lit):
    led = _FakeLed(on=True)
    led.install(monkeypatch)
    fl_render._ensure_on(1, fl_render._WAV_LED, "WAV")  # green theme learned
    monkeypatch.setattr(fl_render, "_patch", lambda _x, _y: LIT[lit] if led.on else OFF_GREY)
    led.clicks = 0
    fl_render._ensure_on(1, fl_render._WAV_LED, "WAV")  # the theme changed: unknown colour
    assert led.on and led.clicks == 2
    fl_render._ensure_on(1, fl_render._WAV_LED, "WAV")  # now known too
    assert led.on and led.clicks == 2
    assert len(led.memory) == 2


def test_a_colour_two_themes_disagree_on_is_not_trusted(monkeypatch):
    led = _FakeLed(on=True)
    led.install(monkeypatch)
    lit = fl_render._colour(LIT["green (FL default)"])
    # One theme's lit colour is another's unlit one: click and compare instead.
    led.memory = [{"off": [70, 74, 78], "on": list(lit)}, {"off": list(lit), "on": [235, 235, 235]}]
    fl_render._ensure_on(1, fl_render._WAV_LED, "WAV")
    assert led.on and led.clicks == 2


def test_a_missing_output_forgets_the_learned_colours(tmp_path, monkeypatch):
    forgot = []
    monkeypatch.setattr(fl_render, "forget_led_colours", lambda: forgot.append(True))
    _Clock(monkeypatch)
    (tmp_path / "beat_Master.wav").write_bytes(b"")
    with pytest.raises(fl_render.FlRenderError, match="MP3"):
        fl_render._wait_for_render(tmp_path, "beat", lambda: True, timeout=1800)
    assert forgot


@pytest.mark.parametrize(("swapped", "flags"), [(0, [0x0002, 0x0004]), (1, [0x0008, 0x0010])])
def test_a_click_is_a_left_click_for_left_handed_mice_too(monkeypatch, swapped, flags):
    from types import SimpleNamespace

    fakes = {
        "_send": lambda sent: clicks.append(sent),
        "_INPUT": lambda type, u: u,
        "_INPUTUNION": lambda mi: mi,
        "_MOUSEINPUT": lambda dwFlags: dwFlags,
        "_user32": SimpleNamespace(
            SetCursorPos=lambda _x, _y: None,
            GetSystemMetrics=lambda index: swapped if index == 23 else 0,
        ),
    }
    for name, fake in fakes.items():
        monkeypatch.setattr(fl_render, name, fake, raising=False)
    clicks: list[int] = []
    fl_render._click(1, 1)
    assert clicks == flags
