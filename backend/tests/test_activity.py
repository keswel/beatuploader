"""What's running, for the shell's update prompt (installing stops the sidecar,
and every upload and render with it)."""
import asyncio
from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import activity, fl_studio
from app.services import jobs


async def _get_activity() -> dict:
    app = FastAPI()
    app.include_router(activity.router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return (await client.get("/api/activity")).json()


async def test_nothing_running():
    assert await _get_activity() == {"uploads": 0, "rendering": False}


async def test_running_uploads_and_a_render_are_reported(monkeypatch):
    blocker = asyncio.Event()
    task = asyncio.create_task(blocker.wait())
    monkeypatch.setattr(jobs, "_in_flight", {task})
    render = fl_studio._Render(id="r", dir=Path("unused"))
    monkeypatch.setattr(fl_studio, "_renders", {"r": render})

    assert await _get_activity() == {"uploads": 1, "rendering": True}

    render.status = "done"
    assert (await _get_activity())["rendering"] is False
    blocker.set()
    await task

