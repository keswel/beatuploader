"""This PC's side of sharing: friends, shared tracks, and their files.

Members pass each other signed records (records.py) whenever two of them are
online together, so a version reaches everyone even if its author has gone.
Files are fetched only when the producer asks for a version."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import shutil
import time
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.collab import (
    CollabMark,
    CollabPeer,
    CollabProfile,
    CollabTrack,
    CollabVersion,
)
from app.security import decrypt_token, encrypt_token
from app.services.collab.records import (
    MAX_MEMBERS,
    BadRecord,
    MarkBody,
    Member,
    Record,
    SharedFile,
    TrackBody,
    VersionBody,
    peer_id,
    sign,
    verify,
    windows_safe,
)
from app.services.collab.transport import Answer, Link, PeerUnreachable, Transport
from app.services.fl_package import Package, PackageError, safe_name

log = logging.getLogger(__name__)

# Seconds.
TICK = 5
ONLINE_EVERY = 20
OFFLINE_EVERY = 300  # an offline friend is tried less and less often, up to this
ONLINE_FOR = 60
DOWNLOAD_RETRY = 15

MAX_REQUESTS = 50

_NOBODY_ONLINE = "Starts when a friend who has it is online"


class CollabError(Exception):
    """A message written for the producer."""


@dataclass
class _Presence:
    seen: float = float("-inf")
    due: float = 0
    failures: int = 0

    @property
    def online(self) -> bool:
        return time.monotonic() - self.seen < ONLINE_FOR


@dataclass
class Download:
    done: int = 0
    # Why nothing is arriving, in words for the producer.
    waiting: str | None = None
    retry_at: float = 0
    task: asyncio.Task | None = field(default=None, repr=False)


class Collab:
    def __init__(
        self,
        sessions: async_sessionmaker,
        transport: Callable[[], Transport],
        files: Path,
        work: Path,
        *,
        accept_everyone: bool = False,
    ) -> None:
        self._sessions = sessions
        self._make_transport = transport
        self._transport: Transport | None = None
        self._files, self._work = files, work
        self._accept_everyone = accept_everyone  # the sandbox's fake friend
        self._key: Ed25519PrivateKey | None = None
        self.me = ""
        self.name = ""
        self._presence: dict[str, _Presence] = {}
        self._visits: dict[str, asyncio.Task] = {}
        self.downloads: dict[str, Download] = {}
        self._loop: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._starting = asyncio.Lock()
        # Records are read, compared and written: one change at a time.
        self._writing = asyncio.Lock()

    # ------------------------------------------------------------ on and off

    @property
    def running(self) -> bool:
        return self._transport is not None

    async def start(self) -> None:
        """Connect, if the producer has turned sharing on."""
        async with self._starting:
            async with self._sessions() as db:
                profile = await db.get(CollabProfile, 1)
            if profile is None or not profile.enabled or self.running:
                return
            try:
                secret = bytes.fromhex(decrypt_token(profile.secret_key_encrypted))
            except RuntimeError as exc:
                raise CollabError(
                    "Windows no longer has the key that proves who you are to friends."
                ) from exc
            self._key = Ed25519PrivateKey.from_private_bytes(secret)
            self.me, self.name = peer_id(self._key), profile.name
            transport = self._make_transport()
            await transport.start(secret, self.answer)
            self._transport = transport
            self._loop = asyncio.create_task(self._run())

    async def stop(self) -> None:
        async with self._starting:
            transport, self._transport = self._transport, None
            if transport is None:
                return
            downloads = [d.task for d in self.downloads.values() if d.task]
            tasks = [self._loop, *self._visits.values(), *downloads]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.downloads.clear()
            self._visits.clear()
            self._presence.clear()
            await transport.stop()

    async def set_profile(self, name: str, enabled: bool) -> None:
        async with self._sessions() as db:
            profile = await db.get(CollabProfile, 1)
            if profile is None:
                secret = Ed25519PrivateKey.generate().private_bytes_raw().hex()
                profile = CollabProfile(id=1, secret_key_encrypted=encrypt_token(secret))
                db.add(profile)
            profile.name, profile.enabled = name, enabled
            await db.commit()
        self.name = name
        if enabled:
            await self.start()
        else:
            await self.stop()

    # ---------------------------------------------------------- keeping in touch

    def online(self, peer: str) -> bool:
        return peer in self._presence and self._presence[peer].online

    def _poke(self) -> None:
        """Something changed here: tell everyone now."""
        for presence in self._presence.values():
            presence.due = 0
        self._wake.set()

    async def _run(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self._start_visits()
                await self._start_downloads()
            except SQLAlchemyError:
                log.exception("Keeping in touch with friends failed; trying again")
            try:
                # Not wait_for: in Python 3.11 it can drop stop()'s cancel.
                async with asyncio.timeout(TICK):
                    await self._wake.wait()
            except TimeoutError:
                pass

    async def _start_visits(self) -> None:
        now = time.monotonic()
        for peer in await self._peers():
            presence = self._presence.setdefault(peer, _Presence())
            if presence.due <= now and peer not in self._visits:
                task = asyncio.create_task(self._visit(peer, presence))
                self._visits[peer] = task
                task.add_done_callback(lambda _t, p=peer: self._visits.pop(p, None))

    async def _peers(self) -> set[str]:
        """Friends, people we've asked, and members of tracks we share."""
        async with self._sessions() as db:
            known = {p.id: p.status for p in await db.scalars(select(CollabPeer))}
            peers = {p for p, status in known.items() if status in ("friend", "outgoing")}
            for track in await self._tracks(db):
                peers |= {m.id for m in track.members if known.get(m.id) != "blocked"}
        return peers - {self.me}

    async def _visit(self, peer: str, presence: _Presence) -> None:
        # Set first, so a change made during the visit makes it due again.
        presence.due = time.monotonic() + ONLINE_EVERY
        try:
            async with self._transport.connect(peer) as link:
                await self._greet_or_sync(peer, link)
        except PeerUnreachable:
            wait = min(ONLINE_EVERY * 2 ** min(presence.failures, 5), OFFLINE_EVERY)
            presence.failures += 1
            presence.due = time.monotonic() + wait
        except SQLAlchemyError:
            log.exception("Syncing with a friend failed")
        else:
            presence.failures = 0

    async def _greet_or_sync(self, peer: str, link: Link) -> None:
        async with self._sessions() as db:
            row = await db.get(CollabPeer, peer)
        if row is not None and row.status in ("outgoing", "friend"):
            # As a friend too: it's how they learn we said yes.
            answer = await link.ask({"op": "friend", "name": self.name})
            if answer.get("state") == "friend":
                await self._befriend(peer)
        answer = await link.ask({"op": "sync", "name": self.name, "have": await self._have(peer)})
        if not answer.get("ok"):
            return
        self._met(peer)
        await self._rename(peer, answer.get("name"))
        await self._apply(answer.get("records"))
        missing = await self._missing(peer, answer.get("have"))
        if missing:
            await link.ask({"op": "push", "records": missing})

    def _met(self, peer: str) -> None:
        presence = self._presence.setdefault(peer, _Presence())
        if not presence.online:
            # They just came online: catch up both ways now.
            presence.due = 0
            self._wake.set()
        presence.seen, presence.failures = time.monotonic(), 0

    # ------------------------------------------------------- answering friends

    async def answer(self, peer: str, request: dict) -> Answer:
        op = request.get("op")
        if op == "friend":
            return Answer({"state": await self._asked_by(peer, request.get("name"))})
        if peer not in await self._peers():
            return Answer({"ok": False})
        self._met(peer)
        if op == "sync":
            await self._rename(peer, request.get("name"))
            records = await self._missing(peer, request.get("have"))
            have = await self._have(peer)
            return Answer({"ok": True, "name": self.name, "have": have, "records": records})
        if op == "push":
            await self._apply(request.get("records"))
            return Answer({"ok": True})
        if op == "get":
            return await self._file_for(peer, request)
        return Answer({"ok": False})

    async def _asked_by(self, peer: str, name: object) -> str:
        async with self._writing, self._sessions() as db:
            row = await db.get(CollabPeer, peer)
            if row is None:
                asking = await db.scalars(select(CollabPeer).where(CollabPeer.status == "incoming"))
                if len(asking.all()) >= MAX_REQUESTS:
                    return "pending"
                row = CollabPeer(id=peer, status="friend" if self._accept_everyone else "incoming")
                db.add(row)
            elif row.status == "outgoing":
                # We asked them too, so both have said yes.
                row.status = "friend"
            row.name = _name(name) or row.name or ""
            is_friend = row.status == "friend"
            await db.commit()
        if is_friend:
            self._met(peer)
        return "friend" if is_friend else "pending"

    async def _file_for(self, peer: str, request: dict) -> Answer:
        async with self._sessions() as db:
            version = await db.get(CollabVersion, str(request.get("version")))
            track = await db.get(CollabTrack, version.track_id) if version else None
        index, offset = request.get("file"), request.get("offset")
        if (
            track is None
            or track.left
            or not track_body(track).has(peer)
            or version.state != "ready"
            or not isinstance(index, int)
            or not isinstance(offset, int)
        ):
            return Answer({"ok": False})
        files = version_body(version).files
        if not 0 <= index < len(files) or not 0 <= offset <= files[index].size:
            return Answer({"ok": False})
        path = Path(version.folder) / files[index].relative
        if not path.is_file() or path.stat().st_size != files[index].size:
            return Answer({"ok": False})
        return Answer({"ok": True}, file=path, offset=offset)

    # ------------------------------------------------------------- records

    async def _tracks(self, db: AsyncSession) -> list[TrackBody]:
        rows = await db.scalars(select(CollabTrack).where(~CollabTrack.left))
        return [t for t in map(track_body, rows) if t.has(self.me)]

    async def _shared_with(self, db: AsyncSession, peer: str) -> list[TrackBody]:
        return [t for t in await self._tracks(db) if t.has(peer)]

    async def tracks_with(self, peer: str) -> list[str]:
        async with self._sessions() as db:
            return [t.id for t in await self._shared_with(db, peer)]

    async def _have(self, peer: str) -> dict:
        """What we know of each track we share with ``peer``."""
        have = {}
        async with self._sessions() as db:
            for track in await self._shared_with(db, peer):
                versions = await db.scalars(
                    select(CollabVersion.id).where(CollabVersion.track_id == track.id)
                )
                marks = await db.scalars(select(CollabMark).where(CollabMark.track_id == track.id))
                have[track.id] = {
                    "rev": track.rev,
                    "versions": versions.all(),
                    "marks": {m.member: m.record["body"]["at"] for m in marks},
                }
        return have

    async def _missing(self, peer: str, have: object) -> list[dict]:
        """The records ``peer`` lacks, given what they say they have."""
        records = []
        async with self._sessions() as db:
            for body in await self._shared_with(db, peer):
                known = _dict(_dict(have).get(body.id))
                if _number(known.get("rev")) < body.rev:
                    records.append((await db.get(CollabTrack, body.id)).record)
                versions = known.get("versions")
                versions = versions if isinstance(versions, list) else []
                for v in await db.scalars(
                    select(CollabVersion).where(CollabVersion.track_id == body.id)
                ):
                    if v.id not in versions:
                        records.append(v.record)
                marks = _dict(known.get("marks"))
                for m in await db.scalars(select(CollabMark).where(CollabMark.track_id == body.id)):
                    if _number(marks.get(m.member)) < m.record["body"]["at"]:
                        records.append(m.record)
        return records

    async def _apply(self, raw: object) -> None:
        records: list[tuple[Record, dict]] = []
        for item in raw if isinstance(raw, list) else []:
            try:
                records.append((verify(item), item))
            except BadRecord as exc:
                log.warning("Ignored a bad record from a friend (%s)", exc)
        if not records:
            return
        # A version or mark needs its track first.
        records.sort(key=lambda r: r[0].body.kind != "track")
        async with self._writing, self._sessions() as db:
            for record, item in records:
                if isinstance(record.body, TrackBody):
                    await self._apply_track(db, record, item)
                else:
                    await self._apply_to_track(db, record, item)
                await db.flush()
            await db.commit()

    async def _apply_track(self, db: AsyncSession, record: Record, item: dict) -> None:
        body = record.body
        row = await db.get(CollabTrack, body.id)
        if row is not None:
            if row.record["by"] == record.by and body.rev > row.record["body"]["rev"]:
                row.record = item
            return
        # Only a friend can put a new track in our list.
        owner = await db.get(CollabPeer, record.by)
        if owner is not None and owner.status == "friend" and body.has(self.me):
            db.add(CollabTrack(id=body.id, record=item))

    async def _apply_to_track(self, db: AsyncSession, record: Record, item: dict) -> None:
        body = record.body
        track = await db.get(CollabTrack, body.track_id)
        if track is None or track.left or not track_body(track).has(record.by):
            return
        if isinstance(body, VersionBody):
            if await db.get(CollabVersion, body.id) is None:
                db.add(_version_row(body, item, state="remote", seen=False))
            return
        mark = await db.get(CollabMark, (body.track_id, record.by))
        if mark is None:
            db.add(CollabMark(track_id=body.track_id, member=record.by, record=item))
        elif body.at > mark.record["body"]["at"]:
            mark.record = item

    # ------------------------------------------------------------- friends

    async def _befriend(self, peer: str) -> None:
        async with self._writing, self._sessions() as db:
            await db.execute(
                update(CollabPeer)
                .where(CollabPeer.id == peer, CollabPeer.status == "outgoing")
                .values(status="friend")
            )
            await db.commit()

    async def _rename(self, peer: str, name: object) -> None:
        name = _name(name)
        if name is None:
            return
        async with self._writing, self._sessions() as db:
            await db.execute(
                update(CollabPeer)
                .where(CollabPeer.id == peer, CollabPeer.name != name)
                .values(name=name)
            )
            await db.commit()

    async def add_friend(self, code: str) -> None:
        """Ask someone to be friends, or say yes to someone who asked."""
        code = "".join(code.split()).lower()  # chat apps add spaces and line breaks
        if not re.fullmatch(r"[0-9a-f]{64}", code):
            raise CollabError("That isn't a friend code. Ask your friend to copy theirs from Friends.")
        if code == self.me:
            raise CollabError("That's your own code. Paste your friend's.")
        async with self._writing, self._sessions() as db:
            row = await db.get(CollabPeer, code)
            if row is None:
                db.add(CollabPeer(id=code, name="", status="outgoing"))
            elif row.status == "incoming":
                row.status = "friend"
            elif row.status == "blocked":
                row.status = "outgoing"
            await db.commit()
        self._poke()

    async def remove_friend(self, peer: str) -> None:
        """Also takes them off the tracks we own."""
        async with self._writing, self._sessions() as db:
            row = await db.get(CollabPeer, peer)
            if row is None:
                return
            row.status = "blocked"
            for track in await db.scalars(select(CollabTrack)):
                body = track_body(track)
                if track.record["by"] == self.me and body.has(peer):
                    self._set_members(track, [m for m in body.members if m.id != peer])
            await db.commit()
        self._presence.pop(peer, None)
        self._poke()

    # -------------------------------------------------------------- tracks

    def _set_members(self, track: CollabTrack, members: list[Member]) -> None:
        body = track_body(track)
        new = body.model_copy(update={"members": members, "rev": body.rev + 1})
        track.record = sign(self._key, new)

    async def _friends(self, db: AsyncSession, ids: list[str]) -> list[Member]:
        rows = await db.scalars(
            select(CollabPeer).where(CollabPeer.id.in_(ids), CollabPeer.status == "friend")
        )
        friends = [Member(id=p.id, name=p.name or "Friend") for p in rows]
        if len(friends) != len(set(ids)):
            raise CollabError("Someone you picked isn't your friend anymore.")
        if len(friends) >= MAX_MEMBERS:
            raise CollabError(f"A track can have up to {MAX_MEMBERS} people.")
        return friends

    async def _my_track(self, db: AsyncSession, track_id: str) -> CollabTrack:
        track = await db.get(CollabTrack, track_id)
        if track is None or track.left or not track_body(track).has(self.me):
            raise CollabError("That track isn't shared with you anymore.")
        return track

    async def set_members(self, track_id: str, friends: list[str]) -> None:
        async with self._writing, self._sessions() as db:
            track = await self._my_track(db, track_id)
            if track.record["by"] != self.me:
                raise CollabError("Only the person who first shared the track can change who's in it.")
            me = Member(id=self.me, name=self.name)
            self._set_members(track, [me, *await self._friends(db, friends)])
            await db.commit()
        self._poke()

    async def leave(self, track_id: str) -> None:
        """Take the track off our list. Its files stay where they are."""
        async with self._writing, self._sessions() as db:
            track = await self._my_track(db, track_id)
            track.left = True
            rows = await db.scalars(
                select(CollabVersion.id).where(
                    CollabVersion.track_id == track_id, CollabVersion.state == "wanted"
                )
            )
            wanted = rows.all()
            await db.commit()
        for version_id in wanted:
            await self.cancel_download(version_id)

    async def mark_working(self, track_id: str, on: bool) -> None:
        async with self._writing, self._sessions() as db:
            await self._my_track(db, track_id)
            await self._mark(db, track_id, on)
            await db.commit()
        self._poke()

    async def _mark(self, db: AsyncSession, track_id: str, on: bool) -> None:
        mark = await db.get(CollabMark, (track_id, self.me))
        # Always later than our last one, even if the clock went back.
        at = max(_now(), mark.record["body"]["at"] + 1 if mark else 0)
        record = sign(self._key, MarkBody(track_id=track_id, on=on, at=at))
        if mark is None:
            db.add(CollabMark(track_id=track_id, member=self.me, record=record))
        else:
            mark.record = record

    async def mark_seen(self) -> None:
        async with self._writing, self._sessions() as db:
            await db.execute(update(CollabVersion).values(seen=True))
            await db.commit()

    # ------------------------------------------------------------- sharing

    async def check_share(self, track_id: str | None, friends: list[str]) -> None:
        """Everything that could refuse a share, asked before FL renders."""
        if not self.running:
            raise CollabError("Sharing isn't connected. Open Friends in Beatuploader.")
        async with self._sessions() as db:
            if track_id is not None:
                await self._my_track(db, track_id)
            elif not friends:
                raise CollabError("Pick at least one friend.")
            else:
                await self._friends(db, friends)

    async def share(
        self,
        package: Package,
        *,
        track_id: str | None,
        title: str,
        friends: list[str],
        bpm: int,
        music_key: str,
        note: str,
        project: str | None,
    ) -> None:
        """Share a render: a new version of ``track_id``, or a new track."""
        version_id = uuid.uuid4().hex
        unpacked = self._work / version_id
        try:
            files = await asyncio.to_thread(_unpack, package, unpacked)
            async with self._writing, self._sessions() as db:
                if track_id is None:
                    members = [Member(id=self.me, name=self.name), *await self._friends(db, friends)]
                    new = TrackBody(id=uuid.uuid4().hex, title=title, rev=1, members=members)
                    track = CollabTrack(id=new.id, record=sign(self._key, new))
                    db.add(track)
                    await db.flush()
                else:
                    track = await self._my_track(db, track_id)
                    await self._mark(db, track_id, on=False)
                rows = await db.scalars(
                    select(CollabVersion).where(CollabVersion.track_id == track.id)
                )
                body = VersionBody(
                    id=version_id,
                    track_id=track.id,
                    number=max((version_body(v).number for v in rows), default=0) + 1,
                    author_name=self.name,
                    created_at=_now(),
                    note=note,
                    bpm=bpm,
                    music_key=music_key,
                    files=files,
                )
                row = _version_row(body, sign(self._key, body), state="ready", seen=True)
                row.folder = await asyncio.to_thread(self._place, track, body, unpacked)
                db.add(row)
                track.project = project
                await db.commit()
        finally:
            await asyncio.to_thread(shutil.rmtree, unpacked, True)
        self._poke()

    def _place(self, track: CollabTrack, body: VersionBody, source: Path) -> str:
        """Move a finished version to its folder: <title>/v3 Sam. An existing
        folder is never reused: it may hold the producer's own files."""
        if track.folder is None or not Path(track.folder).is_dir():
            track.folder = str(_new_folder(self._files, track_body(track).title))
        target = _new_folder(Path(track.folder), f"v{body.number} {body.author_name}")
        for item in source.iterdir():
            shutil.move(item, target / item.name)
        return str(target)

    # ----------------------------------------------------------- downloads

    async def download(self, version_id: str) -> None:
        async with self._writing, self._sessions() as db:
            version = await db.get(CollabVersion, version_id)
            if version is None:
                raise CollabError("That version isn't there anymore.")
            await self._my_track(db, version.track_id)
            if has_files(version):
                return
            size = version_body(version).size
            for folder in (self._files, self._work):
                if await asyncio.to_thread(_free_space, folder) < size * 1.1:
                    raise CollabError("There isn't enough free disk space for these files.")
            version.state, version.folder = "wanted", None
            await db.commit()
        self._wake.set()

    async def cancel_download(self, version_id: str) -> None:
        async with self._writing, self._sessions() as db:
            await db.execute(
                update(CollabVersion)
                .where(CollabVersion.id == version_id, CollabVersion.state == "wanted")
                .values(state="remote")
            )
            await db.commit()
        download = self.downloads.pop(version_id, None)
        if download is not None and download.task is not None:
            download.task.cancel()
            await asyncio.gather(download.task, return_exceptions=True)
        await asyncio.to_thread(shutil.rmtree, self._work / version_id, True)

    async def _start_downloads(self) -> None:
        async with self._sessions() as db:
            rows = await db.scalars(select(CollabVersion.id).where(CollabVersion.state == "wanted"))
            wanted = rows.all()
        for version_id in wanted:
            download = self.downloads.setdefault(version_id, Download())
            idle = download.task is None or download.task.done()
            if idle and download.retry_at <= time.monotonic():
                download.task = asyncio.create_task(self._fetch_version(version_id, download))

    async def _fetch_version(self, version_id: str, download: Download) -> None:
        async with self._sessions() as db:
            version = await db.get(CollabVersion, version_id)
            track = await db.get(CollabTrack, version.track_id)
        body, author = version_body(version), version.record["by"]
        online = [m.id for m in track_body(track).members if m.id != self.me and self.online(m.id)]
        # The author has the files for sure; others only if they got them.
        online.sort(key=lambda peer: peer != author)
        if not online:
            download.waiting = _NOBODY_ONLINE
            return
        incoming = self._work / version_id
        download.done = await asyncio.to_thread(_folder_size, incoming)
        for peer in online:
            try:
                async with self._transport.connect(peer) as link:
                    for index, file in enumerate(body.files):
                        await self._fetch_file(link, version_id, index, file, incoming, download)
                await self._finish_download(version_id, body, incoming)
                return
            except FileNotFoundError:
                download.waiting = _NOBODY_ONLINE
            except PeerUnreachable:
                download.waiting = "The connection dropped. Trying again"
            except OSError:
                log.exception("Couldn't save a shared file")
                download.waiting = "Couldn't save the files. Check your disk space"
                break
        download.retry_at = time.monotonic() + DOWNLOAD_RETRY

    async def _fetch_file(
        self, link: Link, version_id: str, index: int, file: SharedFile, incoming: Path, download: Download
    ) -> None:
        path = incoming / file.relative
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        have = path.stat().st_size if path.is_file() else 0
        if have < file.size:
            request = {"op": "get", "version": version_id, "file": index, "offset": have}
            with await asyncio.to_thread(path.open, "ab") as out:
                async for chunk in link.fetch(request):
                    have += len(chunk)
                    if have > file.size:
                        break
                    await asyncio.to_thread(out.write, chunk)
                    download.done += len(chunk)
                    download.waiting = None
        if have < file.size:
            raise PeerUnreachable
        if have > file.size or await asyncio.to_thread(_sha256, path) != file.sha256:
            # Not the file that was shared (edited on their PC since?).
            path.unlink()
            raise FileNotFoundError

    async def _finish_download(self, version_id: str, body: VersionBody, incoming: Path) -> None:
        async with self._writing, self._sessions() as db:
            version = await db.get(CollabVersion, version_id)
            if version.state != "wanted":
                return  # cancelled as the last file landed
            track = await db.get(CollabTrack, body.track_id)
            version.folder = await asyncio.to_thread(self._place, track, body, incoming)
            version.state = "ready"
            await db.commit()
        self.downloads.pop(version_id, None)
        await asyncio.to_thread(shutil.rmtree, incoming, True)


