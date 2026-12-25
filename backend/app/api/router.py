from fastapi import APIRouter

from app.api import (
    activity,
    auth,
    collab,
    companion,
    downloads,
    features,
    fl_studio,
    library,
    local_state,
    platforms,
    sandbox,
    stats,
    uploads,
    waitlist,
)
from app.config import get_settings

api_router = APIRouter(prefix="/api")

if get_settings().local_mode:
    # Desktop app: no accounts, so no register/login/password/Google sign-in.
    # Only the profile endpoints (handle + YouTube description template) stay.
    local_auth = APIRouter(prefix="/auth", tags=["auth"])
    local_auth.add_api_route("/me", auth.me, methods=["GET"], response_model=auth.UserOut)
    local_auth.add_api_route(
        "/me", auth.update_me, methods=["PATCH"], response_model=auth.UserOut
    )
    api_router.include_router(local_auth)
    # Drives FL Studio on the producer's PC, so it only makes sense on desktop.
    api_router.include_router(fl_studio.router)
    # The bubble over FL Studio, and the shell's view of its window.
    api_router.include_router(companion.router)
    # Tracks shared with friends, PC to PC.
    api_router.include_router(collab.router)
    # The build's feature flags (desktop/features.json, via the shell).
    api_router.include_router(features.router)
    # The Upload draft and UI prefs, kept in the data folder across restarts.
    api_router.include_router(local_state.router)
    # Whether an upload or render is running, for the shell's update prompt.
    api_router.include_router(activity.router)
    if get_settings().sandbox:
        # What the fake platforms published, and what they do next.
        api_router.include_router(sandbox.router)
else:
    api_router.include_router(auth.router)
    api_router.include_router(downloads.router)
    # The one shared signup and tester list. The desktop app posts to the
    # hosted one instead of keeping its own.
    api_router.include_router(waitlist.router)

api_router.include_router(platforms.router)
api_router.include_router(uploads.router)
api_router.include_router(library.router)
api_router.include_router(stats.router)
