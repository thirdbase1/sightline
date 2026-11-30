#!/usr/bin/env python3
"""Line-level benchmark: does the map name the lines that actually change?

The 29-question benchmark scores "did the right file appear". SWE-Explore measured
that metric saturating near 1.0 for every general coding agent, and line recall at
0.14-0.19. So that benchmark cannot distinguish a good context provider from a
mediocre one.

This one can, because the target is real:

    for a commit in git history
      the lines it changed are the ground truth
      ask the map to orient on the repo at the PARENT commit
      measure how many of those changed lines the map named

That is the honest question. An agent given this map before the commit would
have known where to look.

    python3 bench/linebench.py --repo /path/to/repo --commits 40
    python3 bench/linebench.py --repo ... --budgets 2000,8000,25000
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sightline import index as I, lines as L, render as R  # noqa: E402

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def changed_spans(repo: Path, commit: str, max_files: int = 40) -> list[L.Span]:
    """Lines the commit added, per file. Ground truth, from git itself."""
    try:
        diff = subprocess.run(
            ["git", "-C", str(repo), "show", "--unified=0", "--format=", commit],
            capture_output=True, text=True, timeout=60,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return []

    spans: list[L.Span] = []
    path: str | None = None
    for line in diff.split("\n"):
        if line.startswith("+++ b/"):
            path = line[6:]
            if len({s.path for s in spans}) > max_files:
                break
            continue
        m = HUNK.match(line)
        if m and path:
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) is not None else 1
            if count == 0:
                continue  # pure deletion: no line exists to retrieve
            spans.append(L.Span(path, start, start + count - 1))
    return spans


def commits_touching(repo: Path, limit: int, min_lines: int = 3, max_lines: int = 400) -> list[str]:
    """Commits that changed a plausible amount of source. Skips merges and churn."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "log", f"--max-count={limit * 6}",
             "--no-merges", "--format=%H", "--numstat"],
            capture_output=True, text=True, timeout=120,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return []

    picked: list[str] = []
    cur: str | None = None
    added = 0
    for line in out.split("\n"):
        line = line.strip()
        if re.fullmatch(r"[0-9a-f]{40}", line):
            if cur and min_lines <= added <= max_lines:
                picked.append(cur)
                if len(picked) >= limit:
                    return picked
            cur, added = line, 0
            continue
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].isdigit() and parts[2].endswith(
                (".ts", ".tsx", ".js", ".jsx", ".py", ".go", ".rs", ".java",
                 ".rb", ".php", ".kt", ".swift", ".c", ".h", ".cpp")):
            added += int(parts[0])
    if cur and min_lines <= added <= max_lines and len(picked) < limit:
        picked.append(cur)
    return picked


def snapshot(repo: Path, commit: str, dest: Path) -> bool:
    """Materialise the tree at a commit, so the map sees what the agent saw."""
    try:
        subprocess.run(["rm", "-rf", str(dest)], capture_output=True)
        dest.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "--detach", str(dest), commit],
            capture_output=True, text=True, timeout=180,
        )
        return r.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--commits", type=int, default=25)
    ap.add_argument("--budgets", default="2000,8000,25000")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    budgets = [int(b) for b in args.budgets.split(",")]
    picks = commits_touching(repo, args.commits)
    if not picks:
        print(f"no usable commits in {repo} (need non-merge commits with source "
              f"changes; shallow clones have none)", file=sys.stderr)
        return 2

    print(f"{len(picks)} commits, {len(budgets)} budgets\n", flush=True)
    print(f"{'commit':9s} {'files':>6s} {'need':>6s} " +
          " ".join(f"{'b=' + str(b):>22s}" for b in budgets))
    print("-" * (24 + 23 * len(budgets)))

    rows: list[dict] = []
    work = Path("/tmp/sightline-linebench")

    for commit in picks:
        needed = changed_spans(repo, commit)
        if not needed:
            continue
        parent = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", f"{commit}^"],
            capture_output=True, text=True,
        ).stdout.strip()
        if not parent:
            continue

        if not snapshot(repo, parent, work):
            continue

        try:
            idx = I.build(str(work), with_cochange=False)
            cells = []
            row = {"commit": commit[:9],
                   "files": len({s.path for s in needed}),
                   "needed_lines": sum(len(s) for s in needed)}
            for b in budgets:
                text = R.render_map(idx, R.RenderOptions(budget=b))
                got = L.emitted_spans(text)
                sc = L.score(got, needed)
                row[f"b{b}"] = {
                    "recall": round(sc.line_recall, 4),
                    "eff": round(sc.context_efficiency, 4),
                    "hit": round(sc.hit_file, 4),
                }
                cells.append(f"r{sc.line_recall:5.1%} e{sc.context_efficiency:5.1%}")
            rows.append(row)
            print(f"{commit[:9]} {row['files']:6d} {row['needed_lines']:6d} " +
                  " ".join(f"{c:>22s}" for c in cells), flush=True)
        finally:
            subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force",
                            str(work)], capture_output=True)
            subprocess.run(["rm", "-rf", str(work)], capture_output=True)

    if not rows:
        print("no results", file=sys.stderr)
        return 2

    print("\n=== aggregate ===")
    print(f"{'budget':>8s} {'line recall':>12s} {'efficiency':>12s} {'hit_file':>10s}")
    for b in budgets:
        key = f"b{b}"
        n = len(rows)
        rec = sum(r[key]["recall"] for r in rows) / n
        eff = sum(r[key]["eff"] for r in rows) / n
        hit = sum(r[key]["hit"] for r in rows) / n
        print(f"{b:>8d} {rec:>11.1%} {eff:>12.1%} {hit:>10.1%}")

    print("\nhit_file saturating while line recall stays low is the SWE-Explore "
          "finding reproduced: naming the right file is not the same as naming "
          "the right lines.")

    if args.json:
        print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
