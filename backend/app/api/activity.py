"""Desktop only: what's running right now, for the shell.

Installing an update stops the sidecar, and with it any upload or FL Studio
render, so the shell asks here first and warns the producer.
"""
from __future__ import annotations

from fastapi import APIRouter

from app.api import fl_studio
from app.schemas.activity import ActivityOut
from app.services import jobs

router = APIRouter(prefix="/activity", tags=["activity"])


@router.get("", response_model=ActivityOut)
async def get_activity() -> ActivityOut:
    return ActivityOut(uploads=jobs.running(), rendering=fl_studio.rendering())
