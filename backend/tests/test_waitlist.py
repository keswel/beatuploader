"""Landing-page early-release signup."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.api import waitlist as waitlist_api
from app.config import get_settings
from app.models.waitlist import WaitlistSignup


@pytest.fixture
def sent(monkeypatch):
    """Capture outgoing email instead of sending it, with owner notices on."""
    mails: list[dict] = []

    async def fake_send(**kwargs) -> None:
        mails.append(kwargs)

    monkeypatch.setattr(waitlist_api, "send_email", fake_send)
    monkeypatch.setattr(get_settings(), "waitlist_notify_to", "owner@example.com")
    return mails


@pytest.mark.asyncio
async def test_join_stores_normalized_email_once(client, db_session) -> None:
    for addr in ("Producer@Example.com", "producer@example.com"):
        res = await client.post("/api/waitlist", json={"email": addr})
        assert res.status_code == 204
    rows = (await db_session.scalars(select(WaitlistSignup.email))).all()
    assert rows == ["producer@example.com"]


@pytest.mark.asyncio
async def test_join_rejects_invalid_email(client) -> None:
    res = await client.post("/api/waitlist", json={"email": "not-an-email"})
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_join_is_rate_limited(client) -> None:
    codes = [
        (await client.post("/api/waitlist", json={"email": f"u{i}@example.com"})).status_code
        for i in range(6)
    ]
    assert codes[:5] == [204] * 5
    assert codes[5] == 429


@pytest.mark.asyncio
async def test_count_reflects_unique_signups(client) -> None:
    assert (await client.get("/api/waitlist/count")).json() == {"count": 0}
    for addr in ("a@example.com", "b@example.com", "A@example.com"):
        await client.post("/api/waitlist", json={"email": addr})
    assert (await client.get("/api/waitlist/count")).json() == {"count": 2}


@pytest.mark.asyncio
async def test_download_signup_emails_owner_and_user(client, sent) -> None:
    res = await client.post(
        "/api/waitlist", json={"email": "Beat@Example.com", "source": "download"}
    )
    assert res.status_code == 204
    owner, user = sent
    assert owner["to"] == "owner@example.com"
    assert owner["subject"] == "Download: beat@example.com (#1)"
    assert "tester list" in owner["body"]
    assert user["to"] == "beat@example.com"
    assert user["subject"] == waitlist_api.DOWNLOAD_SUBJECT
    assert "beat@example.com" in user["body"]
    assert user["reply_to"] == "hello@beatuploader.app"


@pytest.mark.asyncio
async def test_early_access_signup_only_emails_owner(client, sent) -> None:
    await client.post("/api/waitlist", json={"email": "a@example.com"})
    assert [m["to"] for m in sent] == ["owner@example.com"]
    assert sent[0]["subject"] == "Early-release signup: a@example.com (#1)"


@pytest.mark.asyncio
async def test_repeat_signup_sends_nothing(client, sent) -> None:
    body = {"email": "a@example.com", "source": "download"}
    await client.post("/api/waitlist", json=body)
    sent.clear()
    res = await client.post("/api/waitlist", json=body)
    assert res.status_code == 204
    assert sent == []


@pytest.mark.asyncio
async def test_no_owner_notice_without_recipient(client, sent, monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "waitlist_notify_to", "")
    await client.post("/api/waitlist", json={"email": "a@example.com", "source": "download"})
    assert [m["to"] for m in sent] == ["a@example.com"]


@pytest.mark.asyncio
async def test_join_rejects_unknown_source(client) -> None:
    res = await client.post(
        "/api/waitlist", json={"email": "a@example.com", "source": "spam"}
    )
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_app_request_is_a_tester_request(client, sent) -> None:
    # The desktop app's YouTube access request: same follow-up as a download.
    res = await client.post("/api/waitlist", json={"email": "a@gmail.com", "source": "app"})
    assert res.status_code == 204
    owner, user = sent
    assert owner["subject"] == "App request: a@gmail.com (#1)"
    assert "desktop app" in owner["body"] and "tester list" in owner["body"]
    assert user["to"] == "a@gmail.com"
    assert user["subject"] == waitlist_api.DOWNLOAD_SUBJECT


@pytest.mark.asyncio
async def test_tester_request_from_early_access_address_emails_both(
    client, sent, db_session
) -> None:
    # Joined the early-release list first, then asked for YouTube access from
    # the app: the owner must hear about it and the producer gets the note.
    await client.post("/api/waitlist", json={"email": "a@gmail.com"})
    sent.clear()

    res = await client.post("/api/waitlist", json={"email": "A@gmail.com", "source": "app"})

    assert res.status_code == 204
    owner, user = sent
    assert owner["subject"] == "App request: a@gmail.com (#1)"
    assert "already on the list" in owner["body"] and "tester list" in owner["body"]
    assert user["to"] == "a@gmail.com"
    assert user["subject"] == waitlist_api.DOWNLOAD_SUBJECT
    row = await db_session.scalar(select(WaitlistSignup))
    assert row.tester_requested_at is not None


@pytest.mark.asyncio
async def test_only_the_first_tester_request_sends_email(client, sent) -> None:
    await client.post("/api/waitlist", json={"email": "a@gmail.com"})
    await client.post("/api/waitlist", json={"email": "a@gmail.com", "source": "app"})
    sent.clear()

    for source in ("app", "download", "early_access"):
        res = await client.post("/api/waitlist", json={"email": "a@gmail.com", "source": source})
        assert res.status_code == 204
    assert sent == []


@pytest.mark.asyncio
async def test_repeat_early_access_signup_sends_nothing(client, sent) -> None:
    await client.post("/api/waitlist", json={"email": "a@example.com"})
    sent.clear()
    res = await client.post("/api/waitlist", json={"email": "a@example.com"})
    assert res.status_code == 204
    assert sent == []


@pytest.mark.asyncio
async def test_tester_request_after_signup_from_old_version(client, sent, db_session) -> None:
    # Rows from before tester_requested_at existed have it unset, whatever
    # form they came from; a tester request from one of them still goes out.
    db_session.add(WaitlistSignup(email="old@example.com"))
    await db_session.commit()

    await client.post("/api/waitlist", json={"email": "old@example.com", "source": "download"})

    assert [m["to"] for m in sent] == ["owner@example.com", "old@example.com"]
