# Sightline

Find the code behind a task without sending a whole repository to your coding agent.
Sightline runs locally with Python 3.10+ and the standard library. It works as a
CLI or an MCP server.

## Try it on this repository

```sh
python -m pip install -e .
sightline index
sightline locate "context efficiency emitted lines" --scope src --budget 500
```

The last command returns numbered excerpts from the scoring code. An agent can
open the suggested range, check the surrounding function and decide what to edit.

| You want to know | Command |
|---|---|
| Where could this error come from? | `sightline locate "invalid refresh token"` |
| How is the repository organized? | `sightline map --budget 2000` |
| What is in one directory? | `sightline list src` |
| What does a file define? | `sightline file src/sightline/render.py` |
| Where is a symbol declared? | `sightline find render_map` |
| Which files import its module? | `sightline callers render_map` |
| Which files depend on this directory? | `sightline impact src/sightline` |
| What changed since a reference? | `sightline diff HEAD~1` |

Use `--root /path/to/repo` for a different checkout. Run `sightline index` again
after adding or moving files. For a [scoped map without an index](docs/NO-INDEX.md),
try `sightline map --live --focus src`.

## How locate works

Supply a short task, an identifier or an error message. Sightline splits camelCase
and snake_case, gives rarer terms more weight, and looks for terms close together.
Path matches and declaration lines boost candidates. Import rank breaks score ties.
Results include up to three lines on each side of a hit. Overlapping excerpts
share no repeated lines. Use `--scope` to restrict the scan to a file or directory.

- Search reads current source from paths in the index. It can miss synonyms,
  new files, ignored files, generated code and unsupported extensions.
- Scans stop at 3,000 candidate files, 32 MiB, 600,000 lines or 50,000 matching
  lines. The header reports fully scanned files and flags a partial scan.
- Budgets of 200 to 200,000 use an estimate of 3.8 characters per token. The
  character limit includes headers and truncation notices. A model tokenizer
  may count differently. Lines too long to fit are omitted.
- A query can contain up to 1,024 characters and 64 search terms. No model,
  embedding service or API key is required.

## MCP setup

Install Sightline in the Python environment used by your MCP client.

```json
{
  "mcpServers": {
    "sightline": {
      "command": "python3",
      "args": ["-m", "sightline.mcp_server", "--root", "/path/to/repo"]
    }
  }
}
```

Call `sightline_locate` with `{"query":"invalid refresh token","scope":"src","budget":1000}`.
The server can build an index on first use. Restart it after refreshing the index
to pick up newly indexed paths. Other tools include `sightline_map`,
`sightline_list`, `sightline_file`, `sightline_find` and `sightline_callers`.

## Evidence

Across 100 historical edits in five Python projects, using commit subjects as
queries and an estimated 2,000-token budget, mean changed-line recall was
**19.26% with ranking** and **6.65% in path order**. Ranked results contained
at least one target line in 51 cases. Commit subjects can reveal solution details.
These numbers measure retrieval with hindsight. They do not measure patch success.

[See all three budgets, repository revisions and scoring details](docs/LOCATE.md).
See also [historical file-level results](docs/MAP-BENCHMARKS.md).
The [earlier map experiments](docs/LINE-METRICS.md) used a different scoring method.

## Development

```sh
python -m pip install -e '.[dev]'
python -m pytest -q
```

See [Contributing](CONTRIBUTING.md). The repository map draws on
[aider's repo-map approach](https://aider.chat/2023/10/22/repomap).
Sightline uses the import graph, declaration extraction and budgeted rendering.
The task search is a separate ranking step.

[MIT license](LICENSE)
