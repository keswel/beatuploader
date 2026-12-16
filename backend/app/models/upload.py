import enum
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import JSON, BigInteger, DateTime, Enum, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

if TYPE_CHECKING:
    from app.models.beat import Beat
    from app.models.user import User


class UploadStatus(str, enum.Enum):
    queued = "queued"
    uploading = "uploading"
    done = "done"
    failed = "failed"


class UploadJob(Base):
    __tablename__ = "upload_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    beat_id: Mapped[int | None] = mapped_column(
        ForeignKey("beats.id", ondelete="SET NULL"), nullable=True, index=True
    )

    filename: Mapped[str] = mapped_column(String(512))
    # The master (WAV/FLAC). Optional: the tagged MP3 is the only file the UI
    # requires.
    storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # tagged = the tagged preview MP3; stems = a ZIP/RAR of the stems.
    tagged_storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    stems_storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    progress: Mapped[int] = mapped_column(default=0)
    status: Mapped[UploadStatus] = mapped_column(Enum(UploadStatus), default=UploadStatus.queued)

    # Which BeatStars licenses to enable. 'AUTO' (or None) = Premium, Unlimited
    # and Exclusive as the files allow (Premium Plus only when named);
    # EXCLUSIVE | PREMIUM_PLUS | PREMIUM | UNLIMITED = just that one.
    license_type: Mapped[str | None] = mapped_column(String(32), nullable=True, default="AUTO")

    # The producer's genre, as typed. BeatStars only accepts its own genres
    # (e.g. "Hip Hop", "Trap", "R&B"), so the connector maps it to one.
    genre: Mapped[str | None] = mapped_column(String(64), nullable=True)

    artwork_storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    # The producer's own YouTube video. Optional: without it, services/video.py
    # makes one from the cover art (black if none) held still over the audio.
    video_storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    # Every column above that points at a stored file, by role.
    FILE_COLUMNS = {
        "master": "storage_path",
        "tagged": "tagged_storage_path",
        "stems": "stems_storage_path",
        "artwork": "artwork_storage_path",
        "video": "video_storage_path",
    }

    def stored_paths(self) -> list[str | None]:
        return [getattr(self, column) for column in self.FILE_COLUMNS.values()]

    # The YouTube description as sent from the Upload page ("" = none). If
    # None, the user's template (User.youtube_description_template) is used.
    description: Mapped[str | None] = mapped_column(String(5000), nullable=True)

    # Per-platform state, keyed by provider (status, progress, error, links).
    targets: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    # The UploadCreate payload, so Retry can re-run the job without the client
    # sending the metadata again.
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="uploads")
    beat: Mapped["Beat | None"] = relationship(back_populates="uploads")
