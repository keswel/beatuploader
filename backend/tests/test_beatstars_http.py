"""Tests for the httpx-based BeatStars connector.

The full upload flow is exercised end-to-end against an httpx MockTransport that
stands in for BeatStars' GraphQL + S3 endpoints — so we verify the orchestration
(create → upload → attach → save → publish), the contract/price mapping, and the
genre enum resolution without touching the network.
"""

from __future__ import annotations

import base64
import json
import time
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest

from app.security import decrypt_token, encrypt_token
from app.services.platforms import _beatstars_http as bh
from app.services.platforms.base import BeatMetadata


async def _noop_sleep(*_args, **_kwargs):
    """Stand-in for asyncio.sleep so retry-backoff doesn't slow tests."""
    return None

# ─────────────────────────────────────────────────────────────────────────────
# Pure helpers
# ─────────────────────────────────────────────────────────────────────────────


def test_content_type_and_bts_type():
    assert bh._content_type(Path("a.mp3")) == "audio/mpeg"
    assert bh._content_type(Path("a.wav")) == "audio/wav"
    assert bh._bts_type(Path("a.mp3")) == "AUDIO"
    assert bh._bts_type(Path("a.zip")) == "BINARY"
    assert bh._bts_type(Path("cover.jpg")) == "IMAGE"


def test_match_genre():
    menu = [
        {"key": "HIP_HOP", "value": "Hip Hop"},
        {"key": "ALTERNATIVE_RNB", "value": "Alternative R&B"},
        {"key": "TRAP", "value": "Trap"},
    ]
    assert bh._match_genre(menu, "hip hop") == "HIP_HOP"  # case-insensitive value match
    assert bh._match_genre(menu, "Trap") == "TRAP"
    assert bh._match_genre(menu, "HIP_HOP") == "HIP_HOP"  # enum-key fallback
    assert bh._match_genre(menu, "Polka") is None  # unknown → skip, never guess


def test_build_contracts_auto_prices_highest_tier_only(tmp_path):
    master = tmp_path / "beat.wav"
    tagged = tmp_path / "beat.mp3"
    stems = tmp_path / "beat.zip"
    for f in (master, tagged, stems):
        f.write_bytes(b"x")
    meta = BeatMetadata(
        title="t", tags=[], bpm=140, music_key=None, price_cents=5000,
        master_path=master, tagged_path=tagged, stems_path=stems,
        license_type="AUTO",
    )
    menu = [
        {"id": "C_PREM", "title": "Premium License", "defaultPrice": 34.99},
        {"id": "C_UNL", "title": "Unlimited License", "defaultPrice": 49.99},
        {"id": "C_EXC", "title": "Exclusive License", "defaultPrice": 129.99},
    ]
    contracts = bh._build_contracts("TK1", meta, menu)
    by_id = {c["contractId"]: c for c in contracts}
    # AUTO with WAV + stems enables Premium, Unlimited, Exclusive
    assert set(by_id) == {"C_PREM", "C_UNL", "C_EXC"}
    # User's $50 applies to the highest tier (Exclusive) only; others keep defaults
    assert by_id["C_EXC"]["price"] == 50.0
    assert by_id["C_PREM"]["price"] == 34.99
    assert by_id["C_UNL"]["price"] == 49.99
    assert all(c["enabled"] and c["itemId"] == "TK1" for c in contracts)


def test_build_contracts_mp3_only_is_empty(tmp_path):
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"x")
    meta = BeatMetadata(
        title="t", tags=[], bpm=None, music_key=None, price_cents=None,
        tagged_path=tagged, license_type="AUTO",
    )
    # MP3-only AUTO → Basic is account-default; send nothing.
    assert bh._build_contracts("TK1", meta, []) == []


# ─────────────────────────────────────────────────────────────────────────────
# Full upload flow against a mock transport
# ─────────────────────────────────────────────────────────────────────────────


