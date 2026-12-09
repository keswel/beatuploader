import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import HTTPException

from app.api import platforms
from app.config import get_settings
from app.schemas.platform import YouTubeAccessRequest
from app.services import local_state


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


# ── Requesting tester access from inside the app ─────────────────────────────


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "local_mode", True)
    monkeypatch.setattr(get_settings(), "data_dir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "waitlist_url", "https://hosted.test/api/waitlist")


def _waitlist(monkeypatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(platforms, "_waitlist_transport", httpx.MockTransport(record))
    return seen


async def test_access_request_goes_to_the_waitlist_and_is_remembered(desktop, monkeypatch):
    seen = _waitlist(monkeypatch, lambda r: httpx.Response(204))

    out = await platforms.youtube_access_request(
        YouTubeAccessRequest(email="Beat@Gmail.com"), None
    )

    (req,) = seen
    assert str(req.url) == "https://hosted.test/api/waitlist"
    assert json.loads(req.content) == {"email": "beat@gmail.com", "source": "app"}
    assert out.email == "beat@gmail.com"
    prefs = local_state.read_prefs()
    assert prefs.youtube_access_email == "beat@gmail.com"
    assert prefs.youtube_access_requested_at == out.requested_at


@pytest.mark.parametrize(
    ("response", "status"),
    [
        (lambda r: httpx.Response(500), 502),
        (lambda r: httpx.Response(422), 502),  # e.g. a hosted API without source="app"
        (lambda r: httpx.Response(429), 429),
    ],
)
async def test_a_refused_request_is_not_remembered(desktop, monkeypatch, response, status):
    _waitlist(monkeypatch, response)

    with pytest.raises(HTTPException) as exc:
        await platforms.youtube_access_request(YouTubeAccessRequest(email="a@gmail.com"), None)

    assert exc.value.status_code == status
    assert local_state.read_prefs().youtube_access_requested_at is None


async def test_an_unreachable_waitlist_is_a_clean_error(desktop, monkeypatch):
    def down(request):
        raise httpx.ConnectError("offline", request=request)

    _waitlist(monkeypatch, down)
    with pytest.raises(HTTPException) as exc:
        await platforms.youtube_access_request(YouTubeAccessRequest(email="a@gmail.com"), None)
    assert exc.value.status_code == 502
    assert "offline" not in exc.value.detail  # never the exception text


async def test_access_request_is_desktop_only(monkeypatch):
    monkeypatch.setattr(get_settings(), "local_mode", False)
    with pytest.raises(HTTPException) as exc:
        await platforms.youtube_access_request(YouTubeAccessRequest(email="a@gmail.com"), None)
    assert exc.value.status_code == 404
