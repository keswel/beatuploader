"""Sandbox mode (`beatuploader --sandbox`): the app against fake platforms.

Its promises: it never touches the producer's real data, never reaches a real
platform (or a browser, or the waitlist), and each failure mode ends the way
the real failure does. Nothing here touches a network or a platform API.
"""

import asyncio
import json

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import desktop, local_secrets
from app.api import platforms, sandbox as sandbox_api
from app.config import get_settings
from app.db import get_db
from app.models.platform import PlatformConnection, PlatformProvider, PlatformStatus
from app.sandbox import MARKER, SandboxRefused, claim_data_dir
from app.services import jobs, local_state
from app.services.platforms import get_connector, list_connectors, sandbox as fake
from app.services.platforms.base import BeatMetadata
from app.services.platforms.beatstars import BeatStarsConnector
from app.services.platforms.sandbox import SandboxConnector
from app.services.platforms.soundcloud import SoundCloudConnector
from app.services.platforms.youtube import YouTubeConnector
from tests.test_job_failures import BOTH, _job, _payload
from tests.test_publish_exactly_once import _retry, _targets

BS, YT = PlatformProvider.beatstars, PlatformProvider.youtube


# ─── claim_data_dir ──────────────────────────────────────────────────────────


def test_the_sandbox_needs_its_own_folder(tmp_path):
    with pytest.raises(SandboxRefused):
        claim_data_dir("", tmp_path / "real")


def test_the_sandbox_never_takes_the_real_folder_or_one_next_to_it_in_the_tree(tmp_path):
    real = tmp_path / "real"
    (real / "inner").mkdir(parents=True)
    for requested in (real, real / "inner", tmp_path):
        with pytest.raises(SandboxRefused):
            claim_data_dir(str(requested), real)
    assert not (real / MARKER).exists()


def test_the_sandbox_refuses_a_folder_that_has_someones_files(tmp_path):
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "beats.db").write_text("x")
    with pytest.raises(SandboxRefused):
        claim_data_dir(str(mine), tmp_path / "real")
    assert not (mine / MARKER).exists()


def test_the_sandbox_takes_an_empty_or_new_folder_and_marks_it(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert claim_data_dir(str(empty), tmp_path / "real") == empty.resolve()
    assert (empty / MARKER).is_file()
    fresh = claim_data_dir(str(tmp_path / "new" / "deeper"), tmp_path / "real")
    assert (fresh / MARKER).is_file()


def test_the_sandbox_reuses_its_own_folder_with_files_in_it(tmp_path):
    folder = claim_data_dir(str(tmp_path / "sb"), tmp_path / "real")
    (folder / "beatuploader.db").write_text("x")
    assert claim_data_dir(str(folder), tmp_path / "real") == folder
    assert (folder / "beatuploader.db").read_text() == "x"


# ─── settings ────────────────────────────────────────────────────────────────


@pytest.fixture
def fresh_settings():
    get_settings.cache_clear()
    yield get_settings
    get_settings.cache_clear()


def test_sandbox_without_local_mode_does_not_start(monkeypatch, fresh_settings):
    monkeypatch.setenv("SANDBOX", "1")
    monkeypatch.setenv("LOCAL_MODE", "0")
    with pytest.raises(RuntimeError, match="local mode"):
        fresh_settings()


def test_the_sandbox_key_never_touches_the_os_vault(monkeypatch, tmp_path, fresh_settings):
    import keyring

    touched: list[str] = []
    # The vault code swallows errors, so record the touch instead of raising.
    monkeypatch.setattr(keyring, "get_password", lambda *a: touched.append("get"))
    monkeypatch.setattr(keyring, "set_password", lambda *a: touched.append("set"))
    monkeypatch.setenv("LOCAL_MODE", "1")
    monkeypatch.setenv("SANDBOX", "1")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "sb"))

    settings = fresh_settings()

    assert touched == []
    assert (tmp_path / "sb" / local_secrets._FALLBACK_FILE).read_text() == (
        settings.token_encryption_key
    )
    assert settings.data_dir == str((tmp_path / "sb").resolve())
    assert (tmp_path / "sb" / MARKER).is_file()