def _fake_jwt(member_id: str = "MR123", ttl: int = 3600) -> str:
    def seg(d: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")

    payload = {"exp": int(time.time()) + ttl, "user_name": member_id}
    return f"{seg({'alg': 'RS256'})}.{seg(payload)}.sig"


class _FakeConn:
    # `password` is accepted for call-site compatibility but, like the real
    # app, never stored — connections carry only the session.
    def __init__(self, session: dict, password: str | None, label: str):
        self.session_data_encrypted = encrypt_token(json.dumps(session))
        self.access_token_encrypted = None
        self.account_label = label


_LOOKUP_KEYS = {
    "uploaderGetAudio": "audio",
    "uploaderGetImage": "image",
    "uploaderGetBinary": "binary",
}
_ATTACH_OPS = {"attachStream", "attachMainAudio", "attachStems", "trackFormAttachArtwork"}


def _make_handler(
    calls: list[str],
    captured: dict,
    *,
    process_after_polls: int = 1,
    pref_genres: tuple[str, ...] = ("HIP_HOP", "RNB"),
    server_date: str | None = None,
):
    # Like real BeatStars: a new asset looks up as null until its bytes have
    # been PUT and processed (here: `process_after_polls` lookups after the
    # PUT), and attaching an unprocessed asset fails.
    polls: dict[str, int] = {}
    uploaded: set[str] = set()
    processed: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "s3-accelerate.amazonaws.com" in url:
            assert request.method == "PUT"
            assert request.headers["content-length"] == str(len(request.read()))
            calls.append("S3_PUT")
            uploaded.add(request.url.params["assetid"])
            return httpx.Response(200)
        # GraphQL
        body = json.loads(request.content)
        op = body.get("operationName")
        calls.append(op)
        variables = body.get("variables", {})
        captured[op] = variables
        data: dict
        if op == "canCreateTrack":
            data = {"canCreateTrack": True}
        elif op == "AddTrack":
            data = {"addTrack": {"id": "TK1"}}
        elif op == "createAssetFile":
            name = variables["file"]["fileName"]
            aid = f"AID:{name}"
            polls[aid] = 0
            put_url = f"https://prod-bts-asset.s3-accelerate.amazonaws.com/x?assetid={aid}"
            data = {"create": {"id": aid, "file": {"assetId": aid, "type": "AUDIO", "url": put_url}}}
        elif op in _LOOKUP_KEYS:
            aid = variables["assetId"]
            asset = None
            if aid in uploaded:
                polls[aid] += 1
                if polls[aid] > process_after_polls:
                    processed.add(aid)
                    asset = {"file": {"assetId": aid, "size": 1234}}
            data = {"member": {"assets": {_LOOKUP_KEYS[op]: asset}}}
        elif op in _ATTACH_OPS and variables.get("assetId") not in processed:
            return httpx.Response(200, json={"errors": [
                {"message": "The audio file size 0 exceeds the maximum allowed."}
            ]})
        elif op == "attachStream":
            data = {"attachStreamFile": "Ok"}
        elif op == "attachMainAudio":
            data = {"attachMainAudioFile": "Ok"}
        elif op == "attachStems":
            data = {"attachStemsFile": "Ok"}
        elif op == "trackFormAttachArtwork":
            data = {"attachArtwork": "Ok"}
        elif op == "fetchTrackPreference":
            data = {"trackPreference": {"metadata": {
                "genres": [{"key": g, "value": g.title()} for g in pref_genres]
            }}}
        elif op == "GetMetadataProperties":
            data = {"metadataProperties": {"genres": [{"key": "TRAP", "value": "Trap"}]}}
        elif op == "GetTrackFormContracts":
            data = {"publishedContracts": {"content": [
                {"id": "C_PREM", "title": "Premium License", "defaultPrice": 34.99},
                {"id": "C_UNL", "title": "Unlimited License", "defaultPrice": 49.99},
            ], "totalElements": 2}}
        elif op == "SaveTrackForm":
            data = {"saveTrack": {"id": "TK1"}}
        elif op == "PublishTrackForm":
            data = {"publishTrack": {
                "id": "TK1", "status": "PUBLISHED",
                "url": "https://www.beatstars.com/beat/1",
                "shareUrl": "https://bsta.rs/x",
            }}
        else:
            return httpx.Response(200, json={"errors": [{"message": f"unexpected op {op}"}]})
        headers = {"date": server_date} if server_date else {}
        return httpx.Response(200, json={"data": data}, headers=headers)

    return handler


class _Mock:
    def __init__(self):
        self.calls: list[str] = []
        self.captured: dict = {}


@pytest.fixture
def mock_client(monkeypatch):
    mock = _Mock()
    transport = httpx.MockTransport(_make_handler(mock.calls, mock.captured))
    monkeypatch.setattr(
        bh, "_new_client", lambda: httpx.AsyncClient(transport=transport)
    )
    monkeypatch.setattr(bh, "_ASSET_POLL_INTERVAL_S", 0)
    return mock


async def test_upload_times_out_cleanly_if_asset_never_processes(tmp_path, monkeypatch):
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"audio-bytes")
    transport = httpx.MockTransport(
        _make_handler([], {}, process_after_polls=10**9)
    )
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    monkeypatch.setattr(bh, "_ASSET_POLL_INTERVAL_S", 0)
    monkeypatch.setattr(bh, "_ASSET_PROCESS_TIMEOUT_S", 0.05)
    session = {
        "access_token": _fake_jwt(), "refresh_token": "r",
        "expires_at": int(time.time()) + 3600, "member_id": "MR123",
    }
    meta = BeatMetadata(
        title="t", tags=[], bpm=None, music_key=None, price_cents=None, tagged_path=tagged
    )
    with pytest.raises(bh.BeatStarsApiError, match="still processing beat.mp3"):
        await bh.upload(_FakeConn(session, "pw", "keswel"), file_path=tagged, meta=meta)


