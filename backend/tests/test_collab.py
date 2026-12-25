"""Sharing tracks with friends (services/collab): several PCs in one process,
each with its own database and folders. Nothing touches a network."""

import asyncio
import zipfile
from pathlib import Path

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import Base
from app.models.collab import CollabMark, CollabPeer, CollabTrack, CollabVersion
from app.services.collab import node as node_module, transport
from app.services.collab.node import Collab, CollabError, track_body, version_body
from app.services.collab.records import (
    BadRecord,
    MarkBody,
    Member,
    SharedFile,
    TrackBody,
    VersionBody,
    peer_id,
    sign,
    verify,
)
from app.services.collab.transport import LocalNetwork
from app.services.fl_package import Package


class Pc:
    """One producer's PC."""

    def __init__(self, name: str, root: Path, network: LocalNetwork) -> None:
        self.name, self.root = name, root / name
        self.root.mkdir()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{(self.root / 'app.db').as_posix()}")
        self.sessions = async_sessionmaker(self.engine, class_=AsyncSession, expire_on_commit=False)
        self.node = Collab(self.sessions, network.transport, self.root / "Shared", self.root / "work")

    async def rows(self, model):
        async with self.sessions() as db:
            return (await db.scalars(select(model))).all()

    async def status(self, friend: "Pc") -> str | None:
        return {p.id: p.status for p in await self.rows(CollabPeer)}.get(friend.node.me)

    async def titles(self) -> list[str]:
        return [track_body(t).title for t in await self.rows(CollabTrack) if not t.left]

    async def versions(self) -> list[str]:
        bodies = [version_body(v) for v in await self.rows(CollabVersion)]
        return sorted(f"v{b.number} {b.author_name}" for b in bodies)

    async def working(self) -> set[str]:
        return {m.member for m in await self.rows(CollabMark) if m.record["body"]["on"]}

    def package(self, stems: dict[str, bytes] | None = None) -> Package:
        out = self.root / "render"
        out.mkdir(exist_ok=True)
        mp3, wav = out / "Night [140bpm, A min].mp3", out / "Night [140bpm, A min].wav"
        mp3.write_bytes(b"mp3")
        wav.write_bytes(b"wav")
        with zipfile.ZipFile(out / "Night [stems].zip", "w") as zf:
            zf.write(wav, f"Night [stems]/{wav.name}")
            for name, data in (stems or {"night_BASS": b"bass", "night_Drums": b"drums"}).items():
                zf.writestr(f"Night [stems]/{name}.wav", data)
        return Package(mp3=mp3, wav=wav, stems_zip=out / "Night [stems].zip")

    async def share(self, *friends: "Pc", track_id: str | None = None, **package) -> None:
        await self.node.share(
            self.package(**package), track_id=track_id, title="Night", friends=[f.node.me for f in friends],
            bpm=140, music_key="A min", note="", project="night",
        )  # fmt: skip


async def until(check, what: str) -> None:
    try:
        async with asyncio.timeout(10):
            while not await check():
                await asyncio.sleep(0.01)
    except TimeoutError:
        pytest.fail(f"never happened: {what}")


@pytest_asyncio.fixture
async def pcs(tmp_path, monkeypatch):
    monkeypatch.setattr(node_module, "TICK", 0.02)
    monkeypatch.setattr(node_module, "ONLINE_EVERY", 0.1)
    monkeypatch.setattr(node_module, "OFFLINE_EVERY", 0.1)
    monkeypatch.setattr(node_module, "ONLINE_FOR", 0.5)
    monkeypatch.setattr(node_module, "DOWNLOAD_RETRY", 0.05)
    network = LocalNetwork()
    made = [Pc(name, tmp_path, network) for name in ("Ana", "Ben", "Cy")]
    for pc in made:
        async with pc.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await pc.node.set_profile(pc.name, True)
    try:
        yield made
    finally:
        for pc in made:
            await pc.node.stop()
            await pc.engine.dispose()


async def befriend(a: Pc, b: Pc) -> None:
    await a.node.add_friend(b.node.me)

    async def asked():
        return await b.status(a) == "incoming"

    await until(asked, "the request arrives")
    await b.node.add_friend(a.node.me)

    async def friends():
        return await a.status(b) == "friend"

    await until(friends, "both are friends")


async def get_files(pc: Pc, version_id: str) -> Path:
    await pc.node.download(version_id)

    async def ready():
        return any(v.id == version_id and v.state == "ready" for v in await pc.rows(CollabVersion))

    await until(ready, "the files arrive")
    return Path(next(v.folder for v in await pc.rows(CollabVersion) if v.id == version_id))


