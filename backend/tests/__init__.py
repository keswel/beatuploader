"""Test package setup.

Python runs this before conftest.py (pytest imports it as tests.conftest), so
the config below is in place before any app module reads it.
"""

import asyncio
import os
import sys

# Force a dev-safe config BEFORE app modules import. The tests share the
# settings singleton with the running app and we don't want a developer's
# real .env (with prod-shaped secrets, real DB URL, etc.) to leak into them.
os.environ.setdefault("DEBUG", "true")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-long-enough-to-pass-validation-32+chars")
# Same valid dev Fernet key the app falls back to — silence the warning.
os.environ.setdefault(
    "TOKEN_ENCRYPTION_KEY", "ZGV2LW9ubHktY2hhbmdlLW1lLTMyLWJ5dGVzLWJhc2U="
)
os.environ.setdefault("SMTP_HOST", "")  # logs emails to stdout

# On Windows, force the proactor loop policy at module import — uvicorn does
# this in app.main but pytest invokes test code before main runs.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