async def test_full_upload_flow(tmp_path, mock_client):
    master = tmp_path / "beat.wav"
    tagged = tmp_path / "beat.mp3"
    artwork = tmp_path / "cover.jpg"
    for f in (tagged, artwork):
        f.write_bytes(b"audio-bytes")
    master.write_bytes(b"\0" * (3 * 1024 * 1024))  # several 1 MB chunks

    session = {
        "access_token": _fake_jwt(),
        "refresh_token": "r",
        "expires_at": int(time.time()) + 3600,
        "member_id": "MR123",
        "account_label": "keswel",
    }
    conn = _FakeConn(session, password="pw", label="keswel")

    seen: list[tuple[int, str | None]] = []
    meta = BeatMetadata(
        title="My Beat", tags=["trap", "dark"], bpm=140, music_key="C# min",
        price_cents=4000, master_path=master, tagged_path=tagged,
        artwork_path=artwork, license_type="AUTO", genre="Trap",
    )

    handle = await bh.upload(
        conn, file_path=tagged, meta=meta,
        progress_cb=lambda pct, detail=None: seen.append((pct, detail)),
    )

    assert handle.public_url == "https://www.beatstars.com/beat/1"
    assert handle.external_id == "TK1"
    # Session is returned (loaded fresh from the connection) so the job processor
    # can persist any rotated tokens back.
    assert handle.session_data is not None
    assert handle.session_data["member_id"] == "MR123"

    # The full sequence ran, in order, with the right attach calls
    calls = mock_client.calls
    assert calls.index("AddTrack") < calls.index("PublishTrackForm")
    assert "attachStream" in calls  # tagged mp3
    assert "attachMainAudio" in calls  # master wav
    assert "trackFormAttachArtwork" in calls
    assert "attachStems" not in calls  # none provided
    assert calls.count("S3_PUT") == 3  # mp3 + wav + jpg
    # Progress never goes backwards, climbs to 100, and moves *during* the
    # master's upload (bytes, not fixed steps).
    pcts = [p for p, _ in seen]
    assert pcts == sorted(pcts) and pcts[-1] == 100
    details = [d for _, d in seen if d]
    assert "Uploading master (3 MB)" in details
    assert "Waiting for BeatStars to process the files" in details
    during_master = pcts[
        next(i for i, (_, d) in enumerate(seen) if d == "Uploading master (3 MB)"):
        next(i for i, (_, d) in enumerate(seen) if d and d.startswith("Uploading artwork"))
    ]
    assert len(set(during_master)) > 2

    # Publish payload is shaped right: freeDownloadSettings present (off),
    # genre resolved to the enum, and AUTO licenses priced.
    pub = mock_client.captured["PublishTrackForm"]
    track = pub["track"]
    assert track["freeDownloadSettings"] == {"enabled": False}
    assert track["metadata"]["genres"] == ["TRAP"]
    assert track["metadata"]["keyNote"] == "C_SHARP_MINOR"
    assert {c["contractId"] for c in pub["contracts"]} == {"C_PREM", "C_UNL"}


