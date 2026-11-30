# Can it work without an index?

Not impossible. It is a tradeoff, and the tradeoff is not the one people expect.

## The measurement

Cost of doing everything live, on webpack (53,328 files):

| Pass | Time |
|---|---|
| walk only | 1,565 ms |
| imports only (no symbols) | 4,176 ms |
| **full extraction** | **11,043 ms** |

A full live pass is 11 seconds. That is not a tool call, it is a coffee break. So
"no index, whole repo, every call" is genuinely out.

But that is the wrong question. The real one: **does a scoped question need the
whole repo?**

| Scope | Files | Time |
|---|---|---|
| whole repo (`eslint`) | 2,264 | 621 ms |
| `lib/` only | 396 | **142 ms** |
| `lib/rules/` only | 307 | **91 ms** |
| webpack `lib/` | 843 | 549 ms |

Scoping is 5x faster because it touches 17% of the files. And for a scoped
question, ranking *inside that scope* is usually what you actually wanted.

## So what is stateless mode?

`sightline map --live --focus lib`

- No `.sightline/` directory
- No build step
- No stale index to invalidate
- Parses the scope on demand and ranks within it

Side by side on eslint:

| Mode | Time | Tokens |
|---|---|---|
| indexed (index already built) | 73 ms | 1,017 |
| live, whole repo | 623 ms | 1,027 |
| live, scoped to `lib/` | 186 ms | 1,465 |

The indexed path is 8x faster. The live path needs no setup. For a one-off
question you will never ask twice, live wins on total time including the build.

## The one thing that genuinely needs an index

**Global ranking.**

PageRank over the whole import graph is how a map knows that `schema.ts` matters
and `fixtures/bar.js` does not. If you only parse `lib/`, a file in `apps/` that
imports into `lib/` cannot raise its rank — it was never scanned.

So:

- `map --focus X --live` — correct and fast. Ranking within X is the right answer.
- `map --live` (whole repo) — hits a file cap or time budget, **and says so**:

```
# live: 8,000 files in 1161 ms, no index
# stopped at the 8,000-file cap
# INCOMPLETE: this pass was cut short
```

That third line is the whole design. A truncated scan that looks complete is the
failure mode this project exists to prevent, so the pass reports `complete=False`
and the header names it.

## The honest summary

| Want | Use |
|---|---|
| One scoped question, no setup | `--live --focus <dir>` |
| Repeated queries in a session | index once (73 ms per call after) |
| "What is central in this repo" | **index required** |
| A repo under ~500 files | `--live` whole-repo is fine (~150 ms) |
| Pre-commit hook, CI, any many-query context | index once |

The index is not an implementation detail I can delete. It is the only way to
answer a whole-repository question in one call. What I *can* do — and now do — is
make it optional, default to scoped-and-live when the caller already gave me a
scope, and be explicit when a live pass was incomplete.

## What would make it fully unnecessary

Incremental parsing at write time — a filesystem watcher that maintains the index
as files change, so there is no "build" step, only a warm process. That is how
language servers work, and it is the right end state. It is not a flag; it is a
daemon, and it changes the deployment story from "run a command" to "keep a
process alive."

Skipped the state: `--live` covers the one-off case, the index covers the repeated
case, and both are honest about which they are.
