"""Signed OAuth `state` for every OAuth connector.

The state round-trips through the platform's consent screen and comes back to
`GET /platforms/{provider}/callback`, which has no session (the system browser
lands on it), so the signed token is the credential: it names the user and
the platform it was issued for, and expires. Connectors can carry extra values
in it (SoundCloud's PKCE verifier).
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

from jose import jwt as jose_jwt

from app.config import get_settings
from app.models.platform import PlatformProvider


def make_state(user_id: int, provider: PlatformProvider, **extra: str) -> str:
    settings = get_settings()
    payload = {
        **extra,
        "uid": user_id,
        "provider": provider.value,
        "nonce": secrets.token_urlsafe(16),
        "exp": datetime.now(UTC) + timedelta(seconds=settings.oauth_state_expire_seconds),
    }
    return jose_jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def read_state(state: str, provider: PlatformProvider) -> dict:
    """The state's claims. Raises if it's forged, expired, or was issued for a
    different platform (a YouTube state can't complete a SoundCloud connect)."""
    settings = get_settings()
    payload = jose_jwt.decode(state, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    if payload.get("provider") != provider.value:
        raise ValueError("OAuth state was issued for another platform")
    return payload