async def test_mp3_only_attaches_one_asset_to_both_roles(tmp_path, mock_client):
    """No master WAV: the single MP3 is uploaded once and attached as both the
    stream preview and the main download."""
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"mp3")

    session = {
        "access_token": _fake_jwt(),
        "refresh_token": "r",
        "expires_at": int(time.time()) + 3600,
        "member_id": "MR123",
        "account_label": "keswel",
    }
    conn = _FakeConn(session, password="pw", label="keswel")
    meta = BeatMetadata(
        title="MP3 Only", tags=[], bpm=None, music_key=None, price_cents=None,
        tagged_path=tagged, license_type="AUTO",
    )

    await bh.upload(conn, file_path=tagged, meta=meta)

    # Only one file uploaded, but both stream + main attached to its asset
    assert mock_client.calls.count("S3_PUT") == 1
    assert mock_client.captured["attachStream"]["assetId"] == "AID:beat.mp3"
    assert mock_client.captured["attachMainAudio"]["assetId"] == "AID:beat.mp3"
    # MP3-only AUTO sends no explicit contracts (Basic is the account default)
    assert mock_client.captured["PublishTrackForm"]["contracts"] == []


async def test_login_password_grant(monkeypatch):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/auth/graphql") or "auth/graphql" in url:
            calls.append("identifierAvailable")
            return httpx.Response(200, json={"data": {"identifierAvailable": {
                "available": False, "profileDetails": {"username": "keswel"}}}})
        if "/auth/oauth/token" in url:
            calls.append("token")
            assert b"grant_type=password" in request.content
            return httpx.Response(200, json={
                "access_token": _fake_jwt("MR999"),
                "token_type": "bearer",
                "refresh_token": "refresh-xyz",
            })
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))

    session = await bh.login("keswel@example.com", "secret")
    assert session["member_id"] == "MR999"
    assert session["refresh_token"] == "refresh-xyz"
    assert session["account_label"] == "keswel"
    assert "token" in calls


async def test_login_survives_identifier_gateway_timeout(monkeypatch):
    """A GATEWAY_TIMEOUT on the optional identifierAvailable check must NOT block
    login — we fall through to the password grant."""
    monkeypatch.setattr(bh.asyncio, "sleep", _noop_sleep)  # skip retry backoff

    def handler(request: httpx.Request) -> httpx.Response:
        if "auth/graphql" in str(request.url):
            return httpx.Response(200, json={"errors": [{"message": "GATEWAY_TIMEOUT"}]})
        if "/auth/oauth/token" in str(request.url):
            return httpx.Response(200, json={
                "access_token": _fake_jwt("MR42"), "refresh_token": "r"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))

    session = await bh.login("real@example.com", "correct-pw")
    assert session["member_id"] == "MR42"  # login succeeded despite the timeout


async def test_password_grant_5xx_is_not_bad_credentials(monkeypatch):
    """A 5xx from the token endpoint must not be reported as 'wrong password'."""
    def handler(request: httpx.Request) -> httpx.Response:
        if "auth/graphql" in str(request.url):
            return httpx.Response(200, json={"data": {"identifierAvailable": {
                "available": False, "profileDetails": {"username": "x"}}}})
        return httpx.Response(503, text="upstream timeout")

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))

    with pytest.raises(bh.BeatStarsApiError, match="temporarily unavailable"):
        await bh.login("real@example.com", "correct-pw")


