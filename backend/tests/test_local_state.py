"""The desktop Upload draft and prefs, kept in the data folder across restarts."""

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api import local_state as local_state_api
from app.config import get_settings


@pytest_asyncio.fixture
async def local(tmp_path, monkeypatch):
    # The router is only mounted in local mode, so give it its own app here.
    monkeypatch.setattr(get_settings(), "data_dir", str(tmp_path))
    app = FastAPI()
    app.include_router(local_state_api.router, prefix="/api")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac, tmp_path


async def test_draft_round_trips_fields_and_files(local):
    client, _ = local
    meta = {"title": "Midnight Drive", "bpm": "142", "tags": "trap, dark", "targets": ["youtube"]}
    assert (await client.put("/api/draft/meta", json=meta)).status_code == 204
    res = await client.put(
        "/api/draft/files/tagged", files={"file": ("midnight drive.mp3", b"mp3-bytes")}
    )
    saved = res.json()
    assert {k: saved[k] for k in ("role", "name", "size_bytes")} == {
        "role": "tagged", "name": "midnight drive.mp3", "size_bytes": 9,
    }
    assert saved["saved_at"]  # shown as "Saved copy · <time>" in the slot

    draft = (await client.get("/api/draft")).json()

    assert draft["meta"]["title"] == "Midnight Drive"
    assert draft["meta"]["bpm"] == "142"
    assert draft["meta"]["targets"] == ["youtube"]
    assert [(f["role"], f["name"], f["size_bytes"]) for f in draft["files"]] == [
        ("tagged", "midnight drive.mp3", 9)
    ]
    file = await client.get("/api/draft/files/tagged")
    assert file.content == b"mp3-bytes"


async def test_replacing_a_slot_keeps_only_the_new_file(local):
    client, data_dir = local
    await client.put("/api/draft/files/master", files={"file": ("old.wav", b"old")})
    await client.put("/api/draft/files/master", files={"file": ("new.wav", b"newer")})

    assert sorted(p.name for p in (data_dir / "draft" / "master").iterdir()) == ["new.wav"]
    files = (await client.get("/api/draft")).json()["files"]
    assert [(f["role"], f["name"], f["size_bytes"]) for f in files] == [("master", "new.wav", 5)]


async def test_a_rejected_file_leaves_the_slot_as_it_was(local):
    client, _ = local
    await client.put("/api/draft/files/tagged", files={"file": ("beat.mp3", b"keep")})

    res = await client.put("/api/draft/files/tagged", files={"file": ("beat.exe", b"x")})

    assert res.status_code == 422
    assert (await client.get("/api/draft/files/tagged")).content == b"keep"


async def test_removing_a_slot_and_clearing_the_draft(local):
    client, data_dir = local
    await client.put("/api/draft/meta", json={"title": "x"})
    await client.put("/api/draft/files/tagged", files={"file": ("a.mp3", b"a")})
    await client.put("/api/draft/files/artwork", files={"file": ("a.png", b"a")})

    await client.delete("/api/draft/files/artwork")
    assert [f["role"] for f in (await client.get("/api/draft")).json()["files"]] == ["tagged"]
    assert (await client.get("/api/draft/files/artwork")).status_code == 404

    await client.delete("/api/draft")
    assert (await client.get("/api/draft")).json() == {"meta": None, "files": []}
    assert not (data_dir / "draft").exists()


async def test_an_unreadable_draft_is_ignored_not_an_error(local):
    client, data_dir = local
    (data_dir / "draft").mkdir()
    (data_dir / "draft" / "meta.json").write_text("{not json", encoding="utf-8")

    res = await client.get("/api/draft")

    assert res.status_code == 200
    assert res.json()["meta"] is None


@pytest.mark.parametrize("bad", [{"title": "x" * 201}, {"targets": ["myspace"]}])
async def test_draft_fields_are_validated(local, bad):
    client, _ = local
    assert (await client.put("/api/draft/meta", json=bad)).status_code == 422


async def test_prefs_merge_and_persist(local):
    client, data_dir = local
    defaults = {
        "theme": None,
        "dev_notice_dismissed": False,
        "welcome_seen": False,
        "youtube_access_email": None,
        "youtube_access_requested_at": None,
        "companion_enabled": True,
        "start_with_windows": False,
    }
    assert (await client.get("/api/prefs")).json() == defaults

    await client.patch("/api/prefs", json={"theme": "light"})
    await client.patch("/api/prefs", json={"dev_notice_dismissed": True})
    await client.patch("/api/prefs", json={"welcome_seen": True})

    prefs = (await client.get("/api/prefs")).json()
    assert prefs == defaults | {"theme": "light", "dev_notice_dismissed": True, "welcome_seen": True}
    assert (data_dir / "prefs.json").is_file()
    assert (await client.patch("/api/prefs", json={"theme": "blue"})).status_code == 422


@pytest.mark.parametrize("field", ["dev_notice_dismissed", "welcome_seen"])
async def test_a_null_switch_is_rejected_and_keeps_the_other_prefs(local, field):
    # A null once got saved into a bool field; the next read then threw the
    # whole file away and every pref went back to its default.
    client, _ = local
    await client.patch("/api/prefs", json={"theme": "light", "welcome_seen": True})
    before = (await client.get("/api/prefs")).json()

    assert (await client.patch("/api/prefs", json={field: None})).status_code == 422
    assert (await client.get("/api/prefs")).json() == before


async def test_a_null_theme_follows_windows_again(local):
    client, _ = local
    await client.patch("/api/prefs", json={"theme": "dark", "welcome_seen": True})

    res = await client.patch("/api/prefs", json={"theme": None})
    assert res.status_code == 200
    assert res.json()["theme"] is None and res.json()["welcome_seen"] is True


async def test_unsent_prefs_are_left_alone(local):
    client, _ = local
    await client.patch("/api/prefs", json={"companion_enabled": False, "dev_notice_dismissed": True})
    await client.patch("/api/prefs", json={"theme": "light"})

    prefs = (await client.get("/api/prefs")).json()
    assert prefs["companion_enabled"] is False and prefs["dev_notice_dismissed"] is True


async def test_prefs_patch_cant_fake_a_youtube_access_request(local):
    # Only the access-request endpoint sets these, once the waitlist has it.
    client, _ = local
    await client.patch("/api/prefs", json={"youtube_access_email": "x@example.com"})
    assert (await client.get("/api/prefs")).json()["youtube_access_email"] is None
