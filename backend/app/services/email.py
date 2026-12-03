"""Outbound transactional email.

In dev (no SMTP_HOST configured) emails are written to the log so you can grab
the password-reset link from the terminal without standing up a real provider.
In prod, set SMTP_HOST/PORT/USER/PASSWORD/FROM and we'll send over STARTTLS.

Exception: when SMTP_HOST is Resend's, we send through Resend's HTTPS API
instead, with SMTP_PASSWORD (which is the Resend API key). Render's free tier
blocks outbound SMTP entirely (even Resend's alternate ports time out), but
HTTPS on 443 gets through.

Stdlib `smtplib` (sync) wrapped in `asyncio.to_thread` — keeps the dep list
small and avoids pinning a specific transactional provider. Swap for
`aiosmtplib` or a provider SDK later if you outgrow it.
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


async def _send_resend(*, to: str, subject: str, body: str, reply_to: str | None) -> None:
    s = get_settings()
    payload: dict = {"from": s.smtp_from, "to": [to], "subject": subject, "text": body}
    if reply_to:
        payload["reply_to"] = reply_to
    async with httpx.AsyncClient(transport=_resend_transport, timeout=15) as client:
        res = await client.post(
            RESEND_API_URL,
            json=payload,
            headers={"Authorization": f"Bearer {s.smtp_password}"},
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
    *, to: str, subject: str, body: str, reply_to: str | None = None
) -> None:
    """Send a plaintext email. Never raises — failures are logged.

    Logged-not-raised because email is a side effect of user actions (password
    reset, etc.); we don't want a transient SMTP outage to fail their core
    flow. The caller's contract is "email may take a while or never arrive";
    don't depend on send_email for security guarantees.
    """
    s = get_settings()
    if not s.smtp_host:
        # Dev path. Log the whole body so you can grab reset links from stdout.
        log.warning(
            "[email:stdout] SMTP_HOST unset, NOT sent. to=%s subject=%s\n----- body -----\n%s\n----- /body -----",
            to,
            subject,
            body,
        )
        return

    try:
        if s.smtp_host == RESEND_SMTP_HOST:
            await _send_resend(to=to, subject=subject, body=body, reply_to=reply_to)
        else:
            await asyncio.to_thread(
                _send_sync, to=to, subject=subject, body=body, reply_to=reply_to
            )
        log.info("Sent email to %s (%s)", to, subject)
    except Exception:
        log.exception("Failed to send email to %s (%s)", to, subject)