async def test_login_sms_2fa_flow(monkeypatch):
    """MFA-required first grant → handler relays the SMS code → second grant
    (with code) succeeds. The same client/cookie jar spans both calls."""
    from app.services.platforms.beatstars import SmsHandler

    detected: list = []
    verify_vars: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "auth/graphql" in url:
            op = json.loads(request.content).get("operationName")
            if op == "identifierAvailable":
                return httpx.Response(200, json={"data": {"identifierAvailable": {
                    "available": False, "profileDetails": {"username": "keswel"}}}})
            if op == "verifyMfa":
                verify_vars.update(json.loads(request.content)["variables"])
                # verifyMfa hands back a one-time code to finish the grant
                return httpx.Response(200, json={"data": {"verifyMfa": "OTC-xyz"}})
            return httpx.Response(200, json={"errors": [{"message": "unexpected op"}]})
        # token endpoint
        if b"code=" not in request.content:
            # First attempt → MFA required (SMS auto-sent)
            return httpx.Response(400, json={
                "code": "MFA_VERIFICATION_ACTION",
                "message": "We sent a code to your phone ending in 1234",
            })
        # Grant carrying the one-time code → issue tokens
        return httpx.Response(200, json={
            "access_token": _fake_jwt("MR777"), "refresh_token": "r2"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))

    sms = SmsHandler(
        on_detected=lambda hint: detected.append(hint),
        get_code=lambda: "4821",  # 4-digit SMS pin
    )
    session = await bh.login("real@example.com", "pw", sms_handler=sms)

    assert session["member_id"] == "MR777"  # completed via verifyMfa → grant
    assert detected == ["We sent a code to your phone ending in 1234"]  # hint relayed
    # verifyMfa keys off the RESOLVED username from identifierAvailable
    # (profileDetails.username = "keswel"), not the email used for the grant.
    assert verify_vars["verifyMfaRequest"] == {"identifier": "keswel", "pin": "4821"}


async def test_login_mfa_without_handler_is_clear_error(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if "auth/graphql" in str(request.url):
            return httpx.Response(200, json={"data": {"identifierAvailable": {
                "available": False, "profileDetails": {"username": "x"}}}})
        return httpx.Response(400, json={"code": "MFA_VERIFICATION_ACTION"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))

    with pytest.raises(bh.BeatStarsApiError, match="SMS verification code"):
        await bh.login("real@example.com", "pw")  # no handler


async def test_login_no_account(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if "auth/graphql" in str(request.url):
            return httpx.Response(200, json={"data": {"identifierAvailable": {
                "available": True, "profileDetails": None}}})
        return httpx.Response(200, json={"access_token": _fake_jwt()})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))

    with pytest.raises(bh.BeatStarsApiError, match="No BeatStars account"):
        await bh.login("ghost@example.com", "secret")


def _mock_with(monkeypatch, **handler_kwargs) -> _Mock:
    mock = _Mock()
    transport = httpx.MockTransport(_make_handler(mock.calls, mock.captured, **handler_kwargs))
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    monkeypatch.setattr(bh, "_ASSET_POLL_INTERVAL_S", 0)
    return mock


def _mp3_only(tmp_path, genre=None):
    tagged = tmp_path / "beat.mp3"
    tagged.write_bytes(b"audio-bytes")
    session = {
        "access_token": _fake_jwt(), "refresh_token": "r",
        "expires_at": int(time.time()) + 3600, "member_id": "MR123",
    }
    meta = BeatMetadata(
        title="t", tags=[], bpm=None, music_key=None, price_cents=None,
        tagged_path=tagged, genre=genre,
    )
    return _FakeConn(session, "pw", "keswel"), tagged, meta


async def test_no_genre_falls_back_to_account_default_genres(tmp_path, monkeypatch):
    # BeatStars rejects a publish with no genre ("There are errors in your
    # request."), so a blank genre uses the account's saved defaults.
    mock = _mock_with(monkeypatch, pref_genres=("ALTERNATIVE_HIP_HOP", "HIP_HOP"))
    conn, tagged, meta = _mp3_only(tmp_path)
    await bh.upload(conn, file_path=tagged, meta=meta)
    sent = mock.captured["PublishTrackForm"]["track"]["metadata"]["genres"]
    assert sent == ["ALTERNATIVE_HIP_HOP", "HIP_HOP"]


async def test_unmatched_genre_falls_back_to_account_defaults(tmp_path, monkeypatch):
    mock = _mock_with(monkeypatch, pref_genres=("RNB",))
    conn, tagged, meta = _mp3_only(tmp_path, genre="Polka Trap")
    await bh.upload(conn, file_path=tagged, meta=meta)
    assert mock.captured["PublishTrackForm"]["track"]["metadata"]["genres"] == ["RNB"]


async def test_no_genre_anywhere_fails_before_uploading(tmp_path, monkeypatch):
    mock = _mock_with(monkeypatch, pref_genres=())
    conn, tagged, meta = _mp3_only(tmp_path)
    with pytest.raises(bh.BeatStarsApiError, match="requires a genre"):
        await bh.upload(conn, file_path=tagged, meta=meta)
    assert "AddTrack" not in mock.calls and "S3_PUT" not in mock.calls


