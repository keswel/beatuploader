"""/api/collab: what the Friends page and the FL companion see and do.

Two PCs over an in-process network (test_collab.py's), one of them behind the
API. FL is never driven: the render is a fake that hands back files."""

import asyncio
import sys
from pathlib import Path

import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.api import collab, fl_studio as fl_studio_api
from app.config import get_settings
from app.db import Base, get_db
from app.services.collab import instance
from app.services.collab.transport import LocalNetwork
from app.services.fl_package import Package
from tests.test_collab import Pc, befriend, pcs, until

__all__ = ["pcs"]


@pytest_asyncio.fixture
async def client(pcs, monkeypatch):
    ana = pcs[0]
    monkeypatch.setattr(collab, "get_collab", lambda: ana.node)
    collab._shares.clear()

    async def override_get_db():
        async with ana.sessions() as s:
            yield s

    app = FastAPI()
    app.include_router(collab.router, prefix="/api")
    app.dependency_overrides[get_db] = override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


def fake_render(monkeypatch, package: Package | None, message: str = "") -> list:
    """Every render asked for ends with ``package``, or fails with ``message``."""
    asked = []

    async def begin_render(body):
        asked.append(body)
        render = fl_studio_api._Render(id="r", dir=Path())
        render.status, render.message, render.package = (
            ("done", "", package) if package else ("failed", message, None)
        )
        render.task = asyncio.create_task(asyncio.sleep(0))
        return render

    monkeypatch.setattr(collab.fl_studio, "begin_render", begin_render)
    return asked


async def share(client, **body) -> dict:
    defaults = {"title": "Night", "bpm": 140, "music_key": "A min", "project": "night"}
    res = await client.post("/api/collab/shares", json={**defaults, **body})
    assert res.status_code == 202, res.text
    share_id = res.json()["id"]

    async def ended():
        run = (await client.get(f"/api/collab/shares/{share_id}")).json()
        return run["phase"] in ("done", "failed")

    await until(ended, "the share ends")
    return (await client.get(f"/api/collab/shares/{share_id}")).json()


async def test_share_with_a_friend_and_get_their_version_back(pcs, client, monkeypatch):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    fake_render(monkeypatch, ana.package())

    assert (await share(client, friends=[ben.node.me], note="drums?"))["phase"] == "done"

    async def arrived():
        return await ben.titles() == ["Night"]

    await until(arrived, "Ben sees the track")
    track = (await client.get("/api/collab")).json()["tracks"][0]
    assert track["yours"] and track["project"] == "night"
    assert track["versions"][0] | {"id": "", "created_at": "", "size_bytes": 0} == {
        "id": "", "number": 1, "author": "Ana", "yours": True, "created_at": "", "note": "drums?",
        "bpm": 140, "music_key": "A min", "size_bytes": 0, "stems": 2, "seen": True,
        "state": "ready", "done_bytes": 0, "waiting": None,
    }  # fmt: skip

    await ben.share(track_id=track["id"])

    async def back():
        return len((await client.get("/api/collab")).json()["tracks"][0]["versions"]) == 2

    await until(back, "Ben's version comes back")
    version = (await client.get("/api/collab")).json()["tracks"][0]["versions"][0]
    assert (version["author"], version["state"], version["seen"]) == ("Ben", "remote", False)

    await client.post("/api/collab/seen")
    await client.post(f"/api/collab/versions/{version['id']}/download")

    async def ready():
        v = (await client.get("/api/collab")).json()["tracks"][0]["versions"][0]
        return v["state"] == "ready" and v["seen"]

    await until(ready, "the files arrive")


async def test_open_shows_the_stems_folder(pcs, client, monkeypatch):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    fake_render(monkeypatch, ana.package())
    await share(client, friends=[ben.node.me])
    opened = []
    monkeypatch.setattr(collab.subprocess, "Popen", opened.append)
    version = (await client.get("/api/collab")).json()["tracks"][0]["versions"][0]

    assert (await client.post(f"/api/collab/versions/{version['id']}/open")).status_code == 204
    folder = Path(opened[0][1])
    assert folder == ana.root / "Shared" / "Night" / "v1 Ana" / "Stems" and folder.is_dir()

    folder.parent.rename(ana.root / "elsewhere")
    assert (await client.post(f"/api/collab/versions/{version['id']}/open")).status_code == 404
    # Moved away, it's offered again rather than shown as here.
    version = (await client.get("/api/collab")).json()["tracks"][0]["versions"][0]
    assert version["state"] == "remote"


