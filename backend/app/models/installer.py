from sqlalchemy import JSON, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class InstallerCounts(Base):
    """Historical GitHub counts retained for existing installations."""

    __tablename__ = "installer_counts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    counts: Mapped[dict[str, int]] = mapped_column(JSON)
