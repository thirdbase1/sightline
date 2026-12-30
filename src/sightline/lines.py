"""Line-level retrieval metrics.

File-level hit rate is the wrong instrument. SWE-Explore (arXiv 2606.07297)
measured which upstream metric predicts whether a patch actually lands, with a
fixed downstream patcher, and got:

    Context Efficiency   r = 0.950
    HitFile              r = 0.925
    nDCG@500             r = 0.921
    Rec@100              rho = 0.845

and, critically:

    general coding agents reach HitFile ~= 1.0
    but line recall only 0.14-0.19

So a tool that names the right file has demonstrated almost nothing: every agent
does that. What separates a good context provider is whether the *lines* it emits
are the lines that need changing.

This module implements the metrics that discriminate, so the benchmark can stop
reporting a saturated number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Span:
    """An inclusive 1-based line range in a file."""

    path: str
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start > self.end:
            self.start, self.end = self.end, self.start

    def __len__(self) -> int:
        return self.end - self.start + 1

    def overlaps(self, other: "Span") -> bool:
        return self.path == other.path and self.start <= other.end and other.start <= self.end

    def intersection(self, other: "Span") -> int:
        if not self.overlaps(other):
            return 0
        return max(0, min(self.end, other.end) - max(self.start, other.start) + 1)


def merge(spans: list[Span]) -> list[Span]:
    """Collapse overlapping or adjacent spans in the same file."""
    by_file: dict[str, list[Span]] = {}
    for s in spans:
        by_file.setdefault(s.path, []).append(s)

    out: list[Span] = []
    for path, group in by_file.items():
        group.sort(key=lambda s: s.start)
        cur = group[0]
        for nxt in group[1:]:
            if nxt.start <= cur.end + 1:
                cur = Span(path, cur.start, max(cur.end, nxt.end))
            else:
                out.append(cur)
                cur = nxt
        out.append(cur)
    return out


# Declaration marker per language, used to derive a span from a symbol's start
# line when the extractor only records where the declaration begins.
_DECL = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function|class|interface|type|enum|const|let|var|def|func|fn|"
    r"struct|trait|impl|public|private|protected|static|module|object)\b"
)


def symbol_span(source: str, start_line: int) -> Span:
    """Estimate the line range a declaration occupies, from its start line.

    Deliberately conservative: a declaration ends at the last line whose
    indentation is deeper than the declaration's own (or at the next declaration
    at the same or lower indentation). This is a heuristic, and it is why the
    metric reports recall@budget rather than claiming exact boundaries.
    """
    lines = source.split("\n")
    if not 1 <= start_line <= len(lines):
        return Span("", start_line, start_line)

    def indent(text: str) -> int:
        return len(text) - len(text.lstrip())

    base = indent(lines[start_line - 1])
    last = start_line
    for i in range(start_line, len(lines)):
        text = lines[i]
        if not text.strip():
            continue
        ind = indent(text)
        if ind <= base and (_DECL.match(text) or ind == base):
            break
        last = i + 1
    return Span("", start_line, last)


def emitted_spans(map_text: str) -> list[Span]:
    """Parse the spans a rendered map actually names.

    The map format is:

        lib/rules/utils/
          ast-utils.js [3069]
            13: const esutils
            14: const espree
    """
    spans: list[Span] = []
    current_file: str | None = None
    directory = ""

    dir_re = re.compile(r"^([^\s#].*)/$")             # "tests/" at column 0
    file_re = re.compile(r"^ {2}(\S.*\.\w+) \[(\d+)\]$")  # "  util.py [356]"
    decl_re = re.compile(r"^ {4}(\d+): ")             # declaration header
    region_re = re.compile(r"^ {6}(\d+): ")            # opt-in body context

    for line in map_text.split("\n"):
        m = dir_re.match(line)
        if m:
            current_file = None
            directory = m.group(1).rstrip("/")
            if directory == ".":
                directory = ""
            continue
        m = file_re.match(line)
        if m:
            name = m.group(1)
            # A file entry ends the directory context only for that file; the
            # directory keeps applying to later siblings.
            current_file = f"{directory}/{name}" if directory else name
            continue
        m = decl_re.match(line) or region_re.match(line)
        if m and current_file is not None:
            ln = int(m.group(1))
            spans.append(Span(current_file, ln, ln))

    return spans


@dataclass
class RetrievalScore:
    """The metrics SWE-Explore found predictive."""

    hit_file: float = 0.0          # did any correct file appear (saturates near 1)
    line_recall: float = 0.0       # of need-to-change lines, how many were emitted
    context_efficiency: float = 0.0  # emitted lines that were on target
    emitted_lines: int = 0
    needed_lines: int = 0
    found_files: int = 0
    needed_files: int = 0

    def report(self) -> str:
        return (
            f"hit_file {self.hit_file:5.1%}  "
            f"line_recall {self.line_recall:5.1%}  "
            f"efficiency {self.context_efficiency:5.1%}  "
            f"({self.emitted_lines} emitted, {self.needed_lines} needed)"
        )


def score(emitted: list[Span], needed: list[Span]) -> RetrievalScore:
    """Score emitted context against the lines that actually needed changing.

    `context_efficiency` is on-target emitted lines divided by total emitted
    lines. It penalises dumping whole files, which is the failure mode a
    token-budget map exists to avoid - and it is the metric with the highest
    correlation to whether a patch lands.
    """
    emitted = merge(emitted)
    needed = merge(needed)

    emitted_lines = sum(len(s) for s in emitted)
    needed_lines = sum(len(s) for s in needed)

    hit_lines = 0
    for n in needed:
        for e in emitted:
            hit_lines += n.intersection(e)

    files_emitted = {s.path for s in emitted if s.path}
    files_needed = {s.path for s in needed if s.path}
    found = len(files_emitted & files_needed)

    return RetrievalScore(
        hit_file=(found / len(files_needed)) if files_needed else 0.0,
        line_recall=(hit_lines / needed_lines) if needed_lines else 0.0,
        context_efficiency=(hit_lines / emitted_lines) if emitted_lines else 0.0,
        emitted_lines=emitted_lines,
        needed_lines=needed_lines,
        found_files=found,
        needed_files=len(files_needed),
    )


def budget_curve(
    render_fn, budgets: list[int], emitted_for, needed: list[Span]
) -> list[tuple[int, RetrievalScore]]:
    """Sweep the budget and return the recall curve.

    A single budget point cannot distinguish a tool that happens to be lucky at
    2,000 tokens from one whose recall rises monotonically. The literature
    reports curves; a single number is a claim without a shape.
    """
    out: list[tuple[int, RetrievalScore]] = []
    for b in budgets:
        text = render_fn(b)
        sp = emitted_for(text)
        out.append((b, score(sp, needed)))
    return out
