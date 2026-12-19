"""Outbound email: Resend goes over its HTTPS API, never SMTP."""

from __future__ import annotations

import json

import httpx
import pytest

from app.config import get_settings
from app.services import email


@pytest.fixture
def resend(monkeypatch):
    """Point settings at Resend and capture the API calls."""
    calls: list[httpx.Request] = []
    status = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if status["code"] != 200:
            return httpx.Response(status["code"], json={"message": "Invalid API key"})
        return httpx.Response(200, json={"id": "abc"})

    s = get_settings()
    monkeypatch.setattr(s, "smtp_host", "smtp.resend.com")
    monkeypatch.setattr(s, "smtp_password", "re_test_key")
    monkeypatch.setattr(s, "smtp_from", "Beatuploader <noreply@beatuploader.app>")
    monkeypatch.setattr(email, "_resend_transport", httpx.MockTransport(handler))

    def no_smtp(**_):
        raise AssertionError("SMTP must not be used for Resend")

    monkeypatch.setattr(email, "_send_sync", no_smtp)
    return calls, status


@pytest.mark.asyncio
async def test_resend_host_sends_over_https(resend) -> None:
    calls, _ = resend
    await email.send_email(
        to="a@example.com", subject="Hi", body="Body", reply_to="hello@beatuploader.app"
    )
    (req,) = calls
    assert str(req.url) == "https://api.resend.com/emails"
    assert req.headers["authorization"] == "Bearer re_test_key"
    assert json.loads(req.content) == {
        "from": "Beatuploader <noreply@beatuploader.app>",
        "to": ["a@example.com"],
        "subject": "Hi",
        "text": "Body",
        "reply_to": "hello@beatuploader.app",
    }


@pytest.mark.asyncio
async def test_resend_omits_reply_to_when_unset(resend) -> None:
    calls, _ = resend
    await email.send_email(to="a@example.com", subject="Hi", body="Body")
    assert "reply_to" not in json.loads(calls[0].content)


@pytest.mark.asyncio
async def test_resend_error_is_logged_not_raised(resend, caplog) -> None:
    _, status = resend
    status["code"] = 401
    await email.send_email(to="a@example.com", subject="Hi", body="Body")
    assert "Resend API 401" in caplog.text
    assert "re_test_key" not in caplog.text


@pytest.mark.asyncio
async def test_download_retry_uses_same_provider_key(resend, client, monkeypatch):
    calls, status = resend
    owner = "owner@example.com"
    settings = get_settings()
    monkeypatch.setattr(settings, "waitlist_notify_to", owner)
    headers = {"Origin": settings.cors_origin_list[0]}
    status["code"] = 429
    response = await client.post("/api/downloads/click", headers=headers)
    assert response.status_code == 204
    assert len(calls) == 2
    assert calls[0].headers["Idempotency-Key"] == calls[1].headers["Idempotency-Key"]
    assert json.loads(calls[1].content)["to"] == [owner]
    status["code"] = 200
    await client.post("/api/downloads/click", headers=headers)
    assert len(calls) == 3
    assert calls[2].headers["Idempotency-Key"] != calls[0].headers["Idempotency-Key"]
