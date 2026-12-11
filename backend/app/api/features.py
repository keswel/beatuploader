"""Desktop only: the build's feature flags, for the page.

Fixed when the shell is built (desktop/features.json, see the shell's
features.rs) and handed to the sidecar, so the page can't switch them.
"""
from __future__ import annotations

from fastapi import APIRouter

from app.config import get_settings

router = APIRouter(tags=["features"])


@router.get("/features", response_model=dict[str, bool])
async def get_features() -> dict[str, bool]:
    return get_settings().features
