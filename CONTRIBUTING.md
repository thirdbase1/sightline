# Contributing

Thanks for taking the time to improve Sightline. The most useful contributions make repository navigation more accurate without hiding uncertainty or spending a large amount of context to get there.

## Before opening a pull request

- For a bug, include a small repository or source example that shows the incorrect result.
- For a retrieval change, run the relevant benchmark and include the command, repositories/commits tested, budget, and before/after results. File-hit rate alone is not enough; include line recall and context efficiency when applicable.
- Keep claims tied to the runs that support them. A small sample is a smoke test, not evidence of a general improvement.
- Check existing issues and pull requests before starting a broad change.

## Development

Sightline has no runtime dependencies. Python 3.10 or newer is required. From the repository root:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
pytest
```

On Windows, activate with `.venv\\Scripts\\activate`. The suite is offline by default. Benchmarks that clone repositories or require Git history should be run separately and must say when their input history is incomplete.

Use a temporary repository to reproduce indexing or rendering behavior. Avoid adding large generated corpora or machine-specific benchmark output to a pull request.

## Pull requests

A good pull request explains:

1. What was wrong or missing.
2. What changed and why this is the right layer for it.
3. How it was tested, including commands and any limitations.

Keep changes focused. If a change affects CLI, MCP, and Entry adapters, preserve the same meaning for budgets, completeness, confidence, and errors across each surface. Add a regression test for behavior changes.

## Reporting a security issue

Please do not post an exploitable vulnerability in a public issue. See [SECURITY.md](SECURITY.md) for the reporting route.