# ─── registry ────────────────────────────────────────────────────────────────


def test_in_the_sandbox_every_connector_is_a_fake(monkeypatch):
    monkeypatch.setattr(get_settings(), "sandbox", True)
    connectors = list_connectors()
    assert {c.provider for c in connectors} == {YT, BS, PlatformProvider.soundcloud}
    assert all(type(c) is SandboxConnector for c in connectors)
    assert type(get_connector(YT)) is SandboxConnector
    assert get_connector(BS).display_name == BeatStarsConnector().display_name


def test_outside_the_sandbox_no_connector_is_a_fake(monkeypatch):
    monkeypatch.setattr(get_settings(), "sandbox", False)
    kinds = {type(c) for c in list_connectors()}
    assert kinds == {YouTubeConnector, SoundCloudConnector, BeatStarsConnector}
    assert not isinstance(get_connector(YT), SandboxConnector)


# ─── the upload pipeline against the fakes ───────────────────────────────────


@pytest.fixture
def sandboxed(sm, monkeypatch):
    """The real job runner, handed fakes by the real registry."""
    monkeypatch.setattr(get_settings(), "sandbox", True)
    monkeypatch.setattr(fake, "AsyncSessionLocal", sm)
    real_sleep = asyncio.sleep

    async def quick(_delay, *args):
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", quick)
    fake.reset()
    yield sm
    fake.reset()


@pytest.fixture
def sm(db_engine, monkeypatch):
    sm = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs, "AsyncSessionLocal", sm)
    return sm


async def _status(sm, provider):
    async with sm() as db:
        return await db.scalar(
            select(PlatformConnection).where(PlatformConnection.provider == provider)
        )


async def test_ok_publishes_both_platforms_with_the_real_file_sizes(sandboxed, tmp_path):
    job_id, user_id = await _job(sandboxed, tmp_path)
    await jobs._run_job(job_id, user_id, _payload())

    targets = await _targets(sandboxed, job_id)
    for name in BOTH:
        assert targets[name]["status"] == "done"
        assert targets[name]["public_url"].startswith(f"https://sandbox.invalid/{name}/")
    published = {p.provider: p for p in fake.STATE.published}
    assert set(published) == set(BOTH)
    assert all(p.title == "Midnight" for p in published.values())
    assert all(p.files and set(p.files.values()) == {1} for p in published.values())
    assert {p.external_id for p in published.values()} == {
        targets[n]["external_id"] for n in BOTH
    }


async def test_expired_fails_the_target_and_flags_the_connection(sandboxed, tmp_path):
    fake.set_mode(BS, "expired")
    job_id, user_id = await _job(sandboxed, tmp_path)
    await jobs._run_job(job_id, user_id, _payload())

    targets = await _targets(sandboxed, job_id)
    assert targets["beatstars"]["status"] == "failed"
    assert "Reconnect" in targets["beatstars"]["error"]
    assert targets["youtube"]["status"] == "done"
    assert (await _status(sandboxed, BS)).status == PlatformStatus.error
    assert (await _status(sandboxed, YT)).status == PlatformStatus.connected
    assert [p.provider for p in fake.STATE.published] == ["youtube"]


async def test_unreachable_fails_the_target_and_keeps_the_connection(sandboxed, tmp_path):
    fake.set_mode(YT, "unreachable")
    job_id, user_id = await _job(sandboxed, tmp_path)
    await jobs._run_job(job_id, user_id, _payload())

    targets = await _targets(sandboxed, job_id)
    assert targets["youtube"]["status"] == "failed"
    assert "reach" in targets["youtube"]["error"]
    assert (await _status(sandboxed, YT)).status == PlatformStatus.connected
    assert [p.provider for p in fake.STATE.published] == ["beatstars"]


