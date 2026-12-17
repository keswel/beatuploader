"""The sidecar opens the browser outside the shell's kill-on-close job, so
quitting or updating Beatuploader never closes the producer's browser."""
import subprocess
import webbrowser

import pytest

from app import desktop


@pytest.fixture(autouse=True)
def _windows_creation_flags(monkeypatch):
    # Windows-only constants; their real values let these tests run on any OS.
    monkeypatch.setattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000, raising=False)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)


def test_the_browser_is_opened_outside_the_shells_job(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda argv, **kw: calls.append((argv, kw)))

    assert desktop._BrowserOutsideTheJob("beatuploader").open("https://example.com/?a=1&b=2")

    ((argv, kw),) = calls
    assert argv == ["rundll32.exe", "url.dll,FileProtocolHandler", "https://example.com/?a=1&b=2"]
    assert kw["creationflags"] & subprocess.CREATE_BREAKAWAY_FROM_JOB
    assert kw["stdin"] == subprocess.DEVNULL


def test_a_job_that_forbids_leaving_it_still_opens_the_browser(monkeypatch):
    def refuse(argv, **kw):
        raise PermissionError("Access is denied")

    opened = []
    monkeypatch.setattr(desktop.subprocess, "Popen", refuse)
    monkeypatch.setattr(desktop.os, "startfile", opened.append, raising=False)

    assert desktop._BrowserOutsideTheJob("beatuploader").open("https://example.com/")
    assert opened == ["https://example.com/"]


def test_a_browser_the_developer_set_still_wins(monkeypatch):
    registered = []
    monkeypatch.setenv("BROWSER", "logurl")
    monkeypatch.setattr(webbrowser, "register", lambda *a, **kw: registered.append(a))
    desktop._open_browsers_outside_the_job()
    assert registered == []

    monkeypatch.delenv("BROWSER")
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    desktop._open_browsers_outside_the_job()
    assert [a[0] for a in registered] == ["beatuploader"]
