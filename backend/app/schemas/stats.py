from pydantic import BaseModel


class StatsOut(BaseModel):
    """Overview's figures, counted over everything rather than a capped list."""

    uploads: int
    uploads_this_week: int
    beats: int
    drafts: int
    plays: int
