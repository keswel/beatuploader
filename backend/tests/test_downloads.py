import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import Settings
from app.services import downloads

pytestmark = pytest.mark.asyncio
OWNER = "owner@example.com"


async def test_only_website_installer_counts_across_pages():
    def releases(request):
        page = int(request.url.params["page"])
        headers = {"link": '<https://api.github.com/next>; rel="next"'} if page == 1 else {}
        assets = [
            {"name": "Beatuploader-setup.exe", "id": page, "download_count": 4},
            {"name": "Beatuploader_1.1.0_x64-setup.exe", "id": 3, "download_count": 9},
        ]
        return httpx.Response(
            200, headers=headers, json=[{"tag_name": f"v{page}", "assets": assets}]
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(releases)) as client:
        assert await downloads.read_counts(client) == {"1": ("v1", 4), "2": ("v2", 4)}


async def test_no_backfill_repeat_and_new_release_without_signups(db_session, monkeypatch):
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(downloads, "send_email", send)
    await downloads.notify_downloads(db_session, {"42": ("v1", 5)}, OWNER)
    send.assert_not_awaited()
    assets = {"42": ("v1", 7), "58": ("v2", 1)}
    await downloads.notify_downloads(db_session, assets, OWNER)
    db_session.expunge_all()
    await downloads.notify_downloads(db_session, assets, OWNER)
    assert [c.kwargs["idempotency_key"] for c in send.await_args_list] == [
        "installer/42/6",
        "installer/42/7",
        "installer/58/1",
    ]
    assert all(c.kwargs["to"] == OWNER for c in send.await_args_list)


async def test_retry_only_unaccepted_download(db_session, monkeypatch):
    send = AsyncMock(side_effect=[True, False, True])
    monkeypatch.setattr(downloads, "send_email", send)
    await downloads.notify_downloads(db_session, {"1": ("v1", 0)}, OWNER)
    assets = {"1": ("v1", 2)}
    assert not await downloads.notify_downloads(db_session, assets, OWNER)
    db_session.expunge_all()
    assert await downloads.notify_downloads(db_session, assets, OWNER)
    assert [c.kwargs["idempotency_key"] for c in send.await_args_list] == [
        "installer/1/1",
        "installer/1/2",
        "installer/1/2",
    ]


@pytest.fixture
def hosted_settings():
    return Settings(
        _env_file=None,
        local_mode=False,
        sandbox=False,
        debug=False,
        smtp_host="smtp.resend.com",
        waitlist_notify_to=OWNER,
    )


@pytest.mark.parametrize(
    "mode",
    [
        {"local_mode": True, "sandbox": True},
        {"local_mode": True},
        {"debug": True},
        {"smtp_host": ""},
        {"waitlist_notify_to": ""},
    ],
)
async def test_watcher_stays_off_outside_configured_host(monkeypatch, mode, hosted_settings):
    settings = hosted_settings.model_copy(update=mode)
    watch = AsyncMock()
    monkeypatch.setattr(downloads, "watch_downloads", watch)
    async with downloads.download_notifications(settings):
        watch.assert_not_called()


async def test_watcher_stops_with_the_host(monkeypatch, hosted_settings):
    started = asyncio.Future()
    pending = asyncio.Future()

    async def watch(recipient):
        started.set_result(recipient)
        await pending

    monkeypatch.setattr(downloads, "watch_downloads", watch)
    async with downloads.download_notifications(hosted_settings):
        assert await asyncio.wait_for(started, timeout=1) == OWNER
        assert not pending.done()
    assert pending.cancelled()
