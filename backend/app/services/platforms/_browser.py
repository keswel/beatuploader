"""Playwright browser helpers for the BeatStars Playwright fallback.

Uses the **sync** Playwright API, run in a thread via asyncio.to_thread. Don't
switch to async Playwright. Chromium is a subprocess, which on Windows needs the
Proactor event loop that app/main.py sets before anything else is imported.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

try:
    from playwright.sync_api import Browser, BrowserContext, sync_playwright
except ImportError:  # desktop build ships without Playwright (BEATSTARS_USE_HTTP only)
    sync_playwright = None  # type: ignore[assignment]

# Cap concurrent browsers. Each Chromium uses ~300MB RAM.
_browser_semaphore = threading.Semaphore(3)

# A normal desktop Chrome User-Agent; the default one says 'HeadlessChrome'.
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@contextmanager
def browser_session(
    *,
    storage_state: dict[str, Any] | None = None,
    headless: bool = True,
) -> Iterator[tuple[Browser, BrowserContext]]:
    """Yield a Playwright Browser + Context.

    Pass storage_state (cookies + localStorage) to restore a saved session;
    read the new one afterwards with context.storage_state().
    """
    if sync_playwright is None:
        raise RuntimeError("Playwright isn't installed — set BEATSTARS_USE_HTTP=true")
    with _browser_semaphore, sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                # Standard flags to shrink headless Chromium in a container.
                # --disable-dev-shm-usage matters most: Docker gives /dev/shm
                # only 64MB, and Chromium crashes when it fills, so this moves
                # shared memory to /tmp. The rest turn off unused subsystems.
                # Don't add --single-process/--no-zygote: they made BeatStars'
                # Angular app hang on a small host.
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-software-rasterizer",
                "--disable-extensions",
                "--disable-background-networking",
                "--disable-default-apps",
                "--disable-sync",
                "--mute-audio",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        )
        try:
            context = browser.new_context(
                user_agent=_USER_AGENT,
                viewport={"width": 1366, "height": 800},
                locale="en-US",
                storage_state=storage_state,
            )
            context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
            )
            try:
                yield browser, context
            finally:
                context.close()
        finally:
            browser.close()


def serialize_storage_state(state: dict[str, Any]) -> str:
    return json.dumps(state)


def deserialize_storage_state(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    return json.loads(raw)
