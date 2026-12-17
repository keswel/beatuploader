"""Throwaway probe for PR #195: a Windows-only test with no skipif. backend-linux must fail on it."""
import subprocess


def test_windows_only_constant_without_skipif():
    assert subprocess.CREATE_NO_WINDOW == 0x08000000
