> **Historical results.** The original benchmark compared child line numbers with parent source. See [the corrected parent-side evaluation](LOCATE.md) for current results. The two sets of scores are not directly comparable.

# The benchmark I was running measured the wrong thing

## The finding

SWE-Explore (arXiv 2606.07297) measured which upstream context metric predicts
whether a patch actually lands, using a fixed downstream patcher:

| Metric | Correlation |
|---|---|
| **Context Efficiency** | **r = 0.950** |
| HitFile | r = 0.925 |
| nDCG@500 | r = 0.921 |
| Rec@100 | ρ = 0.845 |

and, critically:

> General coding agents reach **HitFile ≈ 1.0** but **line recall only 0.14–0.19**.

OpenCSG StarShip scores 90% file-level recall and a 23.67% solve rate. The
file-level number is not wrong; it is **saturated and therefore uninformative**.

## What my benchmarks were doing

| Benchmark | Scores | Problem |
|---|---|---|
| `bench30.py` (29 questions) | did the right file appear | saturated axis |
| `bench/qa.py` (183 questions) | did the right file appear | saturated axis |
| corpus / large / stress | files, tokens, ms | not accuracy at all |

The "92% accuracy at 2.34x lower cost" headline was true and meaningless. It
measured the one thing every agent already gets right.

## The replacement

`bench/linebench.py` uses **git history as ground truth**:

1. Take a commit that changed source.
2. Check out its **parent** into a worktree.
3. Build the map on that parent — what the agent would have seen.
4. The commit's added lines are the target.
5. Score: how many of those lines did the map name?

That is the honest question. An agent handed this map before the commit either
knew where to look or did not.

## First real result

psf/black, 8 commits, 3 budgets:

| Budget | line recall | efficiency | hit_file |
|---|---|---|---|
| 2,000 | 0.0% | 0.0% | 0.0% |
| 8,000 | 0.5% | 0.0% | 41.1% |
| 25,000 | **0.5%** | **0.0%** | **57.7%** |

**hit_file climbs 0% → 41% → 58% while line recall stays at 0.5%.**

That is the SWE-Explore failure reproduced on my own tool, by my own benchmark,
with git as the arbiter. Raising the budget from 2k to 25k buys 12x more tokens
and **0.5 points of line recall**.

## Why

The map emitted declaration *start* lines only. A commit changing line 2,974 of
`linegen.py` needs line 2,974; the map names line 2,410 (the enclosing function).
One span, one line, never the changed one.

Context efficiency is 0.0% because every emitted line is a declaration header and
no commit changes a declaration header — commits change bodies.

## What this implies

1. **The token-saving claim survives; the accuracy claim does not.** Fewer tokens
   for the same orientation is real and measured. "92% accurate" was scoring a
   saturated metric.
2. **Span output is not enough either.** I added line numbers this session; recall
   went from 0.0% to 0.5%. The declaration's *start* is still not where the change
   is. A body-aware map would have to emit interiors, which is a much larger map.
3. **Context efficiency is the number to optimize.** 0.0% means every emitted byte
   was off-target for the commit that followed. A tool that could emit the right
   *region* would score far higher — and that is a retrieval problem (embeddings,
   recency, co-change), not a ranking problem.

## What I would build next, in order

1. **Co-change weights in ranking.** The repo already computes co-change pairs and
   uses them for focus. Use them to *predict* the next edit location: files
   recently changed, and files that changed alongside them. That is a recency
   signal the import graph cannot see, and it is cheap.
2. **Emit region, not declaration.** For high-rank files, emit the densest
   declaration body, not just its header. Costs tokens; buys recall.
3. **Report the recall curve in CI.** A single budget point hides the shape. The
   curve above is why: 2k and 25k are equally useless, and only the table says so.

## Honest status

- 76 tests pass; the metric code is tested including the exact failure mode.
- The line benchmark runs on any repo with history. Shallow clones cannot run it —
  and that is itself a finding: `git clone --depth 1` makes this benchmark, and
  any co-change signal, impossible.
- One run, 8 commits, one repo. Enough to falsify the old claim, not enough to
  rank improvements. It needs 100+ commits and 5 repos before any new number is
  quoted.

## Opt-in region context experiment

`RenderOptions.region_lines` (default `0`, preserving the compact map) appends
up to that many source lines after an extracted declaration header. This is an
explicitly heuristic region: it is not a parser-derived AST boundary. It stays
inside the repository root, and `lines.emitted_spans` counts those lines in the
efficiency denominator.

Run the full-history comparison with:

```bash
python bench/linebench.py --repo /path/to/full-history-repo \
  --commits 20 --budgets 2000,8000,25000 --regions 0,4,12
```

The candidate repos are listed in `bench/linebench_repos.txt`. A small run on
20 commits each from `psf/requests`, `pallets/flask`, and `psf/black` showed
higher line recall from region context at 8k and 25k, but context efficiency did
not generally rise, and 2k-token runs got worse. That is not enough evidence to
switch the default map. The compact map remains the default until a broader
run shows a repeatable gain at the relevant budgets.
