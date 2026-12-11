"""The build's feature flags: set by the shell (FEATURES, JSON from
desktop/features.json) and served to the page."""

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import features
from app.config import Settings, get_settings


def test_the_shell_hands_the_flags_over_as_json(monkeypatch):
    monkeypatch.setenv("FEATURES", '{"companion": true, "other": false}')
    assert Settings().features == {"companion": True, "other": False}


def test_without_the_shell_every_feature_is_off(monkeypatch):
    monkeypatch.delenv("FEATURES", raising=False)
    assert Settings().features == {}


async def test_the_page_reads_the_flags(monkeypatch):
    monkeypatch.setattr(get_settings(), "features", {"companion": True})
    app = FastAPI()
    app.include_router(features.router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/features")).json() == {"companion": True}
