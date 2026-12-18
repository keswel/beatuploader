# Platform connectors: rules

One file per platform implementing `PlatformConnector` (`base.py`), plus an
entry in `registry.py`. How they fit into an upload: `ARCHITECTURE.md`,
"Platforms". The upload pipeline's own rules are in `../CLAUDE.md`.

## Every connector

- Override `is_configured()` when the platform needs operator credentials, so
  the UI shows "Coming soon" instead of a broken button. Only an explicit
  `false` counts: a missing flag must never hide a working platform.
- An OAuth platform signs its `state` with `_oauth_state.make_state` and
  points its redirect URI at `/api/platforms/<provider>/callback`. Don't add a
  per-platform callback: the shared route checks the state, calls
  `complete_authorize` and saves through `_upsert_connection`.
- Platform-connect `state` carries `uid` and `provider` and is accepted only
  for that provider. Hosted sign-in `state` carries `purpose=signin`. Don't
  mix them up in callbacks.
- **Never store a platform password.** Keep the session or tokens only,
  Fernet-encrypted (`PlatformOut` never exposes `*_encrypted` fields).
- A connector whose session refreshes or rotates must hand back
  `session_data` even when it fails (`exc.session_data`), and await
  `session_cb` with the new session **as soon as it rotates**, before the long
  part of the upload. A quit mid-upload runs no cleanup, so the end-of-upload
  hand-back alone would lose it.
- **Only a refused refresh token means "reconnect"** (raise
  `PlatformSessionExpired`, which flags the connection). A network error, 429
  or 5xx fails the upload and leaves the connection alone. Never make the
  producer reconnect over a blip.
- Report progress through `progress_cb(pct, detail)`. `jobs.py` throttles the
  writes.
- Title, tags and description limits come from `app/schemas/limits.py`
  (mirrored in `frontend/src/lib/limits.ts`; change both). Don't add a limit
  in a connector only.
  - `schemas/upload.py` enforces them up front: `UploadCreate` and the
    companion's `CompanionRunCreate` share the `BeatTitle`, `BeatTags` and
    `BeatDescription` types, and both check the description with its
    placeholders filled, keeping `BEATSTARS_LINK_RESERVE_CHARS` per
    `{beatstars_link}`.
  - Connectors still trim to the same rules as a fallback (`beatstars_tags`,
    the 60-character BeatStars title, YouTube's trims), for payloads stored
    before the schema checked them.
  - The draft (`/api/draft/meta`, `schemas/local_state.py`) must never be
    stricter than the form.
- **A new connector gets a fake in the sandbox** (`sandbox.py`): the registry
  swaps every connector, so it already does, but anything it adds to the
  contract (a new callback, a new outcome) must be added to the fake too, or
  `beatuploader --sandbox` stops matching the real pipeline.
- Tests use an httpx `MockTransport` (see `tests/test_beatstars_http.py`).
  **Never hit a live platform API in tests.**
- The repo is public. Docs and comments about an integration cover the rules
  and behaviour a contributor needs, never endpoint names or how a private
  API was worked out.

## YouTube (`youtube.py`)

- Uploads are created **private**.
- YouTube only accepts video. Without a supplied one the connector makes it
  (`services/video.py`): the cover art (or black) fitted into a 1920×1080
  still, over the master WAV, else the tagged MP3.
- Check the token, and renew it if expired, **before** making the video.
  Write refreshed tokens back.
- Only `invalid_grant` means reconnect. While the Google app is in Testing,
  refresh tokens expire after 7 days, so that happens weekly.
- **On a dropped connection, call `next_chunk` again** (bounded). The client
  re-raises it at once, and only its next call asks the session what YouTube
  has: failing instead loses a finished video, and Retry posts it twice.
- **Report the upload session through `meta.draft_cb` the moment YouTube
  creates it** (`_SessionWatch`), Fernet-encrypted with the file size; never
  log the link. On a retry with `meta.draft_id`, ask that session first,
  before making the video: finished → return that video; unfinished or
  refused (308, 4xx) → upload afresh (the remade video may not match the
  session's bytes, so never resume it); no answer (network, 429, 5xx) → fail
  and keep it, never risk a second video.
- YouTube rejects the whole upload over bad metadata: swap `<`/`>` for
  `‹`/`›` (`limits.youtube_safe`) in the title, description and tags.
- The description is the producer's **YouTube** description; it's filled in by
  the job, not here.
- Connecting needs a Google client of type **Desktop app** (any loopback
  port). Google blocks OAuth in embedded webviews, so
  `POST /platforms/youtube/connect` opens the system browser and returns
  `external: true`, and the page polls `GET /platforms` until `connected_at`
  changes.

## BeatStars (`_beatstars_http.py`; `beatstars.py` is the Playwright fallback)

The HTTP connector is the default and the only one in the desktop build
(Playwright is excluded from it). The Playwright path sits behind
`BEATSTARS_USE_HTTP=false`. Don't regress these:

- **The refresh token rotates on every refresh.** Hand the session back on
  failure and through `session_cb` (above); losing one costs a reconnect.
- **One upload per account at a time** (`jobs._account_locks`). Two at once
  would both refresh, and the second, with the spent token, fails.
- A 400/401 from the token endpoint raises `BeatStarsSessionExpired`; a
  network error, 429 or 5xx raises `BeatStarsUnreachable` (fails the target,
  keeps the connection).
- **BeatStars' own error text goes to the log, never to the producer.** Raise
  `BeatStarsApiError` only with a message we wrote that says what to do
  (`_REFUSED`, `_UNAVAILABLE`, ...): the API and the upload list show it as
  is. Its wording is BeatStars' and can change or leak internals.
- **Renew the token before each phase** (`_fresh_token`): before each file,
  before attaching, before saving. Before the processing wait it must stay
  valid for the whole wait.
- **Connecting can need an SMS code**, relayed through `SmsHandler` and
  `POST /platforms/beatstars/sms`. A wrong code answers
  `{"status": "wrong_code", "tries_left": n}` (3 tries per SMS). BeatStars
  caps codes per account per day; hitting the cap shows "try tomorrow".
  **Test connecting sparingly.**
- **Wait until each uploaded file is processed before attaching it**, or the
  track saves with an empty file and publishing fails.
- **A genre is required to publish.** Use the producer's pick if it matches a
  BeatStars genre, else the account's saved default, else fail with a clear
  message. Never guess.
- **The release date uses BeatStars' clock**, never the PC's (a fast PC
  clock schedules the track in the future).
- **Never send the Basic license**; it's the account default. Send the
  explicit enabled set (`pick_licenses`).
- **Report the draft id through `meta.draft_cb` before any file goes up**, and
  finish `meta.draft_id` when it's set (a retry), instead of making a new
  track. If BeatStars refuses a reused draft, fail with "check your BeatStars
  studio" rather than making a second one.

## SoundCloud (`soundcloud.py`)

Built but not live: it needs app credentials (an Artist Pro account) and
hasn't been checked against the live API.

---

Keep this file current: when a change adds a rule here or makes one wrong,
edit it in the same change. One imperative bullet with its reason, in the
style above; change or delete the old line rather than adding another.
