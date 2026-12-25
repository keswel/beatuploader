"""Friends' PCs over the internet, with iroh (https://iroh.computer).

A connection is end-to-end encrypted and authenticated by the friend's public
key. iroh's public relays introduce the two PCs, which then connect directly;
when their networks don't allow that, the encrypted traffic goes through the
relay instead."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import iroh
from sqlalchemy.exc import SQLAlchemyError

from app.services.collab.transport import (
    CHUNK,
    MAX_MESSAGE,
    Answer,
    Handler,
    PeerUnreachable,
    file_chunks,
)

log = logging.getLogger(__name__)

ALPN = b"beatuploader/collab/1"
CONNECT_TIMEOUT = 20
# Longest wait for the other PC's next bytes.
STALL_TIMEOUT = 30
MAX_INCOMING = 32


class IrohTransport:
    def __init__(self) -> None:
        self._endpoint: iroh.Endpoint | None = None
        self._accepting: asyncio.Task | None = None
        self._incoming: set[asyncio.Task] = set()

    async def start(self, secret_key: bytes, handler: Handler) -> None:
        options = iroh.EndpointOptions(preset=iroh.preset_n0(), secret_key=secret_key, alpns=[ALPN])
        try:
            self._endpoint = await iroh.Endpoint.bind(options)
        except iroh.IrohError as exc:
            raise PeerUnreachable from exc
        self._accepting = asyncio.create_task(self._accept(self._endpoint, handler))

    async def stop(self) -> None:
        endpoint, self._endpoint = self._endpoint, None
        if endpoint is None:
            return
        tasks = [self._accepting, *self._incoming]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await endpoint.close()

    async def _accept(self, endpoint: iroh.Endpoint, handler: Handler) -> None:
        while (incoming := await endpoint.accept_next()) is not None:
            if len(self._incoming) >= MAX_INCOMING:
                await incoming.refuse()
                continue
            task = asyncio.create_task(self._serve(incoming, handler))
            self._incoming.add(task)
            task.add_done_callback(self._incoming.discard)

    async def _serve(self, incoming: iroh.Incoming, handler: Handler) -> None:
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                connection = await (await incoming.accept()).connect()
            peer = str(connection.remote_id())
            while True:
                async with asyncio.timeout(STALL_TIMEOUT):
                    stream = await connection.accept_bi()
                    request = json.loads(await stream.recv().read_to_end(MAX_MESSAGE))
                if not isinstance(request, dict):
                    return
                await _reply(stream.send(), await handler(peer, request))
        except (iroh.IrohError, TimeoutError, OSError, ValueError) as exc:
            # The usual end: the friend's PC closed the connection.
            log.debug("Friend connection ended: %s", type(exc).__name__)
        except SQLAlchemyError:
            log.exception("Couldn't answer a friend")

    @asynccontextmanager
    async def connect(self, peer: str) -> AsyncIterator[_IrohLink]:
        if self._endpoint is None:
            raise PeerUnreachable
        try:
            address = iroh.EndpointAddr(iroh.EndpointId.from_string(peer), None, [])
            async with asyncio.timeout(CONNECT_TIMEOUT):
                connection = await self._endpoint.connect(address, ALPN)
        except (iroh.IrohError, TimeoutError):
            raise PeerUnreachable from None
        try:
            yield _IrohLink(connection)
        except (iroh.IrohError, TimeoutError):
            raise PeerUnreachable from None
        finally:
            connection.close(0, b"")


async def _reply(send: iroh.SendStream, answer: Answer) -> None:
    header = json.dumps(answer.header).encode()
    await send.write_all(len(header).to_bytes(4, "big") + header)
    if answer.file is not None:
        async for chunk in file_chunks(answer.file, answer.offset):
            async with asyncio.timeout(STALL_TIMEOUT):
                await send.write_all(chunk)
    await send.finish()


class _IrohLink:
    def __init__(self, connection: iroh.Connection) -> None:
        self._connection = connection

    async def _open(self, request: dict) -> tuple[dict, iroh.RecvStream]:
        async with asyncio.timeout(STALL_TIMEOUT):
            stream = await self._connection.open_bi()
            await stream.send().write_all(json.dumps(request).encode())
            await stream.send().finish()
            receive = stream.recv()
            size = int.from_bytes(await receive.read_exact(4), "big")
            if size > MAX_MESSAGE:
                raise PeerUnreachable
            try:
                header = json.loads(await receive.read_exact(size))
            except ValueError:
                raise PeerUnreachable from None
        if not isinstance(header, dict):
            raise PeerUnreachable
        return header, receive

    async def ask(self, request: dict) -> dict:
        return (await self._open(request))[0]

    async def fetch(self, request: dict) -> AsyncIterator[bytes]:
        header, receive = await self._open(request)
        if not header.get("ok"):
            raise FileNotFoundError
        while True:
            async with asyncio.timeout(STALL_TIMEOUT):
                chunk = await receive.read(CHUNK)
            if not chunk:
                return
            yield chunk
