# Work plan

## Goal
Finish the open PR #3 review fixes and roadmap work on its existing branch, add project contributor/security documentation, measure region-retrieval changes rather than assume they help, update the PR, and merge only after review and required checks permit it.

## Findings and guardrails
- PR #3 (`ag/733d5b67`) has five actionable review findings: directory `impact` isn't transitive; benchmark focused-call tokens are omitted; benchmark path/symbol scoring permits false positives; MCP falsely advertises cache-writing tools as read-only; nested local classes can be misclassified.
- `LICENSE` is already the MIT license with copyright attribution. Preserve it; don't create or overwrite a license.
- Current retrieval literature (SWE-Explore, CORE-Bench) supports ranked-region evaluation over file-hit-only claims. Treat the repository's line benchmark as exploratory until there are enough repositories and commits.

## Implementation
- Fix the five review findings with focused regression tests.
- Add `CONTRIBUTING.md` and `SECURITY.md`; make README metric claims and repository documentation links accurate.
- Re-run the line-level benchmark on available history. Add retrieval changes only if the results are reproducible and improve recall/efficiency without violating budgets or completeness semantics.
- Do not add embeddings, a daemon, or other dependencies without evidence and a narrow measured benefit.

## Verification and delivery
- Run the full offline test suite; run compile/lint checks if configured; verify all CLI capabilities and budget invariants.
- Re-run relevant line and Q&A benchmarks, report sample size and limitations.
- Inspect final diff and GitHub review/check state. Update PR #3 and merge only if no actionable review findings remain, required checks are green, and GitHub allows merge. If blocked, report the exact blocker rather than bypassing it.