async def test_release_date_uses_beatstars_clock_not_local(tmp_path, monkeypatch):
    # A PC clock running hours fast must not schedule the release in the
    # future — releaseDate follows the server's Date header.
    monkeypatch.setattr(bh, "_clock_skew", bh.timedelta(0))
    server_now = bh.datetime.now(bh.UTC) - bh.timedelta(hours=5)
    mock = _mock_with(monkeypatch, server_date=format_datetime(server_now, usegmt=True))
    conn, tagged, meta = _mp3_only(tmp_path, genre="Trap")
    await bh.upload(conn, file_path=tagged, meta=meta)
    sent = bh.datetime.fromisoformat(
        mock.captured["PublishTrackForm"]["track"]["releaseDate"].replace("Z", "+00:00")
    )
    assert abs((sent - server_now).total_seconds()) < 10


async def test_connect_discards_the_password(monkeypatch):
    async def fake_login(username, password, *, sms_handler=None):
        return {"access_token": _fake_jwt(), "refresh_token": "r", "account_label": "keswel"}

    monkeypatch.setattr(bh, "login", fake_login)
    session_enc, label = await bh.connect_with_credentials(
        username="keswel@example.com", password="hunter2"
    )
    assert "hunter2" not in decrypt_token(session_enc)
    assert label == "keswel"


async def test_dead_refresh_token_asks_to_reconnect(monkeypatch):
    """No stored password to fall back on: a dead session must surface as
    PlatformSessionExpired (so the job runner flags the connection), and must
    never attempt a password grant."""
    from app.services.platforms.base import PlatformSessionExpired

    grants: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "/auth/oauth/token" in str(request.url):
            grants.append(request.content)
            return httpx.Response(401, json={"error": "invalid_grant"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    expired = {
        "access_token": _fake_jwt(ttl=-10), "refresh_token": "dead",
        "expires_at": int(time.time()) - 10, "member_id": "MR123",
        "account_label": "keswel",
    }
    tagged = Path(__file__)  # any existing file; we fail before uploading
    meta = BeatMetadata(title="t", tags=[], bpm=None, music_key=None, price_cents=None,
                        tagged_path=tagged, genre="Trap")

    with pytest.raises(PlatformSessionExpired, match="Reconnect BeatStars"):
        await bh.upload(_FakeConn(expired, None, "keswel"), file_path=tagged, meta=meta)
    assert grants and all(b"grant_type=refresh_token" in g for g in grants)


async def test_failed_upload_still_returns_rotated_session(tmp_path, monkeypatch):
    """BeatStars rotates the refresh token on every refresh. If an upload
    refreshes and then fails, the new session must ride along on the error so
    the job runner persists it — otherwise the user is forced to reconnect."""
    inner = _make_handler([], {}, pref_genres=())  # no genre anywhere → fails after refresh

    def handler(request: httpx.Request) -> httpx.Response:
        if "/auth/oauth/token" in str(request.url):
            return httpx.Response(200, json={
                "access_token": _fake_jwt(), "refresh_token": "rotated-refresh"})
        return inner(request)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    expired = {
        "access_token": _fake_jwt(ttl=-10), "refresh_token": "old-refresh",
        "expires_at": 0, "member_id": "MR123", "account_label": "keswel",
    }
    conn, tagged, meta = _mp3_only(tmp_path)
    conn.session_data_encrypted = encrypt_token(json.dumps(expired))

    with pytest.raises(bh.BeatStarsApiError, match="requires a genre") as info:
        await bh.upload(conn, file_path=tagged, meta=meta)
    assert info.value.session_data["refresh_token"] == "rotated-refresh"


# ─── #55: a retry finishes the earlier attempt's draft, never a new track ────


def _client_with(monkeypatch, handler) -> None:
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    monkeypatch.setattr(bh, "_ASSET_POLL_INTERVAL_S", 0)


async def test_a_new_draft_is_reported_before_any_file_goes_up(tmp_path, mock_client):
    conn, tagged, meta = _mp3_only(tmp_path, genre="Trap")
    reported: list[tuple[str, int]] = []

    async def draft_cb(track_id: str) -> None:
        reported.append((track_id, mock_client.calls.count("S3_PUT")))

    meta.draft_cb = draft_cb
    await bh.upload(conn, file_path=tagged, meta=meta)
    assert reported == [("TK1", 0)]


async def test_a_retry_reuses_the_draft_instead_of_adding_a_track(tmp_path, mock_client):
    conn, tagged, meta = _mp3_only(tmp_path, genre="Trap")
    meta.draft_id = "TK7"

    await bh.upload(conn, file_path=tagged, meta=meta)

    assert "AddTrack" not in mock_client.calls
    assert mock_client.captured["attachStream"]["id"] == "TK7"
    assert mock_client.captured["PublishTrackForm"]["id"] == "TK7"


async def test_a_refused_draft_says_to_check_beatstars(tmp_path, monkeypatch, caplog):
    inner = _make_handler([], {})

    def handler(request: httpx.Request) -> httpx.Response:
        if "s3-accelerate" not in str(request.url):
            if json.loads(request.content).get("operationName") == "SaveTrackForm":
                return httpx.Response(200, json={"errors": [{"message": "Track not editable"}]})
        return inner(request)

    _client_with(monkeypatch, handler)
    conn, tagged, meta = _mp3_only(tmp_path, genre="Trap")
    meta.draft_id = "TK7"
    with pytest.raises(bh.BeatStarsApiError, match="^BeatStars refused this retry.*may already be published") as err:
        await bh.upload(conn, file_path=tagged, meta=meta)
    assert "Track not editable" not in str(err.value)
    assert "didn't go through" not in str(err.value)
    assert "Track not editable" in caplog.text


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"errors": [{"message": "CANARY-beatstars-said-this"}]}),
        httpx.Response(418, text="CANARY-beatstars-said-this"),
    ],
)
async def test_beatstars_own_error_text_goes_to_the_log_not_the_producer(response, caplog):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: response))
    with pytest.raises(bh.BeatStarsApiError) as err:
        await bh._graphql(client, "tok", bh.STUDIO_GRAPHQL, "SomeOp", "query", {})
    assert "CANARY" not in str(err.value) and "SomeOp" not in str(err.value)
    assert str(err.value) == bh._REFUSED
    assert "CANARY-beatstars-said-this" in caplog.text


