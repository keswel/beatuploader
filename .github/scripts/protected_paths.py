"""Print the changed paths that match .github/protected-paths.txt.

Usage: protected_paths.py <file with one changed path per line>
"""

import re
import sys
from pathlib import Path

PATTERNS = Path(__file__).resolve().parent.parent / "protected-paths.txt"


def patterns() -> list[str]:
    lines = PATTERNS.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def to_regex(glob: str) -> re.Pattern:
    """`**/` is any depth (the root too), a trailing `**` everything below,
    `*` anything within one folder."""
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out + r"\Z")


def protected(paths: list[str]) -> list[str]:
    regexes = [to_regex(p) for p in patterns()]
    return [p for p in paths if any(r.match(p) for r in regexes)]


if __name__ == "__main__":
    changed = Path(sys.argv[1]).read_text(encoding="utf-8").split()
    print("\n".join(protected(changed)))
