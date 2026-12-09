from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class WaitlistSignup(Base):
    """An email left on the website or sent from the desktop app, and when it
    asked for YouTube tester access. Nothing else is kept."""

    __tablename__ = "waitlist_signups"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Set the first time the address asks for YouTube tester access (download
    # form or desktop app). An address that joined the early-release list
    # first can still ask later, and that request must reach the owner.
    tester_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
