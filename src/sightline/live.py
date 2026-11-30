"""Stateless mode: answer without a persisted index.

The index exists for two reasons, and only one of them requires storage:

  1. **Avoid re-parsing.** Real, but only matters when the same repo is queried
     repeatedly in one session. A single query does not benefit.
  2. **Global ranking** — PageRank over the whole import graph. This is the one
     thing you genuinely cannot fake from a subtree.

Measured cost of doing it all live (webpack, 53,328 files):

    walk                 1,565 ms
    imports only         4,176 ms
    full extraction     11,043 ms

So a full live pass is too slow to hide. But a SCOPED pass is not: indexing just
`eslint/lib/` takes 128 ms versus 640 ms for the whole repo — 5x faster because it
touches 17% of the files.

Therefore stateless mode is real, with one honest limitation: **the ranking is
computed over the scope you asked for, not the whole repository.** A file outside
`lib/` that imports into `lib/` will not raise its rank. That is a different (and
usually better) answer for a scoped question, and a worse one for "what is central
in this repo."

The rule this module encodes:

    map --focus X     -> stateless is fine, ranking within X is what you want
    map (no focus)    -> needs a whole-repo index, or accept walk+parse per call
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from dataclasses import asdict

from . import extract, graph, index as I


@dataclass
class LiveResult:
    """What a stateless pass produced, and what it cost."""

    index: I.Index
    scope: str
    elapsed_ms: float
    files_scanned: int
    complete: bool  # False when a cap cut the scan short
    note: str = ""


def build_live(
    root: str | Path,
    scope: str | None = None,
    max_files: int = 8_000,
    time_budget_ms: int = 4_000,
) -> LiveResult:
    """Parse on demand, no cache, no artifacts on disk.

    Args:
        root: repository root.
        scope: subdirectory to limit the pass to. Strongly recommended: a whole
            53k-file repo takes ~11s, which is too slow for a tool call.
        max_files: hard cap so one call cannot run away.
        time_budget_ms: soft deadline. When exceeded the pass stops and reports
            `complete=False` rather than returning a silently partial map.

    Returns a LiveResult whose `.complete` flag the caller must surface. A
    truncated scan that looks complete is the failure this whole project is about.
    """
    t0 = time.time()
    root_p = Path(root).resolve()
    base = (root_p / scope).resolve() if scope else root_p

    if not str(base).startswith(str(root_p)):
        raise ValueError(f"scope {scope!r} escapes the repository root")

    files: list[str] = []
    truncated_by_cap = False
    truncated_by_time = False

    for abs_path in I.walk(str(base), max_files=max_files + 1):
        files.append(abs_path)
        if len(files) > max_files:
            files.pop()
            truncated_by_cap = True
            break
        if (time.time() - t0) * 1000 > time_budget_ms:
            truncated_by_time = True
            break

    root_prefix = str(root_p).rstrip("/") + "/"
    records: dict[str, dict] = {}

    for abs_str in files:
        try:
            src = Path(abs_str).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = abs_str[len(root_prefix):] if abs_str.startswith(root_prefix) else abs_str
        lang = extract.EXT_LANG.get(os.path.splitext(abs_str)[1].lower()) or "none"
        info = extract.extract(rel, src, lang)
        try:
            nbytes = os.path.getsize(abs_str)
        except OSError:
            nbytes = 0
        records[rel] = {
            "hash": "",  # stateless: no cache key
            "size": nbytes,
            "language": info.language,
            "loc": info.loc,
            "confidence": info.confidence.value,
            "note": info.note,
            "imports": info.imports,
            "symbols": [asdict(s) for s in info.symbols],
        }

    class _Info:
        def __init__(self, p, imps):
            self.path = p
            self.imports = imps

    infos = {p: _Info(p, r["imports"]) for p, r in records.items()}
    g = graph.resolve_imports(infos, roots=[str(root_p)])
    ranks = graph.pagerank(g)

    parsed = sum(1 for r in records.values() if r["confidence"] != "none")
    idx = I.Index(
        root=str(root_p),
        files=records,
        ranks={k: round(v, 8) for k, v in ranks.items()},
        stats={
            "extractor_version": I.EXTRACTOR_VERSION,
            "files": len(records),
            "loc": sum(r["loc"] for r in records.values()),
            "edges": sum(len(v) for v in g.edges.values()),
            "confidence": {"none": len(records) - parsed},
            "live": True,
            "scope": scope or ".",
        },
    )

    notes = []
    if truncated_by_cap:
        notes.append(f"stopped at the {max_files:,}-file cap")
    if truncated_by_time:
        notes.append(f"stopped at the {time_budget_ms} ms budget")
    if scope:
        notes.append(f"ranked within {scope}/ only, not the whole repository")

    return LiveResult(
        index=idx,
        scope=scope or ".",
        elapsed_ms=(time.time() - t0) * 1000,
        files_scanned=len(records),
        complete=not (truncated_by_cap or truncated_by_time),
        note="; ".join(notes),
    )
