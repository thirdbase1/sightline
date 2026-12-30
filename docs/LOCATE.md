# Task retrieval benchmark

Does ranking matching code by relevance expose more of the lines a developer
edited than listing the same matches in path order?

## Results

Each row averages 100 per-commit scores. Both methods receive the same commit
subject, source scan, term splitting, window size and character cap. The control
orders hits by path and line number. The last column counts commits with at
least one edited line in the output.

| Estimated tokens | Method | Line recall | Context efficiency | File recall | Any line hit |
|---:|---|---:|---:|---:|---:|
| 2,000 | Path order | 6.65% | 0.84% | 27.03% | 16/100 |
| 2,000 | Ranked | 19.26% | 4.30% | 74.99% | 51/100 |
| 8,000 | Path order | 21.48% | 1.27% | 47.87% | 49/100 |
| 8,000 | Ranked | 36.19% | 2.11% | 86.97% | 70/100 |
| 25,000 | Path order | 39.88% | 1.32% | 71.87% | 71/100 |
| 25,000 | Ranked | 45.64% | 1.44% | 91.77% | 81/100 |

The largest practical gain was at the smallest budget. With 25,000 estimated
tokens, both methods could show more of the same matches. At 2,000, even the
ranked results missed every target line on 49 commits. Inspect the surrounding
source before editing.

## Reproduce

Use full Git clones checked out at the following revisions. The last two
columns show mean line recall at the 2,000 budget for 20 commits per repository.

| Repository | Revision | Path order | Ranked |
|---|---|---:|---:|
| psf/black | fc02696633276812776c32b95fa29794f3273d73 | 0.32% | 21.24% |
| pallets/click | fb0a8e1a6283e5267478120a6cc0a01909fff3b0 | 4.62% | 17.03% |
| pallets/flask | 49943b5a94413a530761350f04e896f76e8d620e | 0.45% | 8.33% |
| pypa/packaging | 914ad35fce39be11e4c997aea03cfb57537f60aa | 6.40% | 14.97% |
| psf/requests | c184a0aa7339f34552864ca8adcd1b9b5191e9ea | 21.47% | 34.74% |

Run this once per repository from the Sightline checkout. Add `--json` for
one JSON array of per-commit rows. The runner also measures the structural map
with zero, four and twelve lines of context. The map receives no query and
serves a different purpose. All 1,500 renders fit their character caps.

```sh
python bench/linebench.py --repo /path/to/checkout --commits 20 \
  --budgets 2000,8000,25000 --regions 0,4,12 --subjects
```

## What counts

1. Select recent non-merge commits with 3–400 removed or replaced source lines
   in modified files. Ignore new files, deleted files, renames and pure insertions.
   Omit commits touching more than 40 modified source files.
2. Build the index in a temporary worktree at each parent, with co-change
   disabled. Only the subject of the later commit goes into the query. Changed
   paths and diff hunks are reserved for scoring.
3. Compare numbered excerpts with the old side of zero-context diff hunks.
   For example, inserting ten lines above an edit to line 40 leaves the target
   at line 40 in the parent, even if it becomes line 50 in the child.
4. Merge overlapping intervals. Line recall divides retrieved target lines by
   all target lines. Context efficiency divides them by all emitted source lines.
   File recall counts the fraction of target files with a numbered line in the
   result. Empty retrievals score zero. Each commit has equal weight.

The sample covers five Python projects. Commit titles are retrospective and
can name the exact symbol that changed. A prospective evaluation would freeze
issue descriptions before looking at fixes and include other languages. This
experiment does not establish that an agent can generate a correct patch.
