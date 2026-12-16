"""The inputs behind past bugs, generated instead of picked.

Each property is the rule a bug broke, checked over arbitrary text (Hypothesis
tries braces, angle brackets, huge and empty strings, odd unicode) rather
than the one example that was reported.
"""

import re

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from pydantic import ValidationError

from app.config import get_settings
from app.models.beat import Beat
from app.models.upload import UploadJob
from app.schemas import limits
from app.schemas.local_state import PrefsOut, PrefsUpdate
from app.schemas.upload import UploadCreate
from app.services import jobs, local_state
from app.services.platforms import youtube
from app.services.platforms.base import BeatMetadata

# No per-example time limit: a slow CI runner mustn't fail a property that holds.
settings.register_profile("repo", deadline=None)
settings.load_profile("repo")

_PLACEHOLDER = re.compile(r"\{(title|bpm|key|tags|beatstars_link)\}")

# Random unicode almost never contains a brace or an angle bracket, and almost
# never runs past a few dozen characters, yet those are what broke. So the
# text producers type is built from the pieces that did, mixed with anything.
_TRICKY = st.sampled_from([
    "{", "}", "{}", "{0}", "{title}", "{bpm}", "{key}", "{tags}", "{beatstars_link}", "{x!r}",
    "{title:>10}", "<", ">", "<b>", "%", "%s", "\\", "\x00", "\u202e", " ",
])
_TYPED = st.lists(st.one_of(_TRICKY, st.text(max_size=20)), max_size=12).map("".join)
_LONG = st.text(min_size=250, max_size=800)
_ANY_TEXT = st.one_of(_TYPED, _LONG)


def _meta(title="", tags=(), key=None, description=None) -> BeatMetadata:
    meta = BeatMetadata(title=title, tags=list(tags), bpm=None, music_key=key, price_cents=None)
    meta.description = description
    return meta


# --- #46: a brace in the description crashed the job after BeatStars published ---


@given(template=_ANY_TEXT.filter(bool), title=_ANY_TEXT, key=_TYPED, tags=st.lists(_TYPED),
       link=_TYPED)
def test_any_description_renders(template, title, key, tags, link):
    out = jobs._render_description(template, meta=_meta(title, tags, key), beatstars_url=link)
    assert isinstance(out, str)
    if not _PLACEHOLDER.search(template):
        assert out == template  # nothing the producer typed is reinterpreted


@given(title=_ANY_TEXT)
def test_placeholder_values_are_inserted_as_typed(title):
    # A title that itself looks like a placeholder or a format spec stays as typed.
    assert jobs._render_description("{title}", meta=_meta(title), beatstars_url=None) == title


# --- #41: YouTube refused the whole upload over < or > ---------------------------


@given(_ANY_TEXT)
def test_youtube_titles_are_safe_and_fit(title):
    out = youtube._title(title)
    assert not {"<", ">"} & set(out)
    assert len(out) <= limits.YOUTUBE_TITLE_MAX_CHARS


@given(st.lists(_ANY_TEXT))
def test_youtube_tags_are_safe_and_fit(tags):
    out = youtube._tags(tags)
    assert not any({"<", ">"} & set(t) for t in out)
    assert limits.youtube_tags_length(out) <= limits.YOUTUBE_TAGS_MAX_CHARS


@given(st.one_of(_TYPED, st.text(min_size=4000, max_size=6000)))
def test_youtube_descriptions_are_safe_and_fit(description):
    out = youtube._description(_meta(description=description))
    assert not {"<", ">"} & set(out)
    assert len(out.encode("utf-8")) <= limits.YOUTUBE_DESCRIPTION_MAX_BYTES


# --- #73: a title too long for the database failed after publishing ----------------


@given(title=_ANY_TEXT, filename=_ANY_TEXT.filter(bool), tags=st.lists(_ANY_TEXT, max_size=5),
       stored=st.booleans())
def test_an_accepted_upload_fits_the_database(title, filename, tags, stored):
    # Retry validates the stored payload with the lighter rules of its day
    # (stored=True); that path must still never accept what the DB can't hold.
    data = {"filename": filename, "size_bytes": 1, "targets": ["youtube"], "title": title, "tags": tags}
    try:
        payload = UploadCreate.model_validate(data, context={"stored": stored})
    except ValidationError:
        return
    assert len(payload.title or "") <= Beat.__table__.c.title.type.length
    assert len(payload.filename) <= UploadJob.__table__.c.filename.type.length


# --- #75: a null in a prefs update reset every saved pref --------------------------

_ANY_JSON = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=8),
                      st.lists(st.booleans(), max_size=2))
_SAVED = PrefsOut(theme="light", dev_notice_dismissed=True, welcome_seen=True, companion_enabled=False)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "data_dir", str(tmp_path))


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(changes=st.dictionaries(
    st.sampled_from(["theme", "dev_notice_dismissed", "welcome_seen", "companion_enabled"]), _ANY_JSON))
def test_a_prefs_update_never_loses_the_saved_prefs(data_dir, changes):
    # PATCH /api/prefs's path (start_with_windows aside: it touches Windows).
    local_state.write_prefs(_SAVED)
    try:
        update = PrefsUpdate.model_validate(changes)
    except ValidationError:
        assert local_state.read_prefs() == _SAVED  # refused: nothing changed
        return
    applied = update.model_dump(exclude_unset=True)
    local_state.update_prefs(**applied)
    assert local_state.read_prefs() == _SAVED.model_copy(update=applied)
