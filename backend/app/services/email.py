"""Outbound transactional email.

With no SMTP_HOST (dev), emails go to the log, so reset links can be copied
from the terminal. Otherwise SMTP_HOST/PORT/USER/PASSWORD/FROM send over
STARTTLS, with stdlib `smtplib` in a thread.

When SMTP_HOST is Resend's, mail goes through Resend's HTTPS API instead, with
SMTP_PASSWORD as the API key: Render's free tier blocks outbound SMTP (even
Resend's alternate ports time out), but HTTPS on 443 gets through.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

RESEND_SMTP_HOST = "smtp.resend.com"
RESEND_API_URL = "https://api.resend.com/emails"
# Tests swap in an httpx.MockTransport; None means the real network.
_resend_transport: httpx.AsyncBaseTransport | None = None


async def _send_resend(
    *, to: str, subject: str, body: str, reply_to: str | None, idempotency_key: str | None
) -> None:
    s = get_settings()
    payload: dict = {"from": s.smtp_from, "to": [to], "subject": subject, "text": body}
    if reply_to:
        payload["reply_to"] = reply_to
    headers = {"Authorization": f"Bearer {s.smtp_password}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    async with httpx.AsyncClient(transport=_resend_transport, timeout=15) as client:
        res = await client.post(
            RESEND_API_URL,
            json=payload,
            headers=headers,
        )
    if res.status_code >= 400:
        # Resend's error body names the problem (bad key, unverified domain…)
        # and never echoes the key, so it's safe to log.
        raise RuntimeError(f"Resend API {res.status_code}: {res.text[:500]}")
    # The id matches the email in Resend's dashboard.
    log.info("Resend accepted email to %s: id=%s", to, res.json().get("id"))


def _send_sync(*, to: str, subject: str, body: str, reply_to: str | None) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)

    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
        smtp.ehlo()
        # STARTTLS (ports 587/2587). Implicit TLS (465/2465) would need
        # smtplib.SMTP_SSL.
        smtp.starttls()
        if s.smtp_user and s.smtp_password:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)


async def send_email(
    *,
    to: str,
    subject: str,
    body: str,
    reply_to: str | None = None,
    idempotency_key: str | None = None,
) -> bool:
    """Send a plaintext email. Return whether the provider accepted it.

    Email is a side effect of a user action (password reset, etc.), and a mail
    outage mustn't fail that action. So it may arrive late or never: don't
    rely on it for security guarantees.
    """
    s = get_settings()
    if not s.smtp_host:
        # Dev: log the whole body so reset links can be copied from it.
        log.warning(
            "[email:stdout] SMTP_HOST unset, NOT sent. to=%s subject=%s\n----- body -----\n%s\n----- /body -----",
            to,
            subject,
            body,
        )
        return False

    try:
        if s.smtp_host == RESEND_SMTP_HOST:
            await _send_resend(
                to=to,
                subject=subject,
                body=body,
                reply_to=reply_to,
                idempotency_key=idempotency_key,
            )
        else:
            await asyncio.to_thread(
                _send_sync, to=to, subject=subject, body=body, reply_to=reply_to
            )
        log.info("Sent email to %s (%s)", to, subject)
        return True
    except Exception:
        log.exception("Failed to send email to %s (%s)", to, subject)
        return False