async def test_an_unreachable_beatstars_isnt_blamed_on_the_draft(tmp_path, monkeypatch):
    inner = _make_handler([], {})

    def handler(request: httpx.Request) -> httpx.Response:
        if "s3-accelerate" not in str(request.url):
            if json.loads(request.content).get("operationName") == "PublishTrackForm":
                raise httpx.ConnectError("offline")
        return inner(request)

    _client_with(monkeypatch, handler)
    conn, tagged, meta = _mp3_only(tmp_path, genre="Trap")
    meta.draft_id = "TK7"
    with pytest.raises(bh.BeatStarsUnreachable, match="Lost contact with BeatStars"):
        await bh.upload(conn, file_path=tagged, meta=meta)


# ─── #51: only a refused refresh token asks for a reconnect ──────────────────


def _expired_session() -> dict:
    return {
        "access_token": _fake_jwt(ttl=-10), "refresh_token": "r-old",
        "expires_at": int(time.time()) - 10, "member_id": "MR123",
    }


@pytest.mark.parametrize("answer", [503, 504, 429, "offline"])
async def test_a_refresh_blip_isnt_an_expired_sign_in(monkeypatch, answer):
    from app.services.platforms.base import PlatformSessionExpired

    def handler(request: httpx.Request) -> httpx.Response:
        if answer == "offline":
            raise httpx.ConnectError("no network")
        return httpx.Response(answer)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(bh.BeatStarsUnreachable) as err:
            await bh._ensure_token(client, _expired_session())
    assert not isinstance(err.value, PlatformSessionExpired)


@pytest.mark.parametrize("status", [400, 401])
async def test_a_refused_refresh_token_is_an_expired_sign_in(status):
    transport = httpx.MockTransport(lambda r: httpx.Response(status, json={"error": "invalid_grant"}))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(bh.BeatStarsSessionExpired):
            await bh._ensure_token(client, _expired_session())


