"""Overview's and Library's counts cover every row, not the capped lists."""

from datetime import UTC, datetime, timedelta

from app.models.beat import Beat
from app.models.upload import UploadJob, UploadStatus


async def _register(client, n: int = 1) -> tuple[int, dict]:
    res = await client.post(
        "/api/auth/register",
        json={"email": f"p{n}@example.com", "password": "Str0ng!Password", "handle": f"producer{n}"},
    )
    body = res.json()
    return body["user"]["id"], {"Authorization": f"Bearer {body['access_token']}"}


def _job(user_id: int, created_at: datetime) -> UploadJob:
    return UploadJob(
        user_id=user_id, filename="beat.mp3", status=UploadStatus.done, progress=100,
        targets={}, payload_json={}, created_at=created_at,
    )


def _beat(user_id: int, title: str, released: bool = True, plays: int = 0) -> Beat:
    return Beat(
        user_id=user_id, title=title, tags=[], plays=plays, platform_statuses={},
        released_at=datetime.now(UTC) if released else None,
    )


async def test_stats_count_past_the_list_caps(client, db_session):
    user_id, headers = await _register(client)
    other_id, _ = await _register(client, 2)
    now = datetime.now(UTC)
    # More than /uploads (100) and the Library page (50) return.
    db_session.add_all([_job(user_id, now - timedelta(days=1)) for _ in range(30)])
    db_session.add_all([_job(user_id, now - timedelta(days=30)) for _ in range(100)])
    db_session.add_all([_beat(user_id, f"Beat {i}", plays=2) for i in range(117)])
    db_session.add_all([_beat(user_id, f"Draft {i}", released=False) for i in range(3)])
    # Someone else's rows never count.
    db_session.add_all([_job(other_id, now), _beat(other_id, "Theirs")])
    await db_session.commit()

    res = await client.get("/api/stats", headers=headers)

    assert res.status_code == 200
    assert res.json() == {
        "uploads": 130,
        "uploads_this_week": 30,
        "beats": 120,
        "drafts": 3,
        "plays": 234,
    }


async def test_stats_for_a_new_user_are_zero(client):
    _, headers = await _register(client)

    res = await client.get("/api/stats", headers=headers)

    assert res.json() == {
        "uploads": 0, "uploads_this_week": 0, "beats": 0, "drafts": 0, "plays": 0,
    }


async def test_library_count_matches_the_search(client, db_session):
    user_id, headers = await _register(client)
    other_id, _ = await _register(client, 2)
    db_session.add_all([_beat(user_id, f"Night {i}") for i in range(60)])
    db_session.add_all([_beat(user_id, f"Day {i}") for i in range(15)])
    db_session.add(_beat(other_id, "Night theirs"))
    await db_session.commit()

    everything = await client.get("/api/library/count", headers=headers)
    night = await client.get("/api/library/count", params={"q": "night"}, headers=headers)

    assert everything.json() == {"total": 75}
    assert night.json() == {"total": 60}


async def test_library_pages_with_offset(client, db_session):
    user_id, headers = await _register(client)
    db_session.add_all([_beat(user_id, f"Beat {i}") for i in range(75)])
    await db_session.commit()

    first = await client.get("/api/library", params={"limit": 50}, headers=headers)
    second = await client.get("/api/library", params={"limit": 50, "offset": 50}, headers=headers)

    ids = [b["id"] for b in first.json() + second.json()]
    assert len(first.json()) == 50 and len(second.json()) == 25
    assert len(set(ids)) == 75