# ------------------------------------------------------------------ helpers


def track_body(row: CollabTrack) -> TrackBody:
    return TrackBody.model_validate(row.record["body"])


def version_body(row: CollabVersion) -> VersionBody:
    return VersionBody.model_validate(row.record["body"])


def has_files(row: CollabVersion) -> bool:
    """Whether the files are here: the producer may have moved or deleted them."""
    return row.state == "ready" and Path(row.folder).is_dir()


def _version_row(body: VersionBody, record: dict, *, state: str, seen: bool) -> CollabVersion:
    return CollabVersion(
        id=body.id, track_id=body.track_id, record=record, state=state, seen=seen
    )


def _now() -> int:
    return int(time.time() * 1000)


def _name(value: object) -> str | None:
    return (value.strip()[:64] or None) if isinstance(value, str) else None


def _number(value: object) -> int:
    return value if isinstance(value, int) else 0


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _free_space(folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(folder).free


def _folder_size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _new_folder(parent: Path, name: str) -> Path:
    try:
        # Short, so the stems' names fit in Windows' 260-character paths.
        name = safe_name(safe_name(name)[:40])
    except PackageError:
        name = "Track"
    if not windows_safe(name):
        name = f"{name}_"
    n = 1
    while True:
        folder = parent / (name if n == 1 else f"{name} ({n})")
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            n += 1


def _unpack(package: Package, folder: Path) -> list[SharedFile]:
    """The render's files as they're shared: the MP3, the WAV, and the stems
    out of their zip (which also holds a copy of the WAV)."""
    (folder / "Stems").mkdir(parents=True)
    files = []
    for kind, source in (("mp3", package.mp3), ("wav", package.wav)):
        files.append((kind, Path(shutil.copy2(source, folder))))
    with zipfile.ZipFile(package.stems_zip) as zf:
        for item in zf.infolist():
            name = Path(item.filename).name
            if name == package.wav.name:
                continue
            path = folder / "Stems" / name
            with zf.open(item) as source, path.open("wb") as out:
                shutil.copyfileobj(source, out)
            files.append(("stem", path))
    return [
        SharedFile(kind=kind, name=path.name, size=path.stat().st_size, sha256=_sha256(path))
        for kind, path in files
    ]
