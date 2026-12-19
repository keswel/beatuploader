from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status

from app.config import get_settings
from app.services.downloads import notify_download_click
from app.services.rate_limit import download_click_limiter, limit_dependency

router = APIRouter(tags=["downloads"])


@router.post(
    "/downloads/click",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(limit_dependency(download_click_limiter))],
)
async def download_click(request: Request, background: BackgroundTasks) -> None:
    settings = get_settings()
    # A bodyless POST needs no CORS preflight. Reject other origins here.
    if request.headers.get("origin") not in settings.cors_origin_list:
        raise HTTPException(status_code=403, detail="Unexpected download origin.")
    if settings.waitlist_notify_to and settings.smtp_host:
        background.add_task(notify_download_click, settings.waitlist_notify_to)
