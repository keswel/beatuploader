"""#116: Library rows show the cover art of the beat's latest upload that has
one; the art lives on the upload job, not the beat."""

from app.api import library as library_api
from app.models.beat import Beat
from app.models.upload import UploadJob, UploadStatus
from app.models.user import User


def _job(user, beat, artwork):
    return UploadJob(
        user_id=user.id, beat_id=beat.id, filename="beat.mp3", status=UploadStatus.done,
        artwork_storage_path=artwork, targets={}, payload_json={},
    )


async def test_beats_carry_their_latest_upload_with_artwork(db_session) -> None:
    db = db_session
    user = User(email="p@example.com", handle="producer", password_hash="x")
    other = User(email="o@example.com", handle="other", password_hash="x")
    db.add_all([user, other])
    await db.flush()
    reuploaded, no_art, art_cleared = (
        Beat(user_id=user.id, title=t, tags=[], plays=0, platform_statuses={})
        for t in ("Reuploaded", "No art", "Art cleared")
    )
    db.add_all([reuploaded, no_art, art_cleared])
    await db.flush()

    first = _job(user, reuploaded, "a.png")
    db.add(first)
    await db.flush()
    latest = _job(user, reuploaded, "b.png")
    db.add(latest)
    await db.flush()
    # A later upload without art doesn't hide the art of the one before.
    db.add(_job(user, reuploaded, None))
    db.add(_job(user, no_art, None))
    # Cleared art (removed, or past its retention) leaves the path NULL.
    db.add(_job(user, art_cleared, None))
    await db.commit()

    beats = await library_api.list_beats(user, db)
    by_title = {b.title: b.artwork_upload_id for b in beats}
    assert by_title == {"Reuploaded": latest.id, "No art": None, "Art cleared": None}
    assert latest.id > first.id

    # Another user's Library never sees these jobs.
    assert await library_api.list_beats(other, db) == []


async def test_empty_library(db_session) -> None:
    user = User(email="p@example.com", handle="producer", password_hash="x")
    db_session.add(user)
    await db_session.commit()

    assert await library_api.list_beats(user, db_session) == []


async def test_search_matches_title_or_tag(db_session) -> None:
    """The search box says "Search title or tag"; the list and its count must
    both find a beat by a tag its title doesn't contain."""
    db = db_session
    user = User(email="p@example.com", handle="producer", password_hash="x")
    db.add(user)
    await db.flush()
    db.add_all([
        Beat(user_id=user.id, title="Midnight", tags=["Dark Trap", "808"], plays=0,
             platform_statuses={}),
        Beat(user_id=user.id, title="Trapdoor", tags=[], plays=0, platform_statuses={}),
        Beat(user_id=user.id, title="Sunrise", tags=["lo-fi/chill", "reggaetón", 'say "hi"'],
             plays=0, platform_statuses={}),
    ])
    await db.commit()

    async def search(q):
        titles = sorted(b.title for b in await library_api.list_beats(user, db, q=q))
        count = (await library_api.count_beats(user, db, q=q)).total
        assert count == len(titles)
        return titles

    # A tag, case-insensitively and in part; a title still matches.
    assert await search("dark trap") == ["Midnight"]
    assert await search("trap") == ["Midnight", "Trapdoor"]
    assert await search("808") == ["Midnight"]
    # Non-ASCII and quotes match the tag as typed, not its stored JSON form.
    assert await search("reggaetón") == ["Sunrise"]
    assert await search('"hi"') == ["Sunrise"]
    assert await search("lo-fi/chill") == ["Sunrise"]
    # Nothing matches the list's own punctuation or an unrelated word.
    assert await search("drill") == []
    assert await search('", "') == []
    assert await search(",") == []
    assert await search("[") == []
