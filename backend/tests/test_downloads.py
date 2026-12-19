from unittest.mock import AsyncMock

import pytest

from app.api import downloads
from app.config import get_settings

pytestmark = pytest.mark.asyncio
PATH = "/api/downloads/click"
ORIGIN = get_settings().cors_origin_list[0]
HEADERS = {"Origin": ORIGIN}


@pytest.fixture
def notify(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "smtp.resend.com")
    monkeypatch.setattr(settings, "waitlist_notify_to", "owner@example.com")
    mock = AsyncMock()
    monkeypatch.setattr(downloads, "notify_download_click", mock)
    return mock


async def test_click_without_signup(client, notify):
    response = await client.post(PATH, headers=HEADERS)
    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert not response.content
    notify.assert_awaited_once_with("owner@example.com")
    assert (await client.get("/api/waitlist/count")).json() == {"count": 0}


@pytest.mark.parametrize("headers", [{}, {"Origin": "https://other.example"}])
async def test_untrusted_origin(client, notify, headers):
    assert (await client.post(PATH, headers=headers)).status_code == 403
    notify.assert_not_called()


async def test_clicks_have_their_own_rate_limit(client, notify):
    for _ in range(5):
        assert (await client.post(PATH, headers=HEADERS)).status_code == 204
    assert (await client.post(PATH, headers=HEADERS)).status_code == 429
    assert notify.await_count == 5
    other = {**HEADERS, "CF-Connecting-IP": "192.0.2.1"}
    assert (await client.post(PATH, headers=other)).status_code == 204
    assert notify.await_count == 6


@pytest.mark.parametrize("field", ["smtp_host", "waitlist_notify_to"])
async def test_missing_mail_settings(client, notify, monkeypatch, field):
    monkeypatch.setattr(get_settings(), field, "")
    assert (await client.post(PATH, headers=HEADERS)).status_code == 204
    notify.assert_not_called()