# ---------------------------------------------------------------- friends


async def test_both_have_to_say_yes(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)

    async def named():
        return [(await pc.rows(CollabPeer))[0].name for pc in (ana, ben)] == ["Ben", "Ana"]

    await until(named, "each knows the other's name")


async def test_saying_yes_reaches_them_at_once(pcs, monkeypatch):
    ana, ben, _ = pcs
    await ana.node.add_friend(ben.node.me)

    async def asked():
        return await ben.status(ana) == "incoming"

    await until(asked, "the request arrives")
    monkeypatch.setattr(node_module, "ONLINE_EVERY", 3600)
    await asyncio.sleep(0.2)  # Ana's last visit before the long wait
    await ben.node.add_friend(ana.node.me)

    async def friends():
        return await ana.status(ben) == "friend"

    await until(friends, "Ana hears it from Ben")


async def test_someone_who_removed_you_never_shows_as_online(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.node.remove_friend(ben.node.me)
    await asyncio.sleep(0.7)
    assert await ben.status(ana) == "friend" and not ben.node.online(ana.node.me)


async def test_a_stranger_gets_nothing(pcs):
    ana, ben, cy = pcs
    await befriend(ana, ben)
    await ana.share(ben)
    version = (await ana.rows(CollabVersion))[0]

    for request in (
        {"op": "sync", "have": {}},
        {"op": "get", "version": version.id, "file": 0, "offset": 0},
        {"op": "push", "records": [version.record]},
    ):
        assert (await ana.node.answer(cy.node.me, request)).header == {"ok": False}


async def test_a_friend_outside_the_track_cant_see_or_fetch_it(pcs):
    ana, ben, cy = pcs
    await befriend(ana, ben)
    await befriend(ana, cy)
    await ana.share(ben)
    version = (await ana.rows(CollabVersion))[0]

    synced = await ana.node.answer(cy.node.me, {"op": "sync", "have": {}})
    assert synced.header["records"] == [] and synced.header["have"] == {}
    got = await ana.node.answer(
        cy.node.me, {"op": "get", "version": version.id, "file": 0, "offset": 0}
    )
    assert got.file is None


async def test_a_removed_friend_loses_access_and_cant_ask_again(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.share(ben)

    await ana.node.remove_friend(ben.node.me)

    assert [m.name for m in track_body((await ana.rows(CollabTrack))[0]).members] == ["Ana"]
    assert (await ana.node.answer(ben.node.me, {"op": "sync"})).header == {"ok": False}
    await ana.node.answer(ben.node.me, {"op": "friend", "name": "Ben"})
    assert await ana.status(ben) == "blocked"


async def test_your_own_code_isnt_a_friend(pcs):
    with pytest.raises(CollabError, match="your own code"):
        await pcs[0].node.add_friend(pcs[0].node.me)


async def test_nothing_connects_until_sharing_is_on(tmp_path):
    network = LocalNetwork()
    pc = Pc("Off", tmp_path, network)
    async with pc.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await pc.node.start()
    assert not pc.node.running and not network.handlers
    await pc.node.set_profile("Off", True)
    assert network.handlers
    await pc.node.set_profile("Off", False)
    assert not pc.node.running and not network.handlers
    await pc.engine.dispose()


# ----------------------------------------------------------------- tracks


async def test_a_friend_gets_the_stems_in_a_folder(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.share(ben)

    async def arrived():
        return await ben.titles() == ["Night"]

    await until(arrived, "Ben sees the track")
    folder = await get_files(ben, (await ben.rows(CollabVersion))[0].id)

    assert folder == ben.root / "Shared" / "Night" / "v1 Ana"
    assert {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*.*")} == {
        "Night [140bpm, A min].mp3": b"mp3",
        "Night [140bpm, A min].wav": b"wav",
        "Stems/night_BASS.wav": b"bass",
        "Stems/night_Drums.wav": b"drums",
    }
    assert not list((ben.root / "work").iterdir())


async def test_two_people_sharing_at_once_both_keep_their_version(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.share(ben)

    async def arrived():
        return len(await ben.versions()) == 1

    await until(arrived, "Ben has v1")
    track_id = (await ana.rows(CollabTrack))[0].id
    await asyncio.gather(
        ana.share(track_id=track_id, stems={"night_BASS": b"from ana"}),
        ben.share(track_id=track_id, stems={"night_BASS": b"from ben"}),
    )

    async def both():
        everything = ["v1 Ana", "v2 Ana", "v2 Ben"]
        return await ana.versions() == everything and await ben.versions() == everything

    await until(both, "each has the other's v2")
    bens = next(v for v in await ana.rows(CollabVersion) if version_body(v).author_name == "Ben")
    folder = await get_files(ana, bens.id)
    assert (folder / "Stems/night_BASS.wav").read_bytes() == b"from ben"
    assert (ana.root / "Shared/Night/v2 Ana/Stems/night_BASS.wav").read_bytes() == b"from ana"


async def test_a_version_reaches_a_member_through_another(pcs):
    """Ana shares with both and goes offline; Ben and Cy aren't friends, but
    Cy still gets the track's files from Ben."""
    ana, ben, cy = pcs
    await befriend(ana, ben)
    await befriend(ana, cy)
    await ana.share(ben, cy)

    async def arrived():
        return await ben.titles() == await cy.titles() == ["Night"]

    await until(arrived, "both see the track")
    version_id = (await ana.rows(CollabVersion))[0].id
    await get_files(ben, version_id)
    await ana.node.stop()

    folder = await get_files(cy, version_id)
    assert (folder / "Stems/night_Drums.wav").read_bytes() == b"drums"


async def test_working_on_it_shows_and_ends_with_a_new_version(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.share(ben)

    async def arrived():
        return await ben.titles() == ["Night"]

    await until(arrived, "Ben sees the track")
    track_id = (await ana.rows(CollabTrack))[0].id
    await ben.node.mark_working(track_id, True)

    async def shown():
        return await ana.working() == {ben.node.me}

    await until(shown, "Ana sees Ben working on it")
    await ben.share(track_id=track_id)

    async def cleared():
        return await ana.working() == set() and await ana.versions() == ["v1 Ana", "v2 Ben"]

    await until(cleared, "Ben's version arrives and he's done")


async def test_leaving_a_track_keeps_the_files_and_it_stays_gone(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.share(ben)

    async def arrived():
        return await ben.titles() == ["Night"]

    await until(arrived, "Ben sees the track")
    folder = await get_files(ben, (await ben.rows(CollabVersion))[0].id)
    track_id = (await ben.rows(CollabTrack))[0].id

    await ben.node.leave(track_id)
    await ana.share(track_id=track_id)
    await asyncio.sleep(0.3)

    assert await ben.titles() == [] and await ben.versions() == ["v1 Ana"]
    assert (folder / "Stems/night_BASS.wav").is_file()


async def test_only_the_owner_changes_who_is_in_a_track(pcs):
    ana, ben, cy = pcs
    await befriend(ana, ben)
    await befriend(ben, cy)
    await ana.share(ben)

    async def arrived():
        return await ben.titles() == ["Night"]

    await until(arrived, "Ben sees the track")
    track_id = (await ben.rows(CollabTrack))[0].id
    with pytest.raises(CollabError, match="first shared"):
        await ben.node.set_members(track_id, [cy.node.me])


def test_folders_leave_room_for_long_stem_names(tmp_path):
    """Windows refuses paths past 260 characters: a long title and artist
    can't use up what the stems' names need."""
    track = node_module._new_folder(tmp_path, "T" * 200)
    version = node_module._new_folder(track, "v12 " + "A" * 64)
    assert len(str(version.relative_to(tmp_path))) <= 85
    # The same long title again still gets a folder of its own.
    assert node_module._new_folder(tmp_path, "T" * 200) != track


@pytest.mark.parametrize("steps", range(6))
async def test_sharing_stops_when_something_changes_at_that_moment(pcs, monkeypatch, steps):
    """asyncio.wait_for (Python 3.11) drops a cancel that lands just as what
    it waits for finishes: the loop ran on, and turning sharing off hung."""
    node = pcs[0].node
    monkeypatch.setattr(node_module, "TICK", 60)
    await asyncio.sleep(0.2)  # the loop is waiting
    node._wake.set()
    for _ in range(steps):
        await asyncio.sleep(0)
    await asyncio.wait_for(node.stop(), 5)


# -------------------------------------------------------------- downloads


async def test_a_dropped_download_resumes_where_it_stopped(pcs, monkeypatch):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    big = bytes(range(256)) * 64
    await ana.share(ben, stems={"night_BASS": big})

    async def arrived():
        return await ben.titles() == ["Night"]

    await until(arrived, "Ben sees the track")
    monkeypatch.setattr(transport, "CHUNK", 4096)
    offsets, real = [], transport.file_chunks

    async def drops_once(path, offset):
        if path.name == "night_BASS.wav":
            offsets.append(offset)
        async for chunk in real(path, offset):
            yield chunk
            if path.name == "night_BASS.wav" and len(offsets) == 1:
                raise transport.PeerUnreachable

    monkeypatch.setattr(transport, "file_chunks", drops_once)
    folder = await get_files(ben, (await ben.rows(CollabVersion))[0].id)

    assert offsets == [0, 4096]
    assert (folder / "Stems/night_BASS.wav").read_bytes() == big


async def test_a_file_changed_since_it_was_shared_is_never_delivered(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.share(ben)

    async def arrived():
        return await ben.titles() == ["Night"]

    await until(arrived, "Ben sees the track")
    (ana.root / "Shared/Night/v1 Ana/Stems/night_BASS.wav").write_bytes(b"BASS")
    version_id = (await ben.rows(CollabVersion))[0].id
    await ben.node.download(version_id)

    async def refused():
        download = ben.node.downloads.get(version_id)
        return download is not None and download.waiting is not None

    await until(refused, "Ben is told it can't be had")
    assert (await ben.rows(CollabVersion))[0].state == "wanted"
    assert not (ben.root / "Shared/Night").exists()

    await ben.node.cancel_download(version_id)
    assert (await ben.rows(CollabVersion))[0].state == "remote"
    assert not (ben.root / "work" / version_id).exists()


async def test_a_download_waits_for_a_friend_to_come_online(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.share(ben)

    async def arrived():
        return await ben.titles() == ["Night"]

    await until(arrived, "Ben sees the track")
    await ana.node.stop()
    version_id = (await ben.rows(CollabVersion))[0].id
    await ben.node.download(version_id)

    async def waiting():
        download = ben.node.downloads.get(version_id)
        return download is not None and "online" in (download.waiting or "")

    await until(waiting, "Ben is told it's waiting")
    await ana.node.start()
    await get_files(ben, version_id)


# ---------------------------------------------------------------- records


def _version(track_id: str, **changes) -> VersionBody:
    file = {"kind": "wav", "name": "a.wav", "size": 1, "sha256": "0" * 64}
    fields = {
        "id": "a" * 32, "track_id": track_id, "number": 1, "author_name": "Eve", "created_at": 0,
        "bpm": 140, "music_key": "A", "files": [SharedFile(**file)],
    }  # fmt: skip
    return VersionBody(**{**fields, **changes})


async def test_an_outsiders_or_altered_records_are_ignored(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    await ana.share(ben)
    row = (await ana.rows(CollabTrack))[0]
    eve = Ed25519PrivateKey.generate()
    members = [*track_body(row).members, Member(id=peer_id(eve), name="Eve")]
    takeover = TrackBody(id=row.id, title="Mine now", rev=99, members=members)
    altered = {**row.record, "body": {**row.record["body"], "title": "Changed", "rev": 98}}

    # Ben passes them on, but only their signatures count.
    records = [sign(eve, takeover), altered, sign(eve, _version(row.id)), "junk", {"by": 1}]
    await ana.node.answer(ben.node.me, {"op": "push", "records": records})

    assert await ana.titles() == ["Night"]
    assert await ana.versions() == ["v1 Ana"]


async def test_a_track_from_someone_who_isnt_a_friend_is_ignored(pcs):
    ana, ben, _ = pcs
    await befriend(ana, ben)
    eve = Ed25519PrivateKey.generate()
    members = [Member(id=peer_id(eve), name="Eve"), Member(id=ana.node.me, name="Ana")]
    track = TrackBody(id="b" * 32, title="Spam", rev=1, members=members)
    await ana.node.answer(ben.node.me, {"op": "push", "records": [sign(eve, track)]})
    assert await ana.titles() == []


@pytest.mark.parametrize(
    "name",
    ["../a.wav", "..\\a.wav", "C:\\a.wav", "a.exe", "a.wav.lnk", "a:b.wav", "CON.wav", "a.wav ", ".wav"],
)
def test_a_file_name_from_a_friend_cant_leave_its_folder_or_be_a_program(name):
    key = Ed25519PrivateKey.generate()
    record = sign(key, _version("c" * 32))
    assert verify(record).body.kind == "version"
    record["body"]["files"][0]["name"] = name
    forged = sign_raw(key, record["body"])
    with pytest.raises(BadRecord):
        verify(forged)


def sign_raw(key: Ed25519PrivateKey, body: dict) -> dict:
    """A valid signature over a body our own models would refuse to make."""
    from app.services.collab.records import _signed_bytes

    return {"by": peer_id(key), "sig": key.sign(_signed_bytes(body)).hex(), "body": body}


def test_changing_a_signed_record_breaks_it():
    record = sign(Ed25519PrivateKey.generate(), MarkBody(track_id="d" * 32, on=True, at=5))
    verify(record)
    record["body"]["at"] = 6
    with pytest.raises(BadRecord, match="InvalidSignature"):
        verify(record)
