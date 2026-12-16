"""Handlers narrowed from `except Exception` still handle every input that can
reach them. If one of these fails, a case the catch-all used to absorb now
crashes: add the exception it raises, precisely."""

import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from jose import jwt as jose_jwt

from app import desktop, local_secrets
from app.config import _validate_secrets, get_settings
from app.security import encrypt_token
from app.services.platforms import _beatstars_http as bh
from tests.test_beatstars_http import _mp3_only


def _signed(**claims) -> str:
    s = get_settings()
    return jose_jwt.encode(claims, s.jwt_secret, algorithm=s.jwt_algorithm)


def _expired(**claims) -> str:
    return _signed(**claims, exp=datetime.now(UTC) - timedelta(minutes=1))


# --- OAuth states ----------------------------------------------------------------

PLATFORM_STATES = {
    "not a JWT": lambda: "not-a-signed-state",
    "expired": lambda: _expired(uid=1, provider="youtube"),
    "another platform's": lambda: _signed(uid=1, provider="soundcloud"),
    "no uid": lambda: _signed(provider="youtube"),
    "uid null": lambda: _signed(uid=None, provider="youtube"),
    "uid not a number": lambda: _signed(uid="abc", provider="youtube"),
}


@pytest.mark.parametrize("make", PLATFORM_STATES.values(), ids=PLATFORM_STATES.keys())
async def test_a_bad_platform_state_is_refused_not_a_crash(client, make):
    res = await client.get(
        "/api/platforms/youtube/callback", params={"code": "abc", "state": make()}
    )
    assert res.status_code == 302
    assert "detail=invalid_state" in res.headers["location"]


SIGNIN_STATES = {
    "not a JWT": lambda: "not-a-signed-state",
    "expired": lambda: _expired(purpose="signin"),
    "wrong purpose": lambda: _signed(purpose="connect"),
}


@pytest.mark.parametrize("make", SIGNIN_STATES.values(), ids=SIGNIN_STATES.keys())
async def test_a_bad_signin_state_is_refused_not_a_crash(client, make):
    res = await client.get("/api/auth/google/callback", params={"code": "abc", "state": make()})
    assert res.status_code == 302
    assert "detail=invalid_state" in res.headers["location"]


# --- Fernet keys ------------------------------------------------------------------


@pytest.mark.parametrize("key", ["", "short", "!!!not-base64!!!", "a" * 44])
def test_an_unusable_key_is_reported_not_a_crash(key):
    assert local_secrets._valid(key) is False
    settings = get_settings().model_copy(update={"token_encryption_key": key, "debug": False})
    with pytest.raises(RuntimeError, match="isn't a valid Fernet key"):
        _validate_secrets(settings)


def test_a_real_key_is_valid():
    assert local_secrets._valid(Fernet.generate_key().decode()) is True


# --- BeatStars ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "response",
    [httpx.Response(400, text="<html>Bad gateway</html>"), httpx.Response(400, content=b"")],
)
def test_a_non_json_error_body_has_no_hint(response):
    assert bh._extract_message(response) is None


@pytest.mark.parametrize(
    "stored",
    ["not-encrypted-at-all", encrypt_token("not json")],
    ids=["undecryptable", "not json"],
)
async def test_a_garbled_stored_session_asks_to_reconnect(tmp_path, stored):
    conn, tagged, meta = _mp3_only(tmp_path, genre="Trap")
    conn.session_data_encrypted = stored
    with pytest.raises(bh.BeatStarsSessionExpired):
        await bh.upload(conn, file_path=tagged, meta=meta)


# --- the desktop sidecar's lifeline ------------------------------------------------


class _Stdin:
    def __init__(self, read):
        self.read = read


def _closed(_n):
    raise ValueError("I/O operation on closed file")


def _broken(_n):
    raise OSError("broken pipe")


@pytest.mark.parametrize("read", [lambda _n: "", _closed, _broken], ids=["EOF", "closed", "broken"])
def test_the_sidecar_exits_however_its_stdin_ends(monkeypatch, read):
    exited = threading.Event()
    monkeypatch.setattr(desktop.sys, "stdin", _Stdin(read))
    monkeypatch.setattr(desktop.os, "_exit", lambda code: exited.set())
    # The read's own exception still ends the thread after the exit call.
    monkeypatch.setattr(threading, "excepthook", lambda args: None)

    desktop._exit_when_parent_dies()
    assert exited.wait(5), "the sidecar would outlive the shell"

