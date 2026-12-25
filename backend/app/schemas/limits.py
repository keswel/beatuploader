"""What YouTube and BeatStars accept for a beat's title, tags and description,
and our own limits on fields that more than one schema has.

The one place these rules live: the upload schema rejects what a platform
would refuse or cut, so the producer finds out before uploading, and the
connectors apply the same rules as a last line of defence. The frontend
mirrors them by hand in `frontend/src/lib/limits.ts`; change both together.
"""

import re

# YouTube rejects the whole upload (HTTP 400) past any of these.
YOUTUBE_TITLE_MAX_CHARS = 100
YOUTUBE_DESCRIPTION_MAX_BYTES = 5000  # bytes of UTF-8, not characters
YOUTUBE_TAGS_MAX_CHARS = 500  # all tags together, see youtube_tags_length

BEATSTARS_TITLE_MAX_CHARS = 60
BEATSTARS_MAX_TAGS = 3
BEATSTARS_TAG_MIN_CHARS = 2
BEATSTARS_TAG_MAX_CHARS = 25

# One title goes to every platform, so it has to fit the strictest.
TITLE_MAX_CHARS = min(YOUTUBE_TITLE_MAX_CHARS, BEATSTARS_TITLE_MAX_CHARS)

# Room kept in the YouTube description for each {beatstars_link}, which is
# only known once BeatStars has published. A track URL is the site plus a
# slug of the (60-character) title, so this is comfortably enough.
BEATSTARS_LINK_RESERVE_CHARS = 128

# Ours, not a platform's.
BPM_MIN = 20
BPM_MAX = 400
KEY_MAX_CHARS = 16
GENRE_MAX_CHARS = 64
PROJECT_MAX_CHARS = 255  # an FL project's name
NAME_MAX_CHARS = 64  # what friends see you as
NOTE_MAX_CHARS = 500  # on a shared version
# Fields saved or rendered as typed: looser than the upload's rules, so a
# draft that breaks one can still be saved and fixed.
TITLE_INPUT_MAX_CHARS = 200
TAGS_INPUT_MAX_CHARS = 2000

_PLACEHOLDER = re.compile(r"\{(title|bpm|key|tags|beatstars_link)\}")


def fill_placeholders(text: str, values: dict[str, str]) -> str:
    """The YouTube description with {title} {bpm} {key} {tags} and
    {beatstars_link} filled in from `values`.

    Only the exact known placeholders are replaced. str.format would raise on
    text producers really write (a lone "}", "{}", "{0}") and mangle anything
    that looks like a format spec.
    """
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], text)


def youtube_safe(text: str) -> str:
    """Swap the angle brackets YouTube refuses in titles, descriptions and tags
    for look-alikes, so ">midnight<" still reads the same on the video."""
    return text.replace("<", "‹").replace(">", "›")


def youtube_tag_cost(tag: str, *, first: bool) -> int:
    """What one tag counts toward YouTube's total: its length, the quotes
    YouTube puts around a tag with a space, and the comma before it."""
    return len(tag) + (2 if " " in tag else 0) + (0 if first else 1)


def youtube_tags_length(tags: list[str]) -> int:
    """All the tags as YouTube counts them against YOUTUBE_TAGS_MAX_CHARS."""
    cleaned = [t for t in (youtube_safe(raw).strip() for raw in tags) if t]
    return sum(youtube_tag_cost(t, first=i == 0) for i, t in enumerate(cleaned))


def youtube_description_bytes(text: str) -> int:
    return len(youtube_safe(text).encode("utf-8"))


def beatstars_tags(tags: list[str]) -> list[str]:
    """The tags BeatStars gets: the first 3 that are 2-25 characters."""
    cleaned = [t.strip() for t in tags if t]
    fits = [t for t in cleaned if BEATSTARS_TAG_MIN_CHARS <= len(t) <= BEATSTARS_TAG_MAX_CHARS]
    return fits[:BEATSTARS_MAX_TAGS]