async def test_a_failed_render_shares_nothing_and_says_why(pcs, client, monkeypatch):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    fake_render(monkeypatch, None, "FL Studio isn't open.")
    run = await share(client, friends=[ben.node.me])
    assert run["phase"] == "failed" and run["message"] == "FL Studio isn't open."
    assert (await client.get("/api/collab")).json()["tracks"] == []


async def test_a_share_that_cant_happen_never_renders(pcs, client, monkeypatch):
    asked = fake_render(monkeypatch, pcs[0].package())
    body = {"title": "Night", "bpm": 140, "music_key": "A min"}
    for extra in ({}, {"friends": [pcs[1].node.me]}, {"track_id": "a" * 32}):
        res = await client.post("/api/collab/shares", json=body | extra)
        assert res.status_code == 409, res.text
    assert asked == []


async def test_a_render_already_running_is_passed_on(pcs, client, monkeypatch):
    ana, ben, _ = pcs
    await befriend(ana, ben)

    async def busy(_body):
        raise HTTPException(409, "FL Studio is already rendering.")

    monkeypatch.setattr(collab.fl_studio, "begin_render", busy)
    res = await client.post(
        "/api/collab/shares",
        json={"title": "N", "bpm": 140, "music_key": "A", "friends": [ben.node.me]},
    )
    assert (res.status_code, res.json()["detail"]) == (409, "FL Studio is already rendering.")


async def test_a_pasted_code_may_have_spaces_and_line_breaks(pcs, client):
    ben = pcs[1].node.me
    pasted = f" {ben[:32].upper()}\n{ben[32:]} "
    assert (await client.post("/api/collab/friends", json={"code": pasted})).status_code == 204
    friends = (await client.get("/api/collab")).json()["friends"]
    assert [(f["id"], f["status"]) for f in friends] == [(ben, "outgoing")]
    refused = await client.post("/api/collab/friends", json={"code": "sam"})
    assert refused.status_code == 409 and "isn't a friend code" in refused.json()["detail"]


async def test_turning_sharing_off_disconnects(pcs, client):
    await client.put("/api/collab/profile", json={"name": "Ana", "enabled": False})
    state = (await client.get("/api/collab")).json()
    assert not state["enabled"] and state["name"] == "Ana" and state["code"] == ""
    assert not pcs[0].node.running


async def test_the_sandbox_has_a_friend_and_never_loads_iroh(tmp_path, monkeypatch):
    # Its own database file: db_engine's sessions share one connection, so one
    # closing rolls back what another is writing.
    pc = Pc("Ana", tmp_path, LocalNetwork())
    async with pc.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    settings = get_settings()
    monkeypatch.setattr(settings, "sandbox", True)
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setitem(sys.modules, "app.services.collab.iroh_transport", None)
    monkeypatch.setattr(instance, "AsyncSessionLocal", pc.sessions)
    instance.get_collab.cache_clear()
    me = instance.get_collab()
    await instance.start_sandbox_friend()
    sam = instance.sandbox_friend
    try:
        await me.set_profile("Ana", True)
        await me.add_friend(sam.me)

        async def friends():
            return me.online(sam.me)

        await until(friends, "Sam says yes")
        await instance.sandbox_friend_shares()

        async def shared():
            return len(await me.tracks_with(sam.me)) == 1

        await until(shared, "Sam's track arrives")
    finally:
        await me.stop()
        await sam.stop()
        await sam._sessions.kw["bind"].dispose()
        await pc.engine.dispose()
        monkeypatch.setattr(instance, "sandbox_friend", None)
        instance.get_collab.cache_clear()