async def test_refused_keeps_the_draft_and_a_retry_publishes_it_once(sandboxed, tmp_path):
    fake.set_mode(YT, "refused")
    job_id, user_id = await _job(sandboxed, tmp_path)
    await jobs._run_job(job_id, user_id, _payload())

    target = (await _targets(sandboxed, job_id))["youtube"]
    assert target["status"] == "failed"
    assert "refused" in target["error"]
    draft = target["draft_id"]
    assert draft.startswith("sandbox-youtube-")
    assert all(p.provider != "youtube" for p in fake.STATE.published)

    fake.set_mode(YT, "ok")
    await _retry(sandboxed, job_id)

    target = (await _targets(sandboxed, job_id))["youtube"]
    assert target["status"] == "done"
    assert target["external_id"] == draft
    assert [p.external_id for p in fake.STATE.published if p.provider == "youtube"] == [draft]
    assert len(fake.STATE.published) == 2  # beatstars was never published twice


async def test_a_crash_shows_the_generic_message_not_the_internal_one(sandboxed, tmp_path):
    fake.set_mode(BS, "crash")
    job_id, user_id = await _job(sandboxed, tmp_path)
    await jobs._run_job(job_id, user_id, _payload())

    target = (await _targets(sandboxed, job_id))["beatstars"]
    assert target["status"] == "failed"
    assert target["error"] == jobs._CRASHED
    assert "sandbox crash" not in target["error"]


# ─── the /sandbox API ────────────────────────────────────────────────────────


