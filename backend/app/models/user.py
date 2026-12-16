from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

if TYPE_CHECKING:
    from app.models.beat import Beat
    from app.models.platform import PlatformConnection
    from app.models.upload import UploadJob


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    handle: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # JWTs issued before this are rejected (see deps.get_current_user). Null
    # until the first password change.
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    google_sub: Mapped[str | None] = mapped_column(
        String(64), unique=True, nullable=True, index=True
    )
    # Null = unverified. Google sign-in sets it at once (Google already
    # verified the address); email/password accounts set it by verify-email.
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    plan: Mapped[str] = mapped_column(String(32), default="free")
    # Placeholders: {title} {bpm} {key} {tags} {beatstars_link}. Used only when
    # UploadJob.description is None.
    youtube_description_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    platforms: Mapped[list["PlatformConnection"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    uploads: Mapped[list["UploadJob"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    beats: Mapped[list["Beat"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
