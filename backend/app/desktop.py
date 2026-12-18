"""Desktop sidecar entrypoint.

The Tauri shell (desktop/src-tauri) launches this — as the PyInstaller-built
`beatuploader-backend.exe` in a release, or `python -m app.desktop` in dev —
with:

  BEATUPLOADER_PORT     loopback port to bind (picked free by the shell)
  BEATUPLOADER_SESSION  per-launch API secret (see main.LocalSessionMiddleware)
  YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET   Google "Desktop app" OAuth client,
                        baked into the shell at build time
  SANDBOX=1, DATA_DIR, SANDBOX_FAIL   `beatuploader --sandbox`: fake platforms
                        in their own data folder (app/sandbox.py)

and keeps our stdin open. When the shell exits — even if it crashes — stdin
hits EOF and we exit too, so a backend is never orphaned holding the port or
the install dir's file locks (which would break the auto-updater).
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path


def _bundle_dir() -> Path:
    # PyInstaller unpacks data files under sys._MEIPASS; in dev it's the repo.
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def _configure_env() -> None:
    port = os.environ.get("BEATUPLOADER_PORT")
    session = os.environ.get("BEATUPLOADER_SESSION")
    if not port or not session:
        sys.exit("app.desktop must be launched by the Beatuploader shell")

    os.environ["LOCAL_MODE"] = "true"
    os.environ["LOCAL_PORT"] = port
    os.environ["LOCAL_SESSION_TOKEN"] = session
    os.environ.setdefault("DEBUG", "false")
    # An env var beats a dev .env; the desktop build ships without Playwright.
    os.environ.setdefault("BEATSTARS_USE_HTTP", "true")

    if not os.environ.get("FRONTEND_DIST_DIR"):
        bundled = _bundle_dir() / "frontend_dist"
        dev = _bundle_dir().parent / "frontend" / "dist-desktop"
        os.environ["FRONTEND_DIST_DIR"] = str(bundled if bundled.is_dir() else dev)


def _configure_logging(data_dir: Path) -> None:
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        log_dir / "backend.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    # These log every request URL at INFO. Some URLs are credentials (BeatStars'
    # pre-signed upload links carry an AWS token and signature; YouTube's
    # resumable upload links), and producers may share this file. Their
    # warnings and errors still come through.
    for name in _URL_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


_URL_LOGGERS = ("httpx", "httpcore", "googleapiclient", "google_auth_httplib2")


def _write_sandbox_info(settings) -> Path:
    """Where an agent finds the sandbox's port and session secret, in its own
    folder. Removed when the shell goes, so a stale one never points at
    another program on that port."""
    path = Path(settings.data_dir) / "sandbox.json"
    path.write_text(
        json.dumps(
            {
                "url": f"http://127.0.0.1:{settings.local_port}",
                "session": settings.local_session_token,
                "data_dir": settings.data_dir,
                "pid": os.getpid(),
            }
        ),
        encoding="utf-8",
    )
    return path


def _exit_when_parent_dies(cleanup: Path | None = None) -> None:
    def watch() -> None:
        # However the read ends (EOF, a closed or broken pipe), end the process.
        try:
            while sys.stdin.read(1024):
                pass
        finally:
            if cleanup is not None:
                cleanup.unlink(missing_ok=True)
            os._exit(0)

    if sys.stdin is not None:
        threading.Thread(target=watch, name="parent-watchdog", daemon=True).start()


class _BrowserOutsideTheJob(webbrowser.BaseBrowser):
    """The default browser, started outside the shell's Job Object.

    The shell runs the sidecar in a kill-on-close job, so whatever it starts
    (ffmpeg, an FL Studio it opened) ends with it. A browser it starts
    because none was running must not: quitting or updating Beatuploader
    would close it, with the producer's tabs. rundll32 leaves the job and
    opens the URL from outside it."""

    def open(self, url: str, new: int = 0, autoraise: bool = True) -> bool:
        try:
            subprocess.Popen(
                ["rundll32.exe", "url.dll,FileProtocolHandler", url],
                creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB | subprocess.CREATE_NO_WINDOW,
                # Not our stdin: that pipe is the shell's lifeline.
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            # Started inside a job that forbids leaving it (not the shell's).
            logging.getLogger(__name__).warning("Opening the browser from inside the job")
            os.startfile(url)  # type: ignore[attr-defined]
        return True


def _open_browsers_outside_the_job() -> None:
    # A BROWSER the developer set (the verify skill's URL logger) still wins.
    if sys.platform == "win32" and not os.environ.get("BROWSER"):
        webbrowser.register(
            "beatuploader", None, _BrowserOutsideTheJob("beatuploader"), preferred=True
        )


def main() -> None:
    _configure_env()

    from app.config import get_settings
    from app.sandbox import SandboxRefused

    try:
        settings = get_settings()
        if settings.sandbox:
            from app.services.platforms import sandbox

            sandbox.load_modes(settings.sandbox_fail)
    except (SandboxRefused, ValueError) as exc:
        sys.exit(f"Beatuploader sandbox: {exc}")
    _configure_logging(Path(settings.data_dir))
    _exit_when_parent_dies(_write_sandbox_info(settings) if settings.sandbox else None)
    _open_browsers_outside_the_job()

    import uvicorn

    from app.main import app

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=settings.local_port,
        log_config=None,  # keep our file handler; uvicorn logs propagate to root
        access_log=False,
    )


if __name__ == "__main__":
    main()
