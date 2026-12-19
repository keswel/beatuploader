"""Watch public release counters, independently of the optional signup form."""

import asyncio
import logging

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import AsyncSessionLocal
from app.models.installer import InstallerCounts
from app.services.email import send_email

log = logging.getLogger(__name__)
RELEASES = "https://api.github.com/repos/keswel/beatuploader/releases"


async def read_counts(client: httpx.AsyncClient) -> dict[str, tuple[str, int]]:
    # The versioned .exe is also fetched by automatic updates. Only the
    # fixed-name copy is the website installer.
    result = {}
    page = 1
    while True:
        response = await client.get(RELEASES, params={"per_page": 100, "page": page})
        response.raise_for_status()
        for release in response.json():
            for asset in release["assets"]:
                if asset["name"] == "Beatuploader-setup.exe":
                    result[str(asset["id"])] = (release["tag_name"], asset["download_count"])
        if "next" not in response.links:
            return result
        page += 1


async def notify_downloads(
    db: AsyncSession, assets: dict[str, tuple[str, int]], recipient: str
) -> bool:
    snapshot = await db.get(InstallerCounts, 1)
    if snapshot is None:
        # First deployment starts at today's counts, without emailing history.
        if assets:
            db.add(InstallerCounts(id=1, counts={k: n for k, (_, n) in assets.items()}))
        await db.commit()
        return True

    await db.commit()
    for asset, (version, count) in assets.items():
        previous = snapshot.counts.get(asset, 0)
        for number in range(previous + 1, count + 1):
            sent = await send_email(
                to=recipient,
                subject=f"Installer download: Beatuploader {version} (#{number})",
                body=(
                    f"GitHub counted download #{number} of Beatuploader-setup.exe "
                    f"for {version}.\n\nThis count includes repeat downloads. "
                    "YouTube access requests arrive separately."
                ),
                idempotency_key=f"installer/{asset}/{number}",
            )
            if not sent:
                return False
            snapshot.counts = {**snapshot.counts, asset: number}
            await db.commit()
            # Pace catch-up after downtime so signup emails can still go out.
            if number < count:
                await asyncio.sleep(1)
    return True


async def watch_downloads(recipient: str) -> None:
    last = None
    async with httpx.AsyncClient(timeout=15) as client:
        while True:
            try:
                assets = await read_counts(client)
                # Leave Neon asleep while the public counters haven't changed.
                if assets != last:
                    async with AsyncSessionLocal() as db:
                        if await notify_downloads(db, assets, recipient):
                            last = assets
            except (httpx.HTTPError, SQLAlchemyError, OSError, ValueError, KeyError, TypeError):
                log.exception("Installer download check failed, will retry")
            await asyncio.sleep(300)
