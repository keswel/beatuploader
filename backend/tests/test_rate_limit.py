"""Rate-limiter tests.

What we're checking:
- Hosted, the limiter keys off Cloudflare's CF-Connecting-IP, not
  request.client: uvicorn's --forwarded-allow-ips '*' fills request.client
  from the leftmost X-Forwarded-For entry, which the client controls.
- Without that header (and always in local mode) it keys off
  request.client.host, and two different IPs each get their own quota.
"""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.services.rate_limit import RateLimiter, limit_dependency


@pytest.mark.asyncio
async def test_limiter_isolates_per_ip() -> None:
    """Different request.client.host values each get their own quota."""
    limiter = RateLimiter(max_requests=2, window_seconds=60, name="test")

    app = FastAPI()

    @app.get("/", dependencies=[Depends(limit_dependency(limiter))])
    async def hit() -> dict:
        return {"ok": True}

    # ASGITransport.client controls request.client — simulates what uvicorn
    # would set behind --proxy-headers (the real client IP, not the proxy).
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("1.2.3.4", 0)),
        base_url="http://test",
    ) as c_alice:
        async with AsyncClient(
            transport=ASGITransport(app=app, client=("5.6.7.8", 0)),
            base_url="http://test",
        ) as c_bob:
            # Alice uses both her hits.
            assert (await c_alice.get("/")).status_code == 200
            assert (await c_alice.get("/")).status_code == 200
            # Third request — limited.
            assert (await c_alice.get("/")).status_code == 429

            # Bob is unaffected — his bucket is empty.
            assert (await c_bob.get("/")).status_code == 200
            assert (await c_bob.get("/")).status_code == 200
            assert (await c_bob.get("/")).status_code == 429


@pytest.mark.asyncio
async def test_limiter_uses_anonymous_when_client_missing() -> None:
    """If request.client is None (test setups without an explicit client tuple,
    or unusual ASGI setups), we fall back to a constant 'anonymous' bucket.
    Not great for production — that's why DEPLOY.md says run with --proxy-headers
    — but the limiter shouldn't crash.
    """
    limiter = RateLimiter(max_requests=1, window_seconds=60, name="anon-test")

    app = FastAPI()

    @app.get("/", dependencies=[Depends(limit_dependency(limiter))])
    async def hit() -> dict:
        return {"ok": True}

    # Default ASGITransport leaves request.client at None.
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/")).status_code == 200
        # All anonymous requests share one bucket — second hit is limited.
        assert (await client.get("/")).status_code == 429


@pytest.mark.asyncio
async def test_429_includes_retry_after_header() -> None:
    """Honest clients should back off using Retry-After."""
    limiter = RateLimiter(max_requests=1, window_seconds=60, name="retry-test")

    app = FastAPI()

    @app.get("/", dependencies=[Depends(limit_dependency(limiter))])
    async def hit() -> dict:
        return {"ok": True}

    async with AsyncClient(
        transport=ASGITransport(app=app, client=("9.9.9.9", 0)),
        base_url="http://test",
    ) as client:
        await client.get("/")
        res = await client.get("/")
        assert res.status_code == 429
        assert "retry-after" in {k.lower() for k in res.headers}


def _limited_app(limiter: RateLimiter) -> FastAPI:
    app = FastAPI()

    @app.get("/", dependencies=[Depends(limit_dependency(limiter))])
    async def hit() -> dict:
        return {"ok": True}

    return app


@pytest.mark.asyncio
async def test_spoofed_forwarded_for_shares_the_cloudflare_bucket(monkeypatch) -> None:
    """A client that sends a new X-Forwarded-For value on every request gets a
    new request.client each time from uvicorn, but Cloudflare's
    CF-Connecting-IP stays the same, so it can't escape the limit."""
    monkeypatch.setattr(get_settings(), "local_mode", False)
    app = _limited_app(RateLimiter(max_requests=2, window_seconds=60, name="cf"))

    codes = []
    for spoofed in ("1.1.1.1", "2.2.2.2", "3.3.3.3"):
        async with AsyncClient(
            transport=ASGITransport(app=app, client=(spoofed, 0)),
            base_url="http://test",
        ) as c:
            codes.append(
                (await c.get("/", headers={"CF-Connecting-IP": "9.9.9.9"})).status_code
            )
    assert codes == [200, 200, 429]


@pytest.mark.asyncio
async def test_cloudflare_ip_isolates_per_client(monkeypatch) -> None:
    """Behind one proxy address, distinct CF-Connecting-IP values are distinct
    clients with their own quota."""
    monkeypatch.setattr(get_settings(), "local_mode", False)
    app = _limited_app(RateLimiter(max_requests=1, window_seconds=60, name="cf-iso"))

    async with AsyncClient(
        transport=ASGITransport(app=app, client=("10.0.0.1", 0)),
        base_url="http://test",
    ) as c:
        assert (await c.get("/", headers={"CF-Connecting-IP": "1.2.3.4"})).status_code == 200
        assert (await c.get("/", headers={"CF-Connecting-IP": "1.2.3.4"})).status_code == 429
        assert (await c.get("/", headers={"CF-Connecting-IP": "5.6.7.8"})).status_code == 200


@pytest.mark.asyncio
async def test_local_mode_ignores_cloudflare_header(monkeypatch) -> None:
    """The desktop sidecar has no Cloudflare in front, so a CF-Connecting-IP
    header there is just something a caller made up."""
    monkeypatch.setattr(get_settings(), "local_mode", True)
    app = _limited_app(RateLimiter(max_requests=1, window_seconds=60, name="local"))

    async with AsyncClient(
        transport=ASGITransport(app=app, client=("127.0.0.1", 0)),
        base_url="http://test",
    ) as c:
        assert (await c.get("/", headers={"CF-Connecting-IP": "1.1.1.1"})).status_code == 200
        assert (await c.get("/", headers={"CF-Connecting-IP": "2.2.2.2"})).status_code == 429
