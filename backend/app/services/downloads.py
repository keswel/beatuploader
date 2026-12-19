import asyncio
from uuid import uuid4

from app.config import get_settings
from app.services.email import RESEND_SMTP_HOST, send_email


async def notify_download_click(recipient: str) -> None:
    key = f"download-click/{uuid4()}"
    # A signup can trigger two other emails at the same time. Give Resend
    # one retry with the same key if it throttles the burst.
    for attempt in range(2):
        if attempt:
            await asyncio.sleep(2)
        sent = await send_email(
            to=recipient,
            subject="Beatuploader download requested",
            body="Someone clicked the Windows installer link on beatuploader.app.",
            idempotency_key=key,
        )
        if sent or get_settings().smtp_host != RESEND_SMTP_HOST:
            return
