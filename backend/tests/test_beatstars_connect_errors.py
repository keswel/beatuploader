"""Connecting BeatStars shows the producer only messages we wrote. BeatStars'
own wording and internal errors go to the log."""

import pytest

from app.api import platforms
from app.services.platforms._beatstars_http import BeatStarsApiError


async def _headers(client, valid_password) -> dict:
    reg = await client.post(
        "/api/auth/register",
        json={"email": "bs@example.com", "handle": "bsconnect", "password": valid_password},
    )
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


async def _connect_failing_with(exc, client, valid_password, monkeypatch):
    async def fail(**_):
        raise exc

    monkeypatch.setattr(platforms, "beatstars_connect_with_credentials", fail)
    return await client.post(
        "/api/platforms/beatstars/credentials",
        json={"username": "bs@example.com", "password": "x"},
        headers=await _headers(client, valid_password),
    )


async def test_our_message_reaches_the_producer(client, valid_password, monkeypatch):
    res = await _connect_failing_with(
        BeatStarsApiError("Wrong BeatStars email or password."), client, valid_password, monkeypatch
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "Wrong BeatStars email or password."


@pytest.mark.parametrize("exc", [RuntimeError("CANARY diagnostic"), ValueError("CANARY")])
async def test_anything_else_is_logged_not_shown(exc, client, valid_password, monkeypatch, caplog):
    res = await _connect_failing_with(exc, client, valid_password, monkeypatch)
    assert res.status_code == 500
    assert "CANARY" not in res.text
    assert res.json()["detail"] == platforms._CONNECT_FAILED
    assert "CANARY" in caplog.text
