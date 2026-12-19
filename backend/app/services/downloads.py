import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from itertools import count

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import AsyncSessionLocal
from app.models.installer import InstallerCounts
from app.services.email import send_email

log = logging.getLogger(__name__)
RELEASES = "https://api.github.com/repos/keswel/beatuploader/releases"


@asynccontextmanager
async def download_notifications(settings: Settings):
    recipient = settings.waitlist_notify_to
    if settings.local_mode or settings.debug or not settings.smtp_host or not recipient:
        yield
        return

    watcher = asyncio.create_task(watch_downloads(recipient))
    try:
        yield
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher


async def read_counts(client: httpx.AsyncClient) -> dict[str, tuple[str, int]]:
    """Map website installer IDs to release tags and download counts."""
    result = {}
    for page in count(1):
        response = await client.get(RELEASES, params={"per_page": 100, "page": page})
        response.raise_for_status()
        for release in response.json():
            for asset in release["assets"]:
                # Automatic updates fetch the versioned executable.
                if asset["name"] == "Beatuploader-setup.exe":
                    result[str(asset["id"])] = (release["tag_name"], asset["download_count"])
        if "next" not in response.links:
            break
    return result


async def notify_downloads(
    db: AsyncSession, assets: dict[str, tuple[str, int]], recipient: str
) -> bool:
    # Release the DB connection before waiting on the mail provider.
    async with db.begin():
        snapshot = await db.get(InstallerCounts, 1)
        if snapshot is None:
            baseline = {asset: total for asset, (_, total) in assets.items()}
            db.add(InstallerCounts(id=1, counts=baseline))
            return True

    for asset, (version, total) in assets.items():
        previous = snapshot.counts.get(asset, 0)
        for number in range(previous + 1, total + 1):
            sent = await send_email(
                to=recipient,
                subject=f"Installer download: Beatuploader {version} (#{number})",
                body=(
                    f"GitHub recorded download #{number} of Beatuploader {version}.\n"
                    "This count includes repeat downloads and excludes automatic updates."
                ),
                idempotency_key=f"installer/{asset}/{number}",
            )
            if not sent:
                return False
            snapshot.counts = {**snapshot.counts, asset: number}
            await db.commit()
            # Pace catch-up after downtime so signup emails can still go out.
            if number < total:
                await asyncio.sleep(1)
    return True


async def watch_downloads(recipient: str) -> None:
    last = None
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            try:
                assets = await read_counts(client)
                # Leave Neon asleep while the public counters haven't changed.
                if assets and assets != last:
                    async with AsyncSessionLocal() as db:
                        sent = await notify_downloads(db, assets, recipient)
                    if sent:
                        last = assets
            except (httpx.HTTPError, SQLAlchemyError, OSError, ValueError, KeyError, TypeError):
                log.exception("Installer download check failed, will retry")
            await asyncio.sleep(300)
