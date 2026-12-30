"""Task-guided, bounded retrieval of numbered source excerpts."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .extract import EXT_LANG
from .index import MAX_FILE_BYTES, Index
from .lines import Span
from .render import CHARS_PER_TOKEN

MAX_BYTES = 32 * 1024 * 1024
MAX_FILES = 3000
MAX_LINES = 600_000
MAX_HITS = 50_000
RADIUS = 3
_WORD = re.compile(r"[^\W_]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_STOP = set("""
    a an and are as at be by can do does for from how i in is it of on or that
    the this to with where why when what which should fix add update change
    remove support use make allow handle prevent improve ensure
""".split())


def terms(text: str) -> set[str]:
    """Keep camelCase identifiers whole as well as their constituent words."""
    words = set()
    for word in _WORD.findall(text):
        words.add(word.casefold())
        words.update(part.casefold() for part in _CAMEL.split(word))
    return words


@dataclass
class Result:
    text: str
    spans: list[Span]
    scanned: int
    total: int
    truncated: bool


def _read(root: Path, path: str, remaining: int) -> bytes | None:
    try:
        source = root / path
        if (not path.isprintable() or source != source.resolve(strict=True)
                or not source.is_relative_to(root) or not source.is_file()):
            return None
        limit = min(remaining, MAX_FILE_BYTES)
        if source.stat().st_size > limit:
            return None
        with source.open("rb") as f:
            return f.read(limit + 1)
    except (OSError, ValueError, RuntimeError):
        return None


def _scan(idx: Index, query: set[str], scope: str):
    root = Path(idx.root).resolve()
    paths = [p for p in idx.files if Path(p).suffix.lower() in EXT_LANG
             and (not scope or p == scope or p.startswith(scope + "/"))]

    def priority(path):
        # Prioritise likely files before applying the scan cap.
        names = " ".join(s["name"] for s in idx.files[path]["symbols"])
        return (-len(query & terms(path + " " + names)), -idx.ranks.get(path, 0), path)

    remaining = MAX_BYTES
    lines_left = MAX_LINES
    hits_left = MAX_HITS
    scanned = 0
    matches = {}
    frequency = Counter()
    total_size = sum(idx.files[p].get("size", 0) for p in paths)
    if len(paths) > MAX_FILES or total_size > MAX_BYTES:
        paths.sort(key=priority)
    else:
        paths.sort()
    for path in paths[:MAX_FILES]:
        if min(remaining, lines_left, hits_left) <= 0:
            break
        data = _read(root, path, remaining)
        if data is None:
            continue
        remaining -= len(data)
        if remaining < 0 or len(data) > MAX_FILE_BYTES or b"\0" in data:
            continue
        count = data.count(b"\n") + int(not data.endswith(b"\n"))
        if count > lines_left:
            continue
        lines_left -= count
        scanned += 1
        text = data.decode("utf-8", errors="replace")
        folded = text.casefold()
        if not any(t in folded for t in query):
            continue
        lines = text.split("\n")
        if lines[-1] == "":
            lines.pop()
        hits = {}
        for i, line in enumerate(lines):
            folded = line.casefold()
            if any(t in folded for t in query):
                found = query & terms(line)
                if found:
                    if not hits_left:
                        scanned -= 1  # keep this file's matches but flag the partial scan
                        break
                    hits_left -= 1
                    hits[i] = found
        if hits:
            matches[path] = (lines, hits)
            frequency.update(set().union(*hits.values()))
    return matches, frequency, scanned, len(paths)


def _candidates(idx, words, matches, frequency, scanned, ranked):
    weights = {w: 1 + math.log((scanned + 1) / (n + 1)) for w, n in frequency.items()}

    def weight(tokens):
        return math.fsum(weights.get(t, 0) for t in tokens)

    candidates = []
    for path, (_, hits) in matches.items():
        path_terms = terms(path) & words
        declarations = {s.get("line") for s in idx.files[path]["symbols"]}
        for i, center in hits.items():
            score = rank = 0.0
            if ranked:
                nearby = set()
                for j in range(i - RADIUS, i + RADIUS + 1):
                    nearby.update(hits.get(j, ()))
                score = weight(nearby) + 0.7 * weight(center) + 0.35 * weight(path_terms)
                if i + 1 in declarations:
                    score *= 1.12
                rank = idx.ranks.get(path, 0)
            candidates.append((-score, -rank, path, i))

    return sorted(candidates)


def _window(path, i, lines, seen):
    """Stop at the first already selected line on each side of the match."""
    start = end = i
    while start > max(0, i - RADIUS) and (path, start - 1) not in seen:
        start -= 1
    while end < min(len(lines) - 1, i + RADIUS) and (path, end + 1) not in seen:
        end += 1
    return start, end


def locate(idx: Index, query: str, budget: int = 2000, scope: str = "",
           *, ranked: bool = True) -> Result:
    """Rank windows by local term coverage and rarity. Unranked is a bench control."""
    words = terms(query) if isinstance(query, str) and len(query) <= 1024 else set()
    if not words:
        raise ValueError("query must contain words and be at most 1024 characters")
    if type(budget) is not int or not 200 <= budget <= 200000:
        raise ValueError("budget must be an integer between 200 and 200000")
    if not isinstance(scope, str) or Path(scope).is_absolute() or ".." in Path(scope).parts:
        raise ValueError("scope must be relative to the repository root")
    scope = Path(scope).as_posix()
    if scope == ".":
        scope = ""

    words = words - _STOP or words
    if len(words) > 64:
        raise ValueError("query contains more than 64 search terms")
    matches, frequency, scanned, total = _scan(idx, words, scope)
    candidates = _candidates(idx, words, matches, frequency, scanned, ranked)
    header = f"# locate: scanned {scanned}/{total} indexed source files"
    if scanned < total:
        header += " (partial scan)"
    footer = "# truncated\n"
    remaining = int(budget * CHARS_PER_TOKEN) - len(header) - 1 - len(footer)
    blocks = []
    spans = []
    seen = set()
    truncated = False
    for _, _, path, i in candidates:
        if (path, i) in seen:
            continue
        if remaining < 20:
            truncated = True
            break
        lines, _ = matches[path]
        # Shrink at already selected lines and at the budget boundary. Never
        # print a header without its matching line, or the same line twice.
        start, end = _window(path, i, lines, seen)
        while True:
            block = f"{path}:{start + 1}-{end + 1}\n" + "".join(
                f"  {j + 1}: {lines[j].rstrip()}\n" for j in range(start, end + 1)
            )
            if len(block) <= remaining:
                blocks.append(block)
                seen.update((path, j) for j in range(start, end + 1))
                spans.append(Span(path, start + 1, end + 1))
                remaining -= len(block)
                break
            truncated = True
            if start == end:
                break
            if end - i >= i - start:
                end -= 1
            else:
                start += 1

    if not candidates:
        header += " | no matching lines"
    elif not spans:
        header += " | no match fits budget"
    text = header + "\n" + "".join(blocks) + (footer if truncated else "")
    return Result(text, spans, scanned, total, truncated)
