"""CLI. The agent-facing surface is `map` — one call, budgeted output.

    sightline index  [--root .]
    sightline map    [--budget 8000] [--focus src/auth]
    sightline file   <path>
    sightline find   <query>
    sightline callers <symbol>
    sightline stats
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from . import index as I, render as R


def _cache_path(root: str) -> Path:
    return Path(root).resolve() / ".sightline" / "index.json"


def cmd_index(args) -> int:
    root = args.root
    t0 = time.time()
    cache = I.Index.load(_cache_path(root))
    idx = I.build(root, cache=cache, with_cochange=not args.no_cochange)
    elapsed = time.time() - t0
    idx.save(_cache_path(root))

    stats = dict(idx.stats)
    stats["build_seconds"] = round(elapsed, 2)
    stats["cache_hit"] = bool(cache)
    print(json.dumps(stats, indent=2))
    return 0


def _load(root: str) -> I.Index:
    root_abs = str(Path(root).resolve())
    idx = I.Index.load(_cache_path(root))
    if idx is None:
        sys.stderr.write(
            f"no index for {root_abs}\n"
            f"  run: sightline index --root {root_abs}\n"
            f"  (or pass --root to point at the repo that has one)\n"
        )
        raise SystemExit(2)

    # An index is bound to the tree it was built from. Serving it against a
    # different --root returns another repository's symbols, which is worse than
    # an error because it looks like an answer.
    if idx.root and Path(idx.root).resolve() != Path(root_abs):
        sys.stderr.write(
            f"index at {root_abs}/.sightline was built for a different root:\n"
            f"  index root: {idx.root}\n"
            f"  requested:  {root_abs}\n"
            f"  run: sightline index --root {root_abs}\n"
        )
        raise SystemExit(2)
    return idx


def cmd_map(args) -> int:
    if args.live:
        from . import live
        scope = args.focus[0] if args.focus else None
        r = live.build_live(args.root, scope=scope,
                            time_budget_ms=args.time_budget_ms)
        out = R.render_map(r.index, R.RenderOptions(
            budget=args.budget, focus=args.focus, max_files=args.max_files))
        header = (f"# live: {r.files_scanned:,} files in {r.elapsed_ms:.0f} ms, "
                  f"no index\n")
        if r.note:
            header += f"# {r.note}\n"
        if not r.complete:
            header += "# INCOMPLETE: this pass was cut short\n"
        print(header + out, end="")
        return 0

    idx = _load(args.root)
    focus = args.focus or []
    out = R.render_map(idx, R.RenderOptions(budget=args.budget, focus=focus,
                                            max_files=args.max_files))
    print(out)
    return 0


def cmd_list(args) -> int:
    # Direct filesystem path: no index, no extraction, ~40ms. Falls back to the
    # indexed renderer only when symbol counts are needed from the full extractor.
    if args.direct or not _cache_path(args.root).exists():
        print(R.render_listing_direct(args.root, path=args.path,
                                      budget=args.budget,
                                      count_symbols=not args.no_symbols), end="")
        return 0
    idx = _load(args.root)
    print(R.render_listing(idx, path=args.path, budget=args.budget), end="")
    return 0


def cmd_file(args) -> int:
    idx = _load(args.root)
    out = R.render_file(idx, args.path)
    if out is None:
        sys.stderr.write(f"not in index: {args.path}\n")
        return 2
    print(out)
    return 0


# A signature often already begins with the declaration keyword, so a kind column
# plus the raw signature renders "function  func AddTemplateFunc". Strip a leading
# duplicate of the kind and let the kind column be the only statement of it.
_KIND_PREFIXES = (
    "export default ", "export ", "public ", "private ", "protected ",
    "static ", "async ", "abstract ", "final ", "func ", "fn ", "def ",
    "function ", "class ", "interface ", "type ", "const ", "let ", "var ",
    "struct ", "enum ", "trait ", "impl ",
)


def format_symbol(s: dict) -> str:
    """One line: kind, parent-qualified name, signature without a duplicated kind."""
    sig = (s.get("signature") or s["name"]).strip()
    changed = True
    while changed:
        changed = False
        for pre in _KIND_PREFIXES:
            if sig.startswith(pre) and len(sig) > len(pre):
                sig = sig[len(pre):]
                changed = True
    kind = s["kind"]
    parent = f"{s['parent']}." if s.get("parent") else ""
    return f"{kind:9s} {parent}{sig}"


# Keywords that appear in almost every declaration of a language. Searching for
# one returns the whole file, which is noise rather than a result.
_NOISE_TERMS = {
    "export", "const", "function", "class", "interface", "type", "import",
    "async", "public", "private", "static", "default", "return", "string",
    "number", "void", "def", "func", "fn", "struct", "impl", "let", "var",
}


def _strip_kind(sig: str) -> str:
    changed = True
    while changed:
        changed = False
        for pre in _KIND_PREFIXES:
            if sig.startswith(pre) and len(sig) > len(pre):
                sig = sig[len(pre):]
                changed = True
    return sig


def cmd_find(args) -> int:
    idx = _load(args.root)
    try:
        pat = re.compile(args.query, re.IGNORECASE)
    except re.error as e:
        sys.stderr.write(f"invalid regex {args.query!r}: {e}\n")
        return 2

    # Warn before returning a wall of results, so the user learns the cause.
    terms = [t for t in re.split(r"[|()\[\]]|\\b|\\s\+?", args.query)
             if t and t.lower() in _NOISE_TERMS]
    if terms:
        sys.stderr.write(
            f"warning: {', '.join(terms)} appears in almost every declaration, "
            f"so this matches nearly everything. Search a name instead, "
            f"or use `list` for a directory inventory.\n"
        )

    hits = []
    for path, meta in idx.files.items():
        for s in meta["symbols"]:
            name = s["name"]
            sig = _strip_kind((s.get("signature") or "").strip())
            # Name matches rank above signature-only matches: a hit on the
            # identifier is what the user meant.
            if pat.search(name):
                hits.append((2, idx.ranks.get(path, 0.0), path, s))
            elif pat.search(sig):
                hits.append((1, idx.ranks.get(path, 0.0), path, s))
    hits.sort(key=lambda h: (-h[0], -h[1]))
    for _tier, rank, path, s in hits[: args.limit]:
        print(f"{path}:{s['line']}  {format_symbol(s)}")
    if not hits:
        print(f"no symbol matching {args.query!r}")
    return 0


def cmd_callers(args) -> int:
    """Who imports the file defining `symbol`. One traversal, not N reads."""
    idx = _load(args.root)
    defining = [
        p for p, m in idx.files.items()
        if any(s["name"] == args.symbol for s in m["symbols"])
    ]
    if not defining:
        print(f"no file defines {args.symbol!r}")
        return 0

    # Resolve importers through the real graph, not string containment.
    #
    # The original version matched `Path(path).stem in spec`, so `schema.ts`
    # matched anything importing *any* module called `schema`. On a real repo that
    # reported 67 importers where grep finds 51 - a false-positive rate of 31%,
    # and false positives here are worse than misses because the agent then reads
    # files that cannot possibly contain the answer.
    from . import graph as G

    class _Info:
        def __init__(self, p, imps):
            self.path = p
            self.imports = imps

    infos = {p: _Info(p, m["imports"]) for p, m in idx.files.items()}
    g = G.resolve_imports(infos, roots=[idx.root])

    for path in defining[:5]:
        importers = sorted(g.reverse.get(path, ()), key=lambda x: -idx.ranks.get(x, 0))
        print(f"{args.symbol} defined in {path} [{idx.files[path]['confidence']}]")
        print(f"  imported by {len(importers)} file(s):")
        for p in sorted(importers, key=lambda x: -idx.ranks.get(x, 0))[: args.limit]:
            print(f"    {p}")
    return 0


def cmd_actions(args) -> int:
    """List the capabilities this build supports, for self-describing clients.

    A harness registers a fixed tool schema and cannot learn a new one mid-session.
    A single `action` parameter sidesteps that: new capabilities arrive as new
    values, and this command tells the client what the installed build can do.
    """
    print(json.dumps({
        "version": __import__("sightline").__version__,
        "actions": {
            "map": "token-budgeted structural map of the repository",
            "list": "complete inventory of one directory",
            "file": "declarations in one file, with signatures",
            "find": "declarations matching a name or signature",
            "callers": "files importing the file that defines a symbol",
        },
    }, indent=2))
    return 0


def cmd_stats(args) -> int:
    idx = _load(args.root)
    print(json.dumps(idx.stats, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="sightline",
        epilog="Run `sightline actions` for the capabilities this build supports.",
    )
    p.add_argument("--root", default=".")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_root(sp):
        sp.add_argument("--root", default=None,
                        help="repository root (overrides the global flag)")
        return sp

    i = add_root(sub.add_parser("index", help="build or update the index"))
    i.add_argument("--no-cochange", action="store_true", help="skip git history")
    i.set_defaults(func=cmd_index)

    m = add_root(sub.add_parser("map", help="render a token-budgeted map"))
    m.add_argument("--budget", type=int, default=8000)
    m.add_argument("--focus", action="append", help="path or dir to bias toward")
    m.add_argument("--max-files", type=int, default=400)
    m.add_argument("--live", action="store_true",
                   help="no index: parse the focus scope on demand (fast when scoped)")
    m.add_argument("--time-budget-ms", type=int, default=4000,
                   help="with --live, stop and report partial output after this long")
    m.set_defaults(func=cmd_map)

    l = add_root(sub.add_parser("list", help="compact complete inventory (beats a listing)"))
    l.add_argument("path", nargs="?", default=".")
    l.add_argument("--budget", type=int, default=4000)
    l.add_argument("--direct", action="store_true",
                   help="read the filesystem, skip the index")
    l.add_argument("--no-symbols", action="store_true",
                   help="skip declaration counting (~4x faster)")
    l.set_defaults(func=cmd_list)

    f = add_root(sub.add_parser("file", help="full symbols for one file"))
    f.add_argument("path")
    f.set_defaults(func=cmd_file)

    d = add_root(sub.add_parser("find", help="search symbols by name"))
    d.add_argument("query")
    d.add_argument("--limit", type=int, default=30)
    d.set_defaults(func=cmd_find)

    c = add_root(sub.add_parser("callers", help="who imports the defining file"))
    c.add_argument("symbol")
    c.add_argument("--limit", type=int, default=20)
    c.set_defaults(func=cmd_callers)

    a = sub.add_parser("actions", help="list supported actions (self-describing)")
    a.set_defaults(func=cmd_actions)

    s = add_root(sub.add_parser("stats", help="index statistics"))
    s.set_defaults(func=cmd_stats)

    # argparse gives the subparser's default (None) precedence, which loses the
    # global --root. Read the global value from the raw argv instead of relying on
    # get_default, which argparse clears once a subparser defines the same option.
    raw = list(sys.argv[1:] if argv is None else argv)
    global_root = None
    for i, tok in enumerate(raw):
        if tok == "--root" and i + 1 < len(raw):
            global_root = raw[i + 1]
            break
        if tok.startswith("--root="):
            global_root = tok.split("=", 1)[1]
            break

    args = p.parse_args(raw)
    args.root = getattr(args, "root", None) or global_root or "."
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