@pytest.fixture
async def sandbox_client(sandboxed):
    app = FastAPI()
    app.include_router(sandbox_api.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_get_shows_modes_and_what_was_published(sandbox_client, sandboxed, tmp_path):
    fake.set_mode(BS, "slow")
    job_id, user_id = await _job(sandboxed, tmp_path)
    fake.set_mode(BS, "ok")
    await jobs._run_job(job_id, user_id, _payload())
    fake.set_mode(YT, "refused")

    body = (await sandbox_client.get("/sandbox")).json()
    assert body["modes"] == {"youtube": "refused"}
    assert {p["provider"] for p in body["published"]} == set(BOTH)
    assert body["data_dir"] == get_settings().data_dir


async def test_put_mode_sets_it_and_ok_clears_it(sandbox_client):
    res = await sandbox_client.put("/sandbox/mode", json={"provider": "beatstars", "mode": "expired"})
    assert res.json()["modes"] == {"beatstars": "expired"}
    assert fake.STATE.mode(BS) == "expired"
    res = await sandbox_client.put("/sandbox/mode", json={"provider": "beatstars", "mode": "ok"})
    assert res.json()["modes"] == {}
    assert fake.STATE.mode(BS) == "ok"


async def test_an_unknown_mode_or_platform_is_refused(sandbox_client):
    bad = await sandbox_client.put("/sandbox/mode", json={"provider": "beatstars", "mode": "boom"})
    assert bad.status_code == 422
    # SoundCloud has no fake to steer.
    sc = await sandbox_client.put("/sandbox/mode", json={"provider": "soundcloud", "mode": "slow"})
    assert sc.status_code == 400
    assert fake.STATE.modes == {}


async def test_reset_clears_modes_and_published_and_reconnects(
    sandbox_client, sandboxed, tmp_path
):
    job_id, user_id = await _job(sandboxed, tmp_path)
    await jobs._run_job(job_id, user_id, _payload())
    fake.set_mode(BS, "expired")
    async with sandboxed() as db:
        conn = await db.scalar(
            select(PlatformConnection).where(PlatformConnection.provider == BS)
        )
        conn.status = PlatformStatus.error
        conn.last_error = "Reconnect"
        await db.commit()

    body = (await sandbox_client.post("/sandbox/reset")).json()

    assert body["modes"] == {} and body["published"] == []
    assert fake.STATE.modes == {} and fake.STATE.published == []
    for provider in (BS, YT):
        row = await _status(sandboxed, provider)
        assert row.status == PlatformStatus.connected
        assert row.last_error is None


# ─── the Platforms routes in the sandbox ─────────────────────────────────────


@pytest.fixture
async def platform_client(sandboxed, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "local_mode", True)
    monkeypatch.setattr(get_settings(), "data_dir", str(tmp_path))

    async def db():
        async with sandboxed() as session:
            yield session

    app = FastAPI()
    app.include_router(platforms.router)
    app.dependency_overrides[get_db] = db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _no_browser(monkeypatch):
    def opened(url):
        raise AssertionError(f"the sandbox opened a browser at {url}")

    monkeypatch.setattr(platforms.webbrowser, "open", opened)


async def test_connecting_in_the_sandbox_is_instant_and_opens_no_browser(
    platform_client, sandboxed, monkeypatch, tmp_path
):
    _no_browser(monkeypatch)
    await _job(sandboxed, tmp_path)
    async with sandboxed() as db:
        row = await db.scalar(select(PlatformConnection).where(PlatformConnection.provider == YT))
        row.status = PlatformStatus.error
        await db.commit()

    res = await platform_client.post("/platforms/youtube/connect")

    assert res.status_code == 200
    assert res.json()["authorize_url"] == ""
    assert (await _status(sandboxed, YT)).status == PlatformStatus.connected


async def test_beatstars_credentials_are_never_used_in_the_sandbox(
    platform_client, sandboxed, monkeypatch
):
    def login(*args, **kwargs):
        raise AssertionError("the sandbox logged in to BeatStars")

    monkeypatch.setattr(platforms, "beatstars_connect_with_credentials", login)

    res = await platform_client.post(
        "/platforms/beatstars/credentials", json={"username": "a@b.co", "password": "pw"}
    )

    assert res.json()["status"] == "connected"
    assert (await _status(sandboxed, BS)).status == PlatformStatus.connected


async def test_requesting_youtube_access_sends_nothing_in_the_sandbox(
    platform_client, monkeypatch
):
    def waitlist(request):
        raise AssertionError("the sandbox reached the waitlist")

    monkeypatch.setattr(platforms, "_waitlist_transport", httpx.MockTransport(waitlist))
    _no_browser(monkeypatch)

    res = await platform_client.post(
        "/platforms/youtube/access-request", json={"email": "Beat@Gmail.com"}
    )
    assert res.status_code == 200
    assert res.json()["email"] == "beat@gmail.com"
    assert local_state.read_prefs().youtube_access_email == "beat@gmail.com"

    assert (await platform_client.post("/platforms/youtube/request-access")).status_code == 204


# ─── the launcher's info file ────────────────────────────────────────────────


def test_the_shell_leaves_an_agent_the_url_and_session(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "data_dir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "local_port", 51234)
    monkeypatch.setattr(get_settings(), "local_session_token", "s3cret")

    path = desktop._write_sandbox_info(get_settings())

    assert path == tmp_path / "sandbox.json"
    info = json.loads(path.read_text(encoding="utf-8"))
    assert info == {
        "url": "http://127.0.0.1:51234",
        "session": "s3cret",
        "data_dir": str(tmp_path),
        "pid": info["pid"],
    }
    assert isinstance(info["pid"], int) and info["pid"] > 0


def test_a_file_where_the_folder_should_be_is_refused_cleanly(tmp_path):
    not_a_folder = tmp_path / "notes.txt"
    not_a_folder.write_text("x", encoding="utf-8")
    with pytest.raises(SandboxRefused):
        claim_data_dir(str(not_a_folder), tmp_path / "real")


def test_the_api_offers_exactly_the_modes_the_fakes_have():
    from typing import get_args

    from app.schemas.sandbox import SandboxMode

    assert set(get_args(SandboxMode.model_fields["mode"].annotation)) == set(fake.MODES)


async def test_a_new_beat_after_a_relaunch_never_reuses_an_old_draft_id(sandboxed, tmp_path):
    # A reused sandbox folder keeps its old jobs, and a relaunch starts the
    # fakes' state over. A repeated id would hide the new beat from `published`.
    beat = tmp_path / "beat.mp3"
    beat.write_bytes(b"x")
    seen: list[str] = []

    async def remember(draft_id: str) -> None:
        seen.append(draft_id)

    for _ in range(2):
        fake.reset()  # what a relaunch does to the fakes' state
        meta = BeatMetadata(
            title="t", tags=[], bpm=None, music_key=None, price_cents=None,
            tagged_path=beat, draft_cb=remember,
        )
        await get_connector(PlatformProvider.youtube).upload(None, file_path=beat, meta=meta)
    assert len(set(seen)) == 2
