"""Run every check CI runs, the way CI runs them, and say what failed.

    python tools/check_all.py                    # everything (npm run check)
    python tools/check_all.py backend frontend   # some groups

CI's jobs call this same script, one group each, so a green run here means
the same checks passed. A check whose tool isn't installed is reported as not
run, never as passed. A Windows-only check off Windows is reported as not run
there and doesn't fail the run: CI runs it on Windows.
"""

import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND, FRONTEND, DESKTOP = REPO / "backend", REPO / "frontend", REPO / "desktop" / "src-tauri"

# The backend's own venv when there is one (dev machines); CI installs into
# the Python that runs this script.
_venv = BACKEND / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
PYTHON = str(_venv) if _venv.exists() else sys.executable

GROUPS = {
    "backend": [
        ("ruff", BACKEND, [PYTHON, "-m", "ruff", "check", "."]),
        ("pytest", BACKEND, [PYTHON, "-m", "pytest", "tests/", "-q"]),
    ],
    "frontend": [
        ("eslint", FRONTEND, ["npx", "eslint", "."]),
        ("vitest", FRONTEND, ["npm", "test"]),
        ("website build", FRONTEND, ["npm", "run", "build"]),
        ("desktop build", FRONTEND, ["npm", "run", "build:desktop"]),
        ("no analytics in the desktop build", FRONTEND, ["node", "scripts/check-no-analytics.mjs"]),
    ],
    "desktop": [
        ("cargo check", DESKTOP, ["cargo", "check"]),
    ],
}

# The shell is a Windows app: off Windows its crate needs GTK and then fails on
# `cfg(windows)` code, so a red there would say nothing about the change.
WINDOWS_ONLY = {"cargo check"}


def run(name: str, cwd: Path, command: list[str]) -> tuple[str, float]:
    if name in WINDOWS_ONLY and sys.platform != "win32":
        print(f"  {name}: NOT RUN (Windows-only; CI runs it on Windows)", flush=True)
        return "windows only", 0.0
    tool = shutil.which(command[0]) or (command[0] if Path(command[0]).exists() else None)
    if tool is None:
        print(f"  {name}: NOT RUN ({command[0]} isn't installed)", flush=True)
        return "not run", 0.0
    start = time.monotonic()
    result = subprocess.run([tool, *command[1:]], cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    took = time.monotonic() - start
    if result.returncode == 0:
        print(f"  {name}: ok ({took:.0f}s)", flush=True)
        return "ok", took
    print(f"  {name}: FAILED ({took:.0f}s)", flush=True)
    output = (result.stdout + result.stderr).strip().splitlines()
    print("\n".join("      " + line for line in output[-60:]), flush=True)
    return "failed", took


def main(groups: list[str]) -> int:
    unknown = [g for g in groups if g not in GROUPS]
    if unknown:
        print(f"Unknown group(s) {unknown}; choose from {list(GROUPS)}")
        return 2
    results = []
    for group in groups or list(GROUPS):
        print(f"{group}:", flush=True)
        results += [(f"{group}: {name}", *run(name, cwd, cmd)) for name, cwd, cmd in GROUPS[group]]
    bad = [(name, status) for name, status, _ in results if status not in ("ok", "windows only")]
    elsewhere = [name for name, status, _ in results if status == "windows only"]
    print()
    if not bad:
        ran = len(results) - len(elsewhere)
        print(f"All {ran} checks passed." if ran > 1 else "The check passed." if ran else "No check ran.")
        if elsewhere:
            print(f"Not run here (Windows-only): {', '.join(elsewhere)}.")
        return 0
    print(f"{len(bad)} of {len(results)} checks didn't pass:")
    for name, status in bad:
        print(f"  {name}: {status}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
