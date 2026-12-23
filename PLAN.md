# Work plan

## Status: completed for PR #3

PR #3 (`ag/733d5b67`) was merged to `main` as commit `43a4865b3eacca51cbdf1b1d5366a4c0e4dd88df` on 2026-12-23. The merge included review fixes, contributor/security documentation and README metric clarifications.

## Findings addressed
- Directory `impact` now walks reverse import edges transitively and omits paths inside the target directory.
- Q&A benchmark file and declaration scoring no longer accepts basename/substrings as hits; focused-map response tokens and calls are included in the reported cost.
- MCP tools no longer claim `readOnlyHint` while an uncached call may write `.sightline/index.json`; idempotence remains declared.
- Python method parsing handles a local class nested within a method.
- Existing `LICENSE` is MIT (Copyright 2026 Godspower Igangan); it was left intact.
- Added `CONTRIBUTING.md` and `SECURITY.md`; README now distinguishes file/question accuracy from line-level localization.

## Evidence and limits
- Full offline tests: 100 passed.
- Compile check and `git diff --check`: passed before merge.
- Line-retrieval benchmark used 3 eligible commits from available history; recall/efficiency were 0.6%/1.6% at 2k and 2.0%/2.7% at 8k and 25k. This is an exploratory smoke sample, not enough to justify a new retrieval algorithm or make broad accuracy claims.
- No embeddings, persistent daemon, or new runtime dependency was introduced.

## Possible next work (not part of this merged change)
Build a broader, reproducible issue-to-region evaluation set (multiple repositories, adequate Git history, pinned revisions) before experimenting with co-change or body-region retrieval. Keep results split by budget and language and report line recall, context efficiency, parse confidence, and incomplete scans. Add a change only after a benchmark-backed gain holds across that set.
