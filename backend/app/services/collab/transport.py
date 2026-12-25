"""How two PCs talk: one asks, the other answers with a JSON header and,
for a file, its bytes. The peer's id is proven by the connection itself."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.collab.records import peer_id

CHUNK = 256 * 1024
# A sync carries only records the other side lacks; this fits thousands.
MAX_MESSAGE = 16 * 1024 * 1024


class PeerUnreachable(Exception):
    """The friend is offline, or the connection dropped."""


@dataclass
class Answer:
    header: dict
    # For a file: what to send, from where.
    file: Path | None = None
    offset: int = 0


# (peer id, request) -> answer
Handler = Callable[[str, dict], Awaitable[Answer]]


class Link(Protocol):
    async def ask(self, request: dict) -> dict: ...

    def fetch(self, request: dict) -> AsyncIterator[bytes]:
        """The bytes of a file. Raises FileNotFoundError if the friend
        doesn't have it."""


class Transport(Protocol):
    async def start(self, secret_key: bytes, handler: Handler) -> None:
        """Raises PeerUnreachable if this PC can't connect at all."""

    async def stop(self) -> None: ...

    def connect(self, peer: str) -> AbstractAsyncContextManager[Link]: ...


async def file_chunks(path: Path, offset: int) -> AsyncIterator[bytes]:
    with await asyncio.to_thread(path.open, "rb") as f:
        f.seek(offset)
        while chunk := await asyncio.to_thread(f.read, CHUNK):
            yield chunk


class LocalNetwork:
    """PCs in one process, for tests and the sandbox: nothing leaves it."""

    def __init__(self) -> None:
        self.handlers: dict[str, Handler] = {}

    def transport(self) -> LocalTransport:
        return LocalTransport(self)


class LocalTransport:
    def __init__(self, network: LocalNetwork) -> None:
        self._network = network
        self._id = ""

    async def start(self, secret_key: bytes, handler: Handler) -> None:
        self._id = peer_id(Ed25519PrivateKey.from_private_bytes(secret_key))
        self._network.handlers[self._id] = handler

    async def stop(self) -> None:
        self._network.handlers.pop(self._id, None)

    @asynccontextmanager
    async def connect(self, peer: str) -> AsyncIterator[Link]:
        if peer not in self._network.handlers:
            raise PeerUnreachable
        yield _LocalLink(self._network, self._id, peer)


class _LocalLink:
    def __init__(self, network: LocalNetwork, me: str, peer: str) -> None:
        self._network, self._me, self._peer = network, me, peer

    async def _answer(self, request: dict) -> Answer:
        handler = self._network.handlers.get(self._peer)
        if handler is None:
            raise PeerUnreachable
        # Through JSON, as the real one does.
        return await handler(self._me, json.loads(json.dumps(request)))

    async def ask(self, request: dict) -> dict:
        return json.loads(json.dumps((await self._answer(request)).header))

    async def fetch(self, request: dict) -> AsyncIterator[bytes]:
        answer = await self._answer(request)
        if answer.file is None:
            raise FileNotFoundError
        async for chunk in file_chunks(answer.file, answer.offset):
            yield chunk