# ─── #56: a long upload renews the token instead of failing late ─────────────


async def test_a_token_too_short_for_the_wait_is_renewed_before_it(tmp_path, monkeypatch):
    fresh = _fake_jwt(ttl=3600)
    inner = _make_handler([], {})
    auth_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if "/auth/oauth/token" in str(request.url):
            return httpx.Response(200, json={"access_token": fresh, "refresh_token": "r-new"})
        if "s3-accelerate" not in str(request.url):
            op = json.loads(request.content).get("operationName")
            auth_headers[op] = request.headers.get("authorization", "")
        return inner(request)

    _client_with(monkeypatch, handler)
    conn, tagged, meta = _mp3_only(tmp_path, genre="Trap")
    # Valid now, but not through a processing wait of up to five minutes.
    short = {
        "access_token": _fake_jwt(ttl=200), "refresh_token": "r-old",
        "expires_at": int(time.time()) + 200, "member_id": "MR123",
    }
    conn = _FakeConn(short, None, "k")
    saved: list[dict] = []

    async def session_cb(session: dict) -> None:
        saved.append(dict(session))

    await bh.upload(conn, file_path=tagged, meta=meta, session_cb=session_cb)

    assert auth_headers["AddTrack"] != f"Bearer {fresh}"  # started on the old one
    assert auth_headers["PublishTrackForm"] == f"Bearer {fresh}"
    assert saved and saved[-1]["refresh_token"] == "r-new"  # rotation saved at once


# ─── #57: a mistyped SMS code can be typed again ─────────────────────────────


async def test_a_wrong_sms_code_can_be_retyped(monkeypatch):
    from app.services.platforms.beatstars import SmsHandler

    def handler(request: httpx.Request) -> httpx.Response:
        if "auth/graphql" in str(request.url):
            body = json.loads(request.content)
            op = body.get("operationName")
            if op == "identifierAvailable":
                return httpx.Response(200, json={"data": {"identifierAvailable": {
                    "available": False, "profileDetails": {"username": "keswel"}}}})
            if op == "verifyMfa":
                pin = body["variables"]["verifyMfaRequest"]["pin"]
                if pin != "4821":
                    return httpx.Response(200, json={"errors": [{"message": "Invalid pin"}]})
                return httpx.Response(200, json={"data": {"verifyMfa": "OTC-xyz"}})
        if b"code=" not in request.content:
            return httpx.Response(400, json={"code": "MFA_VERIFICATION_ACTION", "message": "Sent"})
        return httpx.Response(200, json={"access_token": _fake_jwt("MR777"), "refresh_token": "r2"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    codes = iter(["1234", "4821"])
    rejected: list[int] = []
    sms = SmsHandler(
        on_detected=lambda hint: None, get_code=lambda: next(codes), on_rejected=rejected.append,
    )

    session = await bh.login("real@example.com", "pw", sms_handler=sms)
    assert session["member_id"] == "MR777"
    assert rejected == [2]


async def test_sms_tries_run_out(monkeypatch):
    from app.services.platforms.beatstars import SmsHandler

    def handler(request: httpx.Request) -> httpx.Response:
        if "auth/graphql" in str(request.url):
            if json.loads(request.content).get("operationName") == "verifyMfa":
                return httpx.Response(200, json={"errors": [{"message": "Invalid pin"}]})
            return httpx.Response(200, json={"data": {"identifierAvailable": {"available": False}}})
        return httpx.Response(400, json={"code": "MFA_VERIFICATION_ACTION", "message": "Sent"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(bh, "_new_client", lambda: httpx.AsyncClient(transport=transport))
    rejected: list[int] = []
    sms = SmsHandler(on_detected=lambda hint: None, get_code=lambda: "0000",
                     on_rejected=rejected.append)

    with pytest.raises(bh.BeatStarsApiError, match="didn't accept that code"):
        await bh.login("real@example.com", "pw", sms_handler=sms)
    assert rejected == [2, 1]


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_a_server_error_or_rate_limit_says_try_again_not_refused(status):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status)))
    with pytest.raises(bh.BeatStarsUnreachable) as err:
        await bh._graphql(client, "tok", bh.STUDIO_GRAPHQL, "SomeOp", "mutation", {})
    assert str(err.value) == bh._UNAVAILABLE
