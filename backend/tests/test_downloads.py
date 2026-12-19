from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import downloads


@pytest.mark.asyncio
async def test_only_website_installer_counts_across_pages():
    def releases(request):
        page = int(request.url.params["page"])
        headers = {"link": '<https://api.github.com/next>; rel="next"'} if page == 1 else {}
        return httpx.Response(
            200,
            headers=headers,
            json=[
                {
                    "tag_name": f"v{page}",
                    "assets": [
                        {"name": "Beatuploader-setup.exe", "id": page, "download_count": 4},
                        {"name": "Beatuploader_1.1.0_x64-setup.exe", "id": 3, "download_count": 9},
                    ],
                }
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(releases)) as client:
        assert await downloads.read_counts(client) == {"1": ("v1", 4), "2": ("v2", 4)}


@pytest.mark.asyncio
async def test_no_backfill_repeat_and_new_release_without_signups(db_session, monkeypatch):
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(downloads, "send_email", send)
    owner = "owner@example.com"
    await downloads.notify_downloads(db_session, {"42": ("v1", 5)}, owner)
    send.assert_not_awaited()
    assets = {"42": ("v1", 7), "58": ("v2", 1)}
    await downloads.notify_downloads(db_session, assets, owner)
    db_session.expunge_all()
    await downloads.notify_downloads(db_session, assets, owner)
    assert [c.kwargs["idempotency_key"] for c in send.await_args_list] == [
        "installer/42/6",
        "installer/42/7",
        "installer/58/1",
    ]
    assert all(c.kwargs["to"] == owner for c in send.await_args_list)


@pytest.mark.asyncio
async def test_retry_only_unaccepted_download(db_session, monkeypatch):
    send = AsyncMock(side_effect=[True, False, True])
    monkeypatch.setattr(downloads, "send_email", send)
    owner = "owner@example.com"
    await downloads.notify_downloads(db_session, {"1": ("v1", 0)}, owner)
    assets = {"1": ("v1", 2)}
    assert not await downloads.notify_downloads(db_session, assets, owner)
    db_session.expunge_all()
    assert await downloads.notify_downloads(db_session, assets, owner)
    assert [c.kwargs["idempotency_key"] for c in send.await_args_list] == [
        "installer/1/1",
        "installer/1/2",
        "installer/1/2",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "local,sandbox,debug",
    [(True, True, False), (True, False, False), (False, False, True), (False, False, False)],
)
async def test_watcher_only_runs_on_production_host(monkeypatch, local, sandbox, debug):
    import asyncio

    from app import main

    for name in ("init_db", "ensure_local_user", "recover_interrupted_jobs", "clear_old_artwork"):
        monkeypatch.setattr(main, name, AsyncMock())
    monkeypatch.setattr(main.sandbox, "connect_all", AsyncMock())
    monkeypatch.setattr(main, "prune_diagnostics", lambda: None)
    monkeypatch.setattr(main.settings, "local_mode", local)
    monkeypatch.setattr(main.settings, "sandbox", sandbox)
    monkeypatch.setattr(main.settings, "debug", debug)
    monkeypatch.setattr(main.settings, "smtp_host", "smtp.resend.com")
    monkeypatch.setattr(main.settings, "waitlist_notify_to", "owner@example.com")
    watch = AsyncMock()
    monkeypatch.setattr(main, "watch_downloads", watch)
    async with main.lifespan(main.app):
        await asyncio.sleep(0)
    if local or debug:
        watch.assert_not_called()
    else:
        watch.assert_awaited_once_with("owner@example.com")
