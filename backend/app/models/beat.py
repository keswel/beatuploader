from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

if TYPE_CHECKING:
    from app.models.upload import UploadJob
    from app.models.user import User


class Beat(Base):
    __tablename__ = "beats"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )

    title: Mapped[str] = mapped_column(String(255))
    bpm: Mapped[int | None] = mapped_column(nullable=True)
    music_key: Mapped[str | None] = mapped_column(String(16), nullable=True)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    price_cents: Mapped[int | None] = mapped_column(nullable=True)

    plays: Mapped[int] = mapped_column(BigInteger, default=0)

    # provider -> a BeatPlatformStatus value.
    platform_statuses: Mapped[dict] = mapped_column(JSON, default=dict)

    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="beats")
    uploads: Mapped[list["UploadJob"]] = relationship(back_populates="beat")


class BeatPlatformStatus:
    """Allowed values inside Beat.platform_statuses[provider]."""

    live = "live"
    uploading = "uploading"
    failed = "failed"
    none = "none"
