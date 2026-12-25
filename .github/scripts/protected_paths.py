"""What in a PR needs the owner's review.

    protected_paths.py <changed paths file>
        the changed paths that match .github/protected-paths.txt
    protected_paths.py --weakened <name-status file> <unified diff file>
        tests the PR weakens: a test file deleted or moved out of the tests,
        or a test file left with fewer assertions than before
"""

import re
import sys
from collections import Counter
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


TEST_FILE = re.compile(r"(?:backend/tests/.+\.py|frontend/src/.+\.test\.tsx?)\Z")
ASSERTION = re.compile(r"\s*(?:await\s+)?(?:assert\b|expect\(|(?:with\s+)?pytest\.raises\b)")


def weakened_tests(name_status: str, diff: str) -> list[str]:
    """Tests are checks too: deleting one, or an assertion in one, loosens a
    check without touching a protected path. A replaced assertion (one line
    removed, one added) doesn't count."""
    reasons = []
    for line in name_status.splitlines():
        status, *paths = line.split("\t")
        if status.startswith("D") and TEST_FILE.match(paths[0]):
            reasons.append(f"deletes {paths[0]}")
        elif status.startswith("R") and TEST_FILE.match(paths[0]) and not TEST_FILE.match(paths[1]):
            reasons.append(f"moves {paths[0]} out of the tests ({paths[1]})")

    removed, added, current = Counter(), Counter(), None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            current = line[len("+++ b/"):] if line.startswith("+++ b/") else None
        elif line.startswith("--- "):
            continue
        elif current and TEST_FILE.match(current) and line[:1] in "+-":
            if ASSERTION.match(line[1:]):
                (removed if line[0] == "-" else added)[current] += 1
    for path in sorted(removed):
        if removed[path] > added[path]:
            reasons.append(f"{path}: {removed[path] - added[path]} fewer assertions")
    return reasons


if __name__ == "__main__":
    if sys.argv[1] == "--weakened":
        name_status, diff = (Path(a).read_text(encoding="utf-8") for a in sys.argv[2:4])
        found = weakened_tests(name_status, diff)
    else:
        found = protected(Path(sys.argv[1]).read_text(encoding="utf-8").split())
    # Nothing found prints nothing: the workflow labels on any output.
    for line in found:
        print(line)
