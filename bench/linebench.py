#!/usr/bin/env python3
"""Measure whether a repository map points at lines changed by future commits.

This benchmark uses each commit's added source lines as a proxy for edit
locations, then builds the map from the commit's parent tree. It is a useful
regression signal, not a causal measure of whether an agent would solve the
issue. Run it on full histories; shallow clones generally do not provide enough
eligible commits.

    python bench/linebench.py --repo /path/to/repo --commits 40
    python bench/linebench.py --repo ... --budgets 2000,8000,25000
    python bench/linebench.py --repo ... --regions 0,4,12
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sightline import index as I, lines as L, render as R  # noqa: E402

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
SOURCE_EXTENSIONS = (
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".go", ".rs",
    ".java", ".rb", ".php", ".kt", ".swift", ".c", ".h", ".cpp", ".hpp",
)


def _git(repo: Path, *args: str, timeout: int = 60) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
        timeout=timeout, check=True,
    )
    return result.stdout


def changed_spans(repo: Path, commit: str, max_files: int = 40) -> list[L.Span]:
    """Return added/modified source line ranges from a commit diff."""
    diff = _git(repo, "show", "--unified=0", "--format=", commit)
    spans: list[L.Span] = []
    current_path: str | None = None
    touched_files: set[str] = set()
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current_path = line[6:]
            if not current_path.endswith(SOURCE_EXTENSIONS):
                current_path = None
            elif current_path != "/dev/null":
                touched_files.add(current_path)
            if len(touched_files) > max_files:
                return []
            continue
        match = HUNK.match(line)
        if match and current_path:
            start = int(match.group(1))
            count = int(match.group(2) or 1)
            if count:
                spans.append(L.Span(current_path, start, start + count - 1))
    return spans


def commits_touching(repo: Path, limit: int, min_lines: int = 3, max_lines: int = 400) -> list[str]:
    out = _git(repo, "log", f"--max-count={limit * 8}", "--no-merges",
               "--format=%H", "--numstat", timeout=120)
    picked: list[str] = []
    current: str | None = None
    added = 0
    for line in out.splitlines():
        line = line.strip()
        if re.fullmatch(r"[0-9a-f]{40}", line):
            if current and min_lines <= added <= max_lines:
                picked.append(current)
                if len(picked) >= limit:
                    return picked
            current, added = line, 0
            continue
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].isdigit() and parts[2].endswith(SOURCE_EXTENSIONS):
            added += int(parts[0])
    if current and min_lines <= added <= max_lines and len(picked) < limit:
        picked.append(current)
    return picked


def eligible_commits(repo: Path, limit: int, min_lines: int = 3, max_lines: int = 400) -> list[str]:
    """Commits with a changed source file present in both the commit and its parent.

    This filters out lockfile-only, workflow-only, and other commits that the
    cheap numstat scan would otherwise pick but which cannot contribute a
    retrieval score.
    """
    candidates = commits_touching(repo, limit * 4, min_lines, max_lines)
    out: list[str] = []
    for commit in candidates:
        try:
            _git(repo, "rev-parse", f"{commit}^")
            diff = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", commit)
            parents = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r",
                           f"{commit}^", commit).splitlines()
        except (subprocess.SubprocessError, OSError):
            continue
        changed = set(diff) | set(parents)
        if any(name.endswith(SOURCE_EXTENSIONS) and (repo / name).exists() for name in changed):
            out.append(commit)
        if len(out) >= limit:
            break
    return out


def snapshot(repo: Path, commit: str, dest: Path) -> bool:
    """Materialize a parent tree in an isolated git worktree."""
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "--detach", str(dest), commit],
        capture_output=True, text=True, timeout=180,
    )
    return result.returncode == 0


def evaluate(repo: Path, commits: list[str], budgets: list[int], regions: list[int]) -> list[dict]:
    rows: list[dict] = []
    work = Path(tempfile.mkdtemp(prefix="sightline-linebench-"))
    shutil.rmtree(work, ignore_errors=True)
    for commit in commits:
        needed = changed_spans(repo, commit)
        if not needed:
            continue
        parent = _git(repo, "rev-parse", f"{commit}^").strip()
        if not snapshot(repo, parent, work):
            subprocess.run(["git", "-C", str(repo), "worktree", "prune"], capture_output=True)
            continue
        try:
            idx = I.build(str(work), with_cochange=False)
            for budget in budgets:
                for region_lines in regions:
                    text = R.render_map(
                        idx, R.RenderOptions(budget=budget, region_lines=region_lines)
                    )
                    result = L.score(L.emitted_spans(text), needed)
                    rows.append({
                        "commit": commit,
                        "parent": parent,
                        "budget": budget,
                        "region_lines": region_lines,
                        "needed_files": result.needed_files,
                        "needed_lines": result.needed_lines,
                        "emitted_lines": result.emitted_lines,
                        "hit_file": result.hit_file,
                        "line_recall": result.line_recall,
                        "context_efficiency": result.context_efficiency,
                        "index_files": len(idx.files),
                    })
        finally:
            subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(work)],
                           capture_output=True)
            shutil.rmtree(work, ignore_errors=True)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True)
    parser.add_argument("--commits", type=int, default=25)
    parser.add_argument("--budgets", default="2000,8000,25000")
    parser.add_argument("--regions", default="0,4,12",
                        help="source lines to append after each declaration; 0 is the default")
    parser.add_argument("--min-lines", type=int, default=3)
    parser.add_argument("--max-lines", type=int, default=400)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    repo = Path(args.repo).resolve()
    budgets = [int(x) for x in args.budgets.split(",")]
    regions = [int(x) for x in args.regions.split(",")]
    if any(b < 200 for b in budgets) or any(r < 0 for r in regions):
        parser.error("budgets must be >= 200 and region sizes must be >= 0")
    try:
        commits = eligible_commits(repo, args.commits, args.min_lines, args.max_lines)
    except (subprocess.SubprocessError, OSError) as exc:
        print(f"could not read git history: {exc}", file=sys.stderr)
        return 2
    if not commits:
        print(f"no eligible source commits in {repo}; use a non-shallow clone with history", file=sys.stderr)
        return 2

    rows = evaluate(repo, commits, budgets, regions)
    if not rows:
        print("no usable changed source regions found", file=sys.stderr)
        return 2
    print(f"evaluated {len({r['commit'] for r in rows})} commits, "
          f"{len({r['parent'] for r in rows})} parent snapshots")
    print(f"{'budget':>8} {'region':>8} {'recall':>10} {'efficiency':>12} {'hit_file':>10} {'rows':>6}")
    for budget in budgets:
        for region in regions:
            group = [r for r in rows if r["budget"] == budget and r["region_lines"] == region]
            if not group:
                continue
            recall = sum(r["line_recall"] for r in group) / len(group)
            efficiency = sum(r["context_efficiency"] for r in group) / len(group)
            hit = sum(r["hit_file"] for r in group) / len(group)
            print(f"{budget:8d} {region:8d} {recall:9.2%} {efficiency:11.2%} {hit:9.2%} {len(group):6d}")
    if args.json:
        print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
