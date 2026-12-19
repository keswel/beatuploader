"""In-memory sliding-window rate limiter.

The counts live in one process. With several workers or instances each one
enforces the limit on its own; that needs a shared (e.g. Redis) limiter.

Each key's deque holds at most `max_requests` timestamps. Unused keys are
never pruned, so under sustained abuse the dict grows with unique IPs; at
that point the fix is a WAF in front, not this limiter.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque

from fastapi import HTTPException, Request, status

from app.config import get_settings


class RateLimiter:
    def __init__(self, *, max_requests: int, window_seconds: float, name: str):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.name = name
        self._hits: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> bool:
        """Return True if the request is allowed, False if rate-limited."""
        async with self._lock:
            now = time.monotonic()
            cutoff = now - self.window_seconds
            hits = self._hits.get(key)
            if hits is None:
                hits = deque()
                self._hits[key] = hits
            while hits and hits[0] < cutoff:
                hits.popleft()
            if len(hits) >= self.max_requests:
                return False
            hits.append(now)
            return True


def _client_ip(request: Request) -> str:
    """Best-effort client IP.

    Hosted, every request reaches the service through Render's own Cloudflare
    edge (our DNS records are DNS-only, so it isn't our Cloudflare proxy).
    Cloudflare sets CF-Connecting-IP to the connecting address and rejects a
    client-sent one. request.client can't be used there: uvicorn runs with
    --forwarded-allow-ips '*', so it holds the leftmost X-Forwarded-For entry,
    which the client chooses, and a new value per request would get a fresh
    quota every time.

    Local mode has no Cloudflare in front, so the header is ignored there.
    "anonymous" covers tests where request.client is None."""
    if not get_settings().local_mode:
        cf_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cf_ip:
            return cf_ip
    if request.client and request.client.host:
        return request.client.host
    return "anonymous"


def limit_dependency(limiter: RateLimiter):
    """Build a FastAPI dependency that enforces `limiter` per client IP."""

    async def _check(request: Request) -> None:
        key = _client_ip(request)
        if not await limiter.check(key):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    "Too many requests. Try again in a minute."
                ),
                headers={"Retry-After": str(int(limiter.window_seconds))},
            )

    return _check


# ─── Limiter instances ──────────────────────────────────────────────────────
# Honest users should never hit these; a brute-force attempt should. They
# allow a few mistyped passwords but block credential stuffing.

# Login is the highest-value brute-force target.
login_limiter = RateLimiter(max_requests=10, window_seconds=60, name="login")
register_limiter = RateLimiter(max_requests=5, window_seconds=60, name="register")
password_change_limiter = RateLimiter(
    max_requests=5, window_seconds=60, name="password_change"
)
# Unauthenticated and each call sends an email: tight, so we can't be used to
# email-bomb someone.
password_reset_request_limiter = RateLimiter(
    max_requests=3, window_seconds=300, name="password_reset_request"
)
# Looser: a user may need a few tries to get a new password past the
# complexity check.
password_reset_confirm_limiter = RateLimiter(
    max_requests=10, window_seconds=300, name="password_reset_confirm"
)
google_start_limiter = RateLimiter(
    max_requests=20, window_seconds=60, name="google_start"
)
# Each resend sends an email; tight, so we can't be used to mail-bomb one
# recipient.
email_verify_resend_limiter = RateLimiter(
    max_requests=3, window_seconds=300, name="email_verify_resend"
)
# The signed token is the credential, so guessing is hopeless; this just stops
# a script from making us check tokens all day.
email_verify_limiter = RateLimiter(max_requests=10, window_seconds=300, name="email_verify")
# OAuth consent screens send the browser back once per connect or sign-in;
# a few retries fit, a script replaying callbacks doesn't.
oauth_callback_limiter = RateLimiter(max_requests=20, window_seconds=60, name="oauth_callback")

# Download alerts must never use up the signup quota.
download_click_limiter = RateLimiter(max_requests=5, window_seconds=300, name="download_click")
# Early-release signup on the public landing page. Unauthenticated, but it
# only writes one row per address, so this just blunts scripted spam.
waitlist_limiter = RateLimiter(max_requests=5, window_seconds=300, name="waitlist")
# The landing page's signup count: one read per page view.
waitlist_count_limiter = RateLimiter(max_requests=60, window_seconds=60, name="waitlist_count")

# Desktop: the YouTube tester request is forwarded to the hosted waitlist, so
# a stuck button or a script on the machine can't hammer it.
youtube_access_limiter = RateLimiter(
    max_requests=5, window_seconds=300, name="youtube_access"
)

# BeatStars: each call logs in to BeatStars (in a real browser on the
# Playwright fallback) and may make it send an SMS code, which it caps per day.
beatstars_credentials_limiter = RateLimiter(
    max_requests=3, window_seconds=60, name="beatstars_credentials"
)
beatstars_sms_limiter = RateLimiter(
    max_requests=5, window_seconds=60, name="beatstars_sms"
)
