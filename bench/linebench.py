#!/usr/bin/env python3
"""Measure whether a repository map points at lines changed by future commits.

This benchmark uses each commit's replaced or removed parent lines as a proxy for edit
locations, then builds the map from the commit's parent tree. It is a useful
regression signal, not a causal measure of whether an agent would solve the
issue. Run it on full histories; shallow clones generally do not provide enough
eligible commits.

    python bench/linebench.py --repo /path/to/repo --commits 40
    python bench/linebench.py --repo ... --budgets 2000,8000,25000
    python bench/linebench.py --repo ... --regions 0,4,12 --subjects --json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sightline import index as I, lines as L, render as R  # noqa: E402

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")
SOURCE_EXTENSIONS = (
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py", ".go", ".rs",
    ".java", ".rb", ".php", ".kt", ".swift", ".c", ".h", ".cpp", ".hpp",
)


def _git(repo: Path, *args: str, timeout: int = 60) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, check=True,
    )
    return result.stdout


def changed_spans(repo: Path, commit: str, max_files: int = 40) -> list[L.Span]:
    """Parent coordinates only. Insertions have no pre-existing line to retrieve."""
    diff = _git(repo, "-c", "core.quotePath=false", "diff", "--no-color", "--no-ext-diff",
                "--no-renames", "--diff-filter=M", "--src-prefix=a/", "--unified=0",
                f"{commit}^", commit, "--")
    spans: list[L.Span] = []
    current_path = None
    in_header = False
    touched_files = set()
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            current_path = None
            in_header = True
        elif in_header and line.startswith("--- a/"):
            in_header = False
            name = line[6:].rstrip("\t")
            if name.endswith(SOURCE_EXTENSIONS):
                current_path = name
                touched_files.add(name)
                if len(touched_files) > max_files:
                    return []
        elif current_path and (match := HUNK.match(line)):
            start = int(match.group(1))
            count = int(match.group(2) or 1)
            if count:
                spans.append(L.Span(current_path, start, start + count - 1))
    return spans


def commits_touching(repo: Path, limit: int, min_lines: int = 3, max_lines: int = 400) -> list[str]:
    out = _git(repo, "-c", "core.quotePath=false", "log", f"--max-count={limit * 8}", "--no-merges",
               "--format=%H", "--numstat", "--no-renames", "--diff-filter=M", timeout=120)
    picked: list[str] = []
    current: str | None = None
    removed = 0
    for line in out.splitlines():
        line = line.strip()
        if re.fullmatch(r"[0-9a-f]{40}", line):
            if current and min_lines <= removed <= max_lines:
                picked.append(current)
                if len(picked) >= limit:
                    return picked
            current, removed = line, 0
            continue
        parts = line.split("\t")
        if len(parts) == 3 and parts[1].isdigit() and parts[2].endswith(SOURCE_EXTENSIONS):
            removed += int(parts[1])
    if current and min_lines <= removed <= max_lines and len(picked) < limit:
        picked.append(current)
    return picked


def eligible_commits(repo: Path, limit: int, min_lines: int = 3, max_lines: int = 400) -> list[str]:
    """Select from historical diffs, independent of the current checkout."""
    candidates = commits_touching(repo, limit * 4, min_lines, max_lines)
    out = []
    for commit in candidates:
        if changed_spans(repo, commit):
            out.append(commit)
        if len(out) >= limit:
            break
    return out


def evaluate(repo: Path, commits: list[str], budgets: list[int], regions: list[int],
             subjects: bool = False) -> list[dict]:
    from sightline.locate import locate

    rows = []
    for commit in commits:
        needed = changed_spans(repo, commit)
        if not needed:
            continue
        parent = _git(repo, "rev-parse", f"{commit}^").strip()
        subject = _git(repo, "show", "-s", "--format=%s", commit).strip() if subjects else ""
        with tempfile.TemporaryDirectory(prefix="sightline-linebench-") as temp:
            work = Path(temp) / "parent"
            _git(repo, "worktree", "add", "--detach", str(work), parent, timeout=180)
            try:
                idx = I.build(str(work), with_cochange=False)
                for budget in budgets:
                    def record(mode, region, text, spans):
                        if len(text) > int(budget * R.CHARS_PER_TOKEN):
                            raise ValueError(f"{mode} exceeded budget on {commit}")
                        result = L.score(spans, needed)
                        rows.append({
                            "commit": commit, "parent": parent, "budget": budget,
                            "mode": mode, "region_lines": region,
                            "characters": len(text), "index_files": len(idx.files),
                            **vars(result),
                        })

                    for region in regions:
                        text = R.render_map(idx, R.RenderOptions(budget=budget, region_lines=region))
                        record("map", region, text, L.emitted_spans(text))
                    if subjects:
                        for mode in ("unranked", "locate"):
                            try:
                                result = locate(idx, subject, budget, ranked=mode == "locate")
                            except ValueError as exc:
                                # Keep unsupported queries in the denominator as misses.
                                print(f"{commit}: {exc}", file=sys.stderr)
                                record(mode, None, "", [])
                            else:
                                record(mode, None, result.text, result.spans)
            finally:
                _git(repo, "worktree", "remove", "--force", str(work))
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
    parser.add_argument("--subjects", action="store_true",
                        help="also test locate and path-order matches with hindsight commit subjects")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    repo = Path(args.repo).resolve()
    try:
        budgets = [int(x) for x in args.budgets.split(",")]
        regions = [int(x) for x in args.regions.split(",")]
    except ValueError:
        parser.error("budgets and regions must be comma-separated integers")
    if args.commits < 1 or not 1 <= args.min_lines <= args.max_lines:
        parser.error("commits and parent line limits must be positive and ordered")
    if any(not 200 <= b <= 200000 for b in budgets) or any(r < 0 for r in regions):
        parser.error("budgets must be 200..200000 and region sizes must be >= 0")
    try:
        if _git(repo, "rev-parse", "--is-shallow-repository").strip() == "true":
            print("warning: shallow clone, incomplete history", file=sys.stderr)
        commits = eligible_commits(repo, args.commits, args.min_lines, args.max_lines)
    except (subprocess.SubprocessError, OSError) as exc:
        print(f"could not read git history: {exc}", file=sys.stderr)
        return 2
    if not commits:
        print(f"no eligible source commits in {repo}; use a non-shallow clone with history", file=sys.stderr)
        return 2

    rows = evaluate(repo, commits, budgets, regions, args.subjects)
    if not rows:
        print("no usable changed source regions found", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    print(f"evaluated {len({r['commit'] for r in rows})} commits (parent coordinates)")
    if args.subjects:
        print("locate and unranked use commit subjects (hindsight), map has no task input")
    print(f"{'budget':>8} {'method':>12} {'recall':>10} {'efficiency':>12} {'hit_file':>10} {'rows':>6}")
    for budget in budgets:
        methods = [("map", r) for r in regions]
        if args.subjects:
            methods.extend([("unranked", None), ("locate", None)])
        for mode, region in methods:
            group = [r for r in rows if r["budget"] == budget and r["mode"] == mode
                     and r["region_lines"] == region]
            recall = sum(r["line_recall"] for r in group) / len(group)
            efficiency = sum(r["context_efficiency"] for r in group) / len(group)
            hit = sum(r["hit_file"] for r in group) / len(group)
            label = mode if region is None else f"map+{region}"
            print(f"{budget:8d} {label:>12} {recall:9.2%} {efficiency:11.2%} {hit:9.2%} {len(group):6d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
