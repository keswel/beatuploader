"""The harness plan's weekly numbers: merged PRs, reverts, escaped bugs and
review catches, per ISO week. Decides when a review tier can be lightened.

Usage (repo root, `gh` signed in):  python tools/harness_metrics.py [weeks]

- Merged PRs: PRs merged into main.
- Reverts: commits on main whose subject starts with "Revert".
- Escaped bugs: issues labelled `escaped-bug`, by when they were opened.
- Review catches: issues labelled `review-catch`, by when they were opened.
"""

import json
import subprocess
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta


def _gh(*args: str) -> list[dict]:
    out = subprocess.run(["gh", *args], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def _week(when: str) -> str:
    """ISO week of a GitHub or git timestamp, as 2026-W51."""
    year, week, _ = datetime.fromisoformat(when.replace("Z", "+00:00")).isocalendar()
    return f"{year}-W{week:02d}"


def _counts(weeks: int) -> tuple[list[str], dict[str, Counter]]:
    today = datetime.now(UTC).date()
    labels = sorted(
        {_week((today - timedelta(weeks=n)).isoformat() + "T00:00:00Z") for n in range(weeks)}
    )
    since = (today - timedelta(weeks=weeks)).isoformat()

    merged = _gh(
        "pr", "list", "--state", "merged", "--base", "main", "--limit", "1000",
        "--search", f"merged:>={since}", "--json", "mergedAt",
    )
    log = subprocess.run(
        ["git", "log", "origin/main", f"--since={since}", "--format=%cI%x09%s"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()

    def issues(label: str) -> list[dict]:
        return _gh(
            "issue", "list", "--state", "all", "--label", label, "--limit", "1000",
            "--search", f"created:>={since}", "--json", "createdAt",
        )

    counts = {
        "Merged PRs": Counter(_week(p["mergedAt"]) for p in merged),
        "Reverts": Counter(
            _week(line.split("\t", 1)[0])
            for line in log
            if line.split("\t", 1)[1].startswith("Revert")
        ),
        "Escaped bugs": Counter(_week(i["createdAt"]) for i in issues("escaped-bug")),
        "Review catches": Counter(_week(i["createdAt"]) for i in issues("review-catch")),
    }
    return labels, counts


def report(weeks: int = 8) -> str:
    labels, counts = _counts(weeks)
    rows = ["| Week | " + " | ".join(counts) + " |", "|---" * (len(counts) + 1) + "|"]
    for week in labels:
        rows.append(f"| {week} | " + " | ".join(str(c[week]) for c in counts.values()) + " |")
    totals = {name: sum(c[w] for w in labels) for name, c in counts.items()}
    rows.append("| **Total** | " + " | ".join(f"**{t}**" for t in totals.values()) + " |")
    merged = totals["Merged PRs"]
    if merged:
        rows.append("")
        rows.append(
            f"Per merged PR: {totals['Reverts'] / merged:.1%} reverted, "
            f"{totals['Escaped bugs'] / merged:.1%} escaped bugs, "
            f"{totals['Review catches'] / merged:.1%} review catches."
        )
    return f"Harness metrics, last {weeks} weeks (to {date.today()}):\n\n" + "\n".join(rows)


if __name__ == "__main__":
    print(report(int(sys.argv[1]) if len(sys.argv) > 1 else 8))
