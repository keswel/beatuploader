from sqlalchemy import JSON, Boolean, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

# Sharing tracks with friends (services/collab). Desktop only.
#
# `record` columns hold a signed record (services/collab/records.py) exactly
# as its author signed it, so any member can pass it on to the others.


class CollabProfile(Base):
    __tablename__ = "collab_profile"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    # Off until the producer turns sharing on: nothing connects before that.
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    secret_key_encrypted: Mapped[str] = mapped_column(Text)


class CollabPeer(Base):
    __tablename__ = "collab_peers"

    # Their public key, which is also their friend code.
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="")
    # outgoing (we asked), incoming (they asked), friend, or blocked (declined
    # or removed: their requests are ignored until we add them again).
    status: Mapped[str] = mapped_column(String(16))


class CollabTrack(Base):
    __tablename__ = "collab_tracks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    record: Mapped[dict] = mapped_column(JSON)
    # The producer removed it from their list: ignored when friends sync it.
    left: Mapped[bool] = mapped_column(Boolean, default=False)
    # The FL project it was last shared from, to suggest a new version of it.
    project: Mapped[str | None] = mapped_column(String(255), nullable=True)
    folder: Mapped[str | None] = mapped_column(String(1024), nullable=True)


class CollabVersion(Base):
    __tablename__ = "collab_versions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    track_id: Mapped[str] = mapped_column(
        ForeignKey("collab_tracks.id", ondelete="CASCADE"), index=True
    )
    record: Mapped[dict] = mapped_column(JSON)
    # remote (a friend has the files), wanted (downloading, or waiting for a
    # friend to come online) or ready (in `folder`).
    state: Mapped[str] = mapped_column(String(16))
    folder: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    seen: Mapped[bool] = mapped_column(Boolean, default=False)


class CollabMark(Base):
    """Whether a member says they're working on a track."""

    __tablename__ = "collab_marks"

    track_id: Mapped[str] = mapped_column(
        ForeignKey("collab_tracks.id", ondelete="CASCADE"), primary_key=True
    )
    member: Mapped[str] = mapped_column(String(64), primary_key=True)
    record: Mapped[dict] = mapped_column(JSON)
