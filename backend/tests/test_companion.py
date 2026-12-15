"""The FL companion: its saved form and cover, the shell's window long-poll,
and a run (render the open project, then an upload job from the files).

FL is never driven and nothing is uploaded: the render is a fake that writes
files, and start_job is stubbed."""

import asyncio
import time
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import companion
from app.api import fl_studio as fl_studio_api
from app.config import get_settings
from app.db import get_db
from app.deps import get_local_user
from app.models.upload import UploadJob
from app.services import companion_window, fl_render

STEM = "night ride"


@pytest_asyncio.fixture
async def local(tmp_path, monkeypatch, db_engine):
    # Mounted only in local mode, so give it its own app here.
    settings = get_settings()
    monkeypatch.setattr(settings, "local_mode", True)
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path / "storage"))
    sessions = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(companion, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(companion_window, "window", companion_window.Window())
    companion._runs.clear()
    fl_studio_api._renders.clear()
    # Each test has its own event loop; a lock that made someone wait under
    # an earlier one can't be used again.
    monkeypatch.setattr(fl_studio_api, "_start_lock", asyncio.Lock())

    async def override_get_db():
        async with sessions() as s:
            yield s

    app = FastAPI()
    app.include_router(companion.router, prefix="/api")
    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac, sessions


# ---------------------------------------------------------------- form

async def test_form_round_trips_as_typed(local):
    client, _ = local
    form = {
        "project": STEM, "title": "Night Ride", "bpm": "14", "music_key": "A min",
        "tags": "dark, trap", "targets": ["beatstars", "youtube"], "genre": "Trap",
        "description": "",
    }
    assert (await client.put("/api/companion/form", json=form)).status_code == 204

    got = (await client.get("/api/companion/form")).json()

    assert got["form"] == form
    assert got["artwork"] is None


async def test_an_empty_form_has_defaults(local):
    client, _ = local
    got = (await client.get("/api/companion/form")).json()
    assert got["form"]["title"] == "" and got["form"]["description"] is None


async def test_artwork_is_kept_replaced_and_removed(local):
    client, _ = local
    await client.put("/api/companion/artwork", files={"file": ("old.png", b"old")})
    res = await client.put("/api/companion/artwork", files={"file": ("cover.jpg", b"cover")})
    assert res.json() == {"name": "cover.jpg", "size_bytes": 5}
    assert (await client.get("/api/companion/form")).json()["artwork"]["name"] == "cover.jpg"
    assert (await client.get("/api/companion/artwork")).content == b"cover"

    assert (await client.delete("/api/companion/artwork")).status_code == 204
    assert (await client.get("/api/companion/artwork")).status_code == 404


async def test_artwork_must_be_an_image(local):
    client, _ = local
    res = await client.put("/api/companion/artwork", files={"file": ("cover.exe", b"x")})
    assert res.status_code == 422


# -------------------------------------------------------------- window

async def test_window_long_poll_answers_when_the_mode_changes(local):
    client, _ = local
    first = (await client.get("/api/companion/window")).json()
    assert first["mode"] == "collapsed" and first["driving"] is False

    poll = asyncio.create_task(
        client.get("/api/companion/window", params={"since": first["version"], "wait": 5})
    )
    await asyncio.sleep(0.05)
    assert not poll.done()
    await client.put("/api/companion/window", json={"mode": "expanded"})

    changed = (await asyncio.wait_for(poll, 2)).json()
    assert changed["mode"] == "expanded"
    assert changed["version"] > first["version"]


async def test_window_long_poll_times_out_unchanged(local):
    client, _ = local
    v = (await client.get("/api/companion/window")).json()["version"]
    res = await client.get("/api/companion/window", params={"since": v, "wait": 0.1})
    assert res.json()["version"] == v


async def test_setting_the_same_mode_is_not_a_change(local):
    client, _ = local
    v = (await client.get("/api/companion/window")).json()["version"]
    res = await client.put("/api/companion/window", json={"mode": "collapsed"})
    assert res.json()["version"] == v


# ---------------------------------------------------------------- runs

RUN = {
    "title": "Night Ride", "bpm": 140, "music_key": "A min", "tags": ["dark"],
    "targets": ["youtube"], "genre": "Trap", "description": "",
}


def _fake_fl(
    monkeypatch,
    *,
    fail: bool = False,
    seen: list | None = None,
    banner: list | None = None,
    open_name: str | None = STEM,
):
    """FL installed and open on ``open_name`` (None: never saved); the
    'render' writes FL's files and reports what the window state said."""
    monkeypatch.setattr(fl_render, "find_install", lambda: fl_render.FlInstall(
        exe=None, name="FL Studio 2025", registry_key="x"))  # type: ignore[arg-type]
    monkeypatch.setattr(fl_render, "is_fl_running", lambda: True)
    monkeypatch.setattr(
        fl_render, "find_open_project",
        lambda: fl_render.OpenProject(pid=1, window=1, name=open_name),
    )

    def render(out_dir, fallback_name, on_status, *, on_driven=lambda: None, **_):
        if seen is not None:
            seen.append(companion_window.window.driving)
        if banner is not None:
            banner.append(_export())
        if fail:
            raise fl_render.FlRenderError("FL Studio's render window didn't open.")
        (out_dir / f"{STEM}.mp3").write_bytes(b"mp3")
        (out_dir / f"{STEM}_Master.wav").write_bytes(b"master")
        (out_dir / f"{STEM}_Drums.wav").write_bytes(b"drums")
        on_driven()
        return STEM

    monkeypatch.setattr(fl_render, "render_open_project", render)


def _stub_jobs(monkeypatch) -> list:
    started: list = []
    monkeypatch.setattr(companion, "start_job", lambda *a: started.append(a))
    return started


async def _wait_for_run(client, run_id: str) -> dict:
    for _ in range(200):
        run = (await client.get(f"/api/companion/runs/{run_id}")).json()
        if run["phase"] != "rendering":
            return run
        await asyncio.sleep(0.02)
    raise AssertionError("run never finished")


async def test_a_run_renders_then_starts_an_upload_with_the_files(local, monkeypatch, tmp_path):
    client, sessions = local
    seen: list = []
    _fake_fl(monkeypatch, seen=seen)
    started = _stub_jobs(monkeypatch)
    await client.put("/api/companion/artwork", files={"file": ("cover.png", b"png")})

    res = await client.post("/api/companion/runs", json=RUN)
    assert res.status_code == 202
    run = await _wait_for_run(client, res.json()["id"])

    assert run["phase"] == "uploading"
    assert seen == [True]  # the bubble was out of the way while FL was driven
    assert (await client.get("/api/companion/window")).json()["driving"] is False
    async with sessions() as db:
        job = (await db.scalars(select(UploadJob))).one()
    assert run["upload_id"] == job.id
    assert job.filename == "Night Ride [140bpm, A min].mp3"
    assert job.genre == "Trap" and job.description == ""
    assert job.payload_json["title"] == "Night Ride" and job.payload_json["tags"] == ["dark"]
    assert job.targets == {"youtube": {"status": "queued", "progress": 0}}
    stored = {Path(p).name for p in job.stored_paths() if p}
    assert stored == {
        "Night Ride [140bpm, A min].mp3",
        "Night Ride [140bpm, A min].wav",
        "Night Ride [stems].zip",
        "cover.png",
    }
    assert job.size_bytes > 0
    assert len(started) == 1 and started[0][0] == job.id
    # The cover is copied, not moved: it's kept for the next beat.
    assert (await client.get("/api/companion/artwork")).content == b"png"


async def test_a_failed_render_fails_the_run_without_a_job(local, monkeypatch):
    client, sessions = local
    _fake_fl(monkeypatch, fail=True)
    started = _stub_jobs(monkeypatch)

    res = await client.post("/api/companion/runs", json=RUN)
    run = await _wait_for_run(client, res.json()["id"])

    assert run["phase"] == "failed"
    assert "render window" in run["message"]
    assert (await client.get("/api/companion/window")).json()["driving"] is False
    async with sessions() as db:
        assert (await db.scalars(select(UploadJob))).all() == []
    assert started == []


async def test_a_run_needs_fl_open(local, monkeypatch):
    client, _ = local
    _fake_fl(monkeypatch)
    monkeypatch.setattr(fl_render, "is_fl_running", lambda: False)

    res = await client.post("/api/companion/runs", json=RUN)

    assert res.status_code == 409
    assert (await client.get("/api/companion/window")).json()["driving"] is False


async def test_the_upload_pages_render_also_moves_the_bubble_aside(local, monkeypatch):
    # "Render from FL Studio" on the Upload page drives FL's windows the same
    # way, so the bubble must be out of the way for it too.
    client, _ = local
    seen: list = []
    _fake_fl(monkeypatch, seen=seen)
    app = FastAPI()
    app.include_router(fl_studio_api.router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as fl:
        res = await fl.post(
            "/api/fl-studio/renders", json={"title": "Night Ride", "bpm": 140, "music_key": "A min"}
        )
        assert res.status_code == 202
        render = fl_studio_api._renders[res.json()["id"]]
        await render.task

    assert seen == [True]
    assert (await client.get("/api/companion/window")).json()["driving"] is False


async def test_opening_a_project_keeps_the_bubble_aside_until_done(local, monkeypatch, tmp_path):
    # FL closed: Beatuploader opens the project and drives FL from launch to
    # the end, with no "driven" moment, so the bubble stays aside throughout.
    client, _ = local
    _fake_fl(monkeypatch)
    seen: list = []

    def render_project(install, project, out_dir, on_status, **_):
        seen.append(companion_window.window.driving)
        (out_dir / f"{STEM}.mp3").write_bytes(b"mp3")
        (out_dir / f"{STEM}_Master.wav").write_bytes(b"master")
        (out_dir / f"{STEM}_Drums.wav").write_bytes(b"drums")
        return STEM

    monkeypatch.setattr(fl_render, "render_project", render_project)
    flp = tmp_path / f"{STEM}.flp"
    flp.write_bytes(b"flp")
    app = FastAPI()
    app.include_router(fl_studio_api.router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as fl:
        res = await fl.post("/api/fl-studio/renders", json={
            "project_path": str(flp), "title": "Night Ride", "bpm": 140, "music_key": "A min",
        })
        await fl_studio_api._renders[res.json()["id"]].task

    assert seen == [True]
    assert (await client.get("/api/companion/window")).json()["driving"] is False


def _export() -> dict | None:
    export = companion_window.window.out().export
    return export.model_dump() if export else None


@pytest.mark.parametrize(("open_name", "shown"), [(STEM, STEM), (None, "Night Ride")])
async def test_the_export_banner_names_the_project_being_driven(local, monkeypatch, open_name, shown):
    # The shell shows "Exporting <project>…" while a render runs, so a
    # producer whose cursor is taken over knows why. A never-saved project
    # goes by the title typed for it.
    client, _ = local
    banner: list = []
    _fake_fl(monkeypatch, banner=banner, open_name=open_name)
    _stub_jobs(monkeypatch)

    res = await client.post("/api/companion/runs", json=RUN)
    await _wait_for_run(client, res.json()["id"])

    assert banner == [{"project": shown, "phase": "driving"}]
    after = (await client.get("/api/companion/window")).json()
    assert after["driving"] is False
    # It stays up a moment to say it's done.
    assert after["export"] == {"project": shown, "phase": "done"}


async def test_a_failed_export_says_so(local, monkeypatch):
    client, _ = local
    _fake_fl(monkeypatch, fail=True)

    res = await client.post("/api/companion/runs", json=RUN)
    await _wait_for_run(client, res.json()["id"])

    assert (await client.get("/api/companion/window")).json()["export"] == {
        "project": STEM, "phase": "failed",
    }


async def test_the_banner_goes_once_it_has_said_done(local, monkeypatch):
    client, _ = local
    monkeypatch.setattr(companion_window, "EXPORT_LINGER", 0.05)
    _fake_fl(monkeypatch)
    _stub_jobs(monkeypatch)
    res = await client.post("/api/companion/runs", json=RUN)
    await _wait_for_run(client, res.json()["id"])
    v = (await client.get("/api/companion/window")).json()["version"]

    # The long-poll wakes when it goes, so the shell hides it.
    gone = (await client.get("/api/companion/window", params={"since": v, "wait": 2})).json()

    assert gone["export"] is None


async def test_export_phases_through_a_render():
    window = companion_window.Window()

    window.start_export("night ride")
    assert window.driving and window.out().export.phase == "driving"
    window.driven()
    assert not window.driving and window.out().export.phase == "rendering"
    window.finish_export(ok=True)
    assert window.out().export.phase == "done"


async def test_a_new_export_isnt_cleared_by_the_last_ones_timer(monkeypatch):
    monkeypatch.setattr(companion_window, "EXPORT_LINGER", 0.05)
    window = companion_window.Window()
    window.start_export("first")
    window.finish_export(ok=True)

    window.start_export("second")
    await asyncio.sleep(0.15)

    assert window.out().export.project == "second"
    assert window.out().export.phase == "driving"


async def test_the_export_banner_names_a_project_being_opened(local, monkeypatch, tmp_path):
    client, _ = local
    _fake_fl(monkeypatch)
    banner: list = []

    def render_project(install, project, out_dir, on_status, **_):
        banner.append(_export())
        (out_dir / f"{STEM}.mp3").write_bytes(b"mp3")
        (out_dir / f"{STEM}_Master.wav").write_bytes(b"master")
        (out_dir / f"{STEM}_Drums.wav").write_bytes(b"drums")
        return STEM

    monkeypatch.setattr(fl_render, "render_project", render_project)
    flp = tmp_path / "tape hiss.flp"
    flp.write_bytes(b"flp")
    app = FastAPI()
    app.include_router(fl_studio_api.router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as fl:
        res = await fl.post("/api/fl-studio/renders", json={
            "project_path": str(flp), "title": "Night Ride", "bpm": 140, "music_key": "A min",
        })
        await fl_studio_api._renders[res.json()["id"]].task

    assert banner == [{"project": "tape hiss", "phase": "driving"}]



async def test_only_one_render_at_a_time(local, monkeypatch):
    client, _ = local
    _fake_fl(monkeypatch)
    fl_studio_api._renders["busy"] = fl_studio_api._Render(id="busy", dir=None)  # type: ignore[arg-type]

    res = await client.post("/api/companion/runs", json=RUN)

    assert res.status_code == 409
    assert (await client.get("/api/companion/window")).json()["driving"] is False


async def test_the_open_project_renders_without_finding_the_install(local, monkeypatch):
    # FL in a folder find_install doesn't know: rendering what's open never
    # uses the install, so it mustn't need it.
    client, _ = local
    _fake_fl(monkeypatch)
    monkeypatch.setattr(fl_render, "find_install", lambda: None)
    _stub_jobs(monkeypatch)

    res = await client.post("/api/companion/runs", json=RUN)
    assert res.status_code == 202
    assert (await _wait_for_run(client, res.json()["id"]))["phase"] == "uploading"


async def test_two_renders_started_together_dont_both_drive_fl(local, monkeypatch):
    # The bubble and the Upload page can both start a render. Checking that
    # FL is running takes a moment (it asks Windows); two clicks in that moment
    # must not both get through, or two renders would drive FL at once.
    client, sessions = local
    _fake_fl(monkeypatch)
    _stub_jobs(monkeypatch)
    async with sessions() as db:
        await get_local_user(db)  # as on any install past its first request

    def slow_check() -> bool:
        time.sleep(0.2)
        return True

    monkeypatch.setattr(fl_render, "is_fl_running", slow_check)
    first, second = await asyncio.gather(
        client.post("/api/companion/runs", json=RUN),
        client.post("/api/companion/runs", json=RUN),
    )

    assert sorted([first.status_code, second.status_code]) == [202, 409]


@pytest.mark.parametrize(
    "bad",
    [
        {"targets": []}, {"bpm": 5}, {"title": ""}, {"music_key": ""},
        # What a platform won't take fails before FL renders, not after.
        {"title": "x" * 61}, {"tags": ["x" * 300, "y" * 300]},
    ],
)
async def test_a_run_rejects_an_incomplete_form(local, monkeypatch, bad):
    client, _ = local
    _fake_fl(monkeypatch)
    res = await client.post("/api/companion/runs", json={**RUN, **bad})
    assert res.status_code == 422
    assert (await client.get("/api/companion/window")).json()["driving"] is False


# ---------------------------------------------------------------- prefs

@pytest_asyncio.fixture
async def with_prefs(local):
    """The companion and prefs routers together, as the app mounts them."""
    from app.api import local_state as local_state_api

    app = FastAPI()
    app.include_router(companion.router, prefix="/api")
    app.include_router(local_state_api.router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


async def test_the_bubble_is_on_by_default(with_prefs):
    assert (await with_prefs.get("/api/companion/window")).json()["enabled"] is True


async def test_turning_the_bubble_off_wakes_the_shell(with_prefs):
    client = with_prefs
    v = (await client.get("/api/companion/window")).json()["version"]
    poll = asyncio.create_task(
        client.get("/api/companion/window", params={"since": v, "wait": 5})
    )
    await asyncio.sleep(0.05)

    res = await client.patch("/api/prefs", json={"companion_enabled": False})

    assert res.json()["companion_enabled"] is False
    woke = (await asyncio.wait_for(poll, 2)).json()
    assert woke["enabled"] is False and woke["version"] > v


async def test_saving_other_prefs_doesnt_wake_the_shell(with_prefs):
    client = with_prefs
    v = (await client.get("/api/companion/window")).json()["version"]
    await client.patch("/api/prefs", json={"welcome_seen": True})
    assert (await client.get("/api/companion/window")).json()["version"] == v


async def test_switching_the_theme_reaches_the_companion(with_prefs):
    # The bubble and banner are separate windows; they follow the theme the
    # main window saves through the long-poll they already make.
    client = with_prefs
    v = (await client.get("/api/companion/window")).json()["version"]
    poll = asyncio.create_task(
        client.get("/api/companion/window", params={"since": v, "wait": 5})
    )
    await asyncio.sleep(0.05)

    await client.patch("/api/prefs", json={"theme": "light"})

    woke = (await asyncio.wait_for(poll, 2)).json()
    assert woke["theme"] == "light" and woke["version"] > v


async def test_a_null_switch_is_rejected(with_prefs):
    res = await with_prefs.patch("/api/prefs", json={"companion_enabled": None})
    assert res.status_code == 422
    assert (await with_prefs.get("/api/prefs")).json()["companion_enabled"] is True


async def test_start_with_windows_needs_the_installed_app(with_prefs, monkeypatch):
    monkeypatch.delenv("BEATUPLOADER_SHELL_EXE", raising=False)
    res = await with_prefs.patch("/api/prefs", json={"start_with_windows": True})
    assert res.status_code == 409
    assert (await with_prefs.get("/api/prefs")).json()["start_with_windows"] is False


async def test_start_with_windows_sets_the_startup_entry(with_prefs, monkeypatch):
    from app.services import autostart

    calls: list = []
    monkeypatch.setattr(autostart, "set_enabled", calls.append)

    on = await with_prefs.patch("/api/prefs", json={"start_with_windows": True})
    off = await with_prefs.patch("/api/prefs", json={"start_with_windows": False})

    assert on.json()["start_with_windows"] is True
    assert off.json()["start_with_windows"] is False
    assert calls == [True, False]


def test_the_startup_entry_starts_hidden_in_the_tray():
    from app.services import autostart

    exe = r"C:\Users\me\AppData\Local\Beatuploader\beatuploader.exe"
    assert autostart.command(exe) == f'"{exe}" --hidden'
