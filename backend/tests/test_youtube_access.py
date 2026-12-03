from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException

from app.api import platforms
from app.config import get_settings


async def test_request_access_opens_prefilled_gmail_draft(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(get_settings(), "local_mode", True)
    monkeypatch.setattr(platforms.webbrowser, "open", opened.append)

    resp = await platforms.request_youtube_access(None)

    assert resp.status_code == 204
    (url,) = opened
    parts = urlsplit(url)
    assert parts.netloc == "mail.google.com"
    query = parse_qs(parts.query)
    assert query["to"] == ["hello@beatuploader.app"]
    assert "YouTube tester" in query["body"][0]


async def test_request_access_is_desktop_only(monkeypatch):
    monkeypatch.setattr(get_settings(), "local_mode", False)
    monkeypatch.setattr(platforms.webbrowser, "open", lambda url: pytest.fail("opened"))
    with pytest.raises(HTTPException) as exc:
        await platforms.request_youtube_access(None)
    assert exc.value.status_code == 404
