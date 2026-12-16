"""Rules about the code itself, checked by reading the source.

A failure says what to do instead, so whoever hits it can fix it without
asking.
"""

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
_SILENCER = "no" + "qa"  # spelled apart so this file doesn't trip its own check


def _python_files():
    for folder in ("app", "tests", "alembic"):
        yield from (BACKEND / folder).rglob("*.py")


def _lines_matching(pattern: re.Pattern):
    for path in _python_files():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                yield f"{path.relative_to(BACKEND).as_posix()}:{n}: {line.strip()}"


def test_no_lint_silencers():
    hits = list(_lines_matching(re.compile(rf"\b{_SILENCER}\b", re.IGNORECASE)))
    assert not hits, (
        f"`# {_SILENCER}` is banned: fix what ruff reports instead of hiding it. "
        "If a rule is wrong for the whole codebase, change [tool.ruff.lint] in "
        "pyproject.toml, which the owner reviews.\n" + "\n".join(hits)
    )
