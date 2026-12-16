"""Pytest fixtures.

Each test gets a fresh in-memory SQLite DB shared between every connection of
the *same* test (StaticPool) but isolated from other tests. We construct the
schema with `Base.metadata.create_all` rather than running Alembic — it's
faster and the migrations themselves should be tested separately.

The httpx AsyncClient uses ASGITransport so requests never hit the network.
"""
from __future__ import annotations

import asyncio
import asyncio.proactor_events
import asyncio.selector_events
import importlib
import socket
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.services import rate_limit

# Importing the models package registers every table on Base.metadata. Without
# this, create_all is a no-op on freshly-imported test runs.
importlib.import_module("app.models")


def _loopback(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode()
    return host in (None, "", "localhost", "::1") or str(host).startswith("127.")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests never reach a live platform (or anything else off this machine).
    Name lookups and connects to anything but loopback fail loudly."""
    real_getaddrinfo, real_connect = socket.getaddrinfo, socket.socket.connect

    def refuse(host):
        raise RuntimeError(
            f"A test tried to reach {host!r}. Tests never touch the network: mock it "
            "with httpx.MockTransport (see tests/test_beatstars_http.py)."
        )

    def getaddrinfo(host, *args, **kwargs):
        if not _loopback(host):
            refuse(host)
        return real_getaddrinfo(host, *args, **kwargs)

    def connect(self, address):
        if isinstance(address, tuple) and not _loopback(address[0]):
            refuse(address[0])
        return real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", connect)

    # asyncio skips the lookup for an IP address, and the Windows (proactor)
    # loop connects without socket.connect, so guard the loops' own connect.
    for loop_class in (
        asyncio.proactor_events.BaseProactorEventLoop,
        asyncio.selector_events.BaseSelectorEventLoop,
    ):
        real_sock_connect = loop_class.sock_connect

        async def sock_connect(self, sock, address, _real=real_sock_connect):
            if isinstance(address, tuple) and not _loopback(address[0]):
                refuse(address[0])
            return await _real(self, sock, address)

        monkeypatch.setattr(loop_class, "sock_connect", sock_connect)


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    """The auth limiters are module-level singletons shared by every test.
    Without resetting, running >5 registers in a row trips the per-minute cap
    and downstream tests get 429s. Wipe the in-memory hit dicts between tests.
    """
    for name in dir(rate_limit):
        obj = getattr(rate_limit, name)
        if isinstance(obj, rate_limit.RateLimiter):
            obj._hits.clear()
    yield


@pytest.fixture(autouse=True)
def reset_account_locks():
    """The per-account upload locks are module-level too, and each test runs
    on a new event loop; a lock used under an earlier one can't be reused."""
    from app.services import jobs

    jobs._account_locks.clear()
    yield


@pytest_asyncio.fixture
async def db_engine():
    """Per-test in-memory SQLite engine.

    StaticPool ensures every connection sees the same in-memory DB (without it,
    each new connection gets its own empty DB and create_all writes vanish).
    """
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine) -> AsyncGenerator[AsyncSession, None]:
    sessionmaker = async_sessionmaker(
        db_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with sessionmaker() as session:
        yield session


@pytest_asyncio.fixture
async def client(db_engine) -> AsyncGenerator[AsyncClient, None]:
    """An httpx AsyncClient wired to the FastAPI app with a clean DB."""
    sessionmaker = async_sessionmaker(
        db_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with sessionmaker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def valid_password() -> str:
    """A password that satisfies the server-side complexity policy."""
    return "Str0ng!Password"
