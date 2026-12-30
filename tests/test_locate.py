"""Offline coverage of task retrieval, tool contracts and parent-side scoring."""

import json
import subprocess

import pytest

from sightline import cli, index, lines, locate, mcp_server, render
from test_sightline import load_linebench


@pytest.fixture
def project(tmp_path):
    for folder in ("src", "src2"):
        (tmp_path / folder).mkdir()
    (tmp_path / "src/a.py").write_text("cache = {}\n" * 60)
    (tmp_path / "src/b.py").write_text(
        "def store():\n" + "    pass\n" * 30 +
        "    if cacheExpired:\n        raise ValueError('invalid refresh token')\n"
    )
    (tmp_path / "src2/c.ts").write_text("const refreshToken = 'example';\n")
    return index.build(str(tmp_path), with_cochange=False)


def test_body_match_beats_frequent_word_and_tracks_exact_lines(project):
    query = "How to fix cache expired invalid refresh token"
    result = locate.locate(project, query, budget=200)
    assert result.spans[0].path == "src/b.py"
    assert "32:     if cacheExpired:" in result.text
    assert "33:         raise ValueError" in result.text
    assert result.truncated and "# truncated" in result.text
    assert result.text == locate.locate(project, query, budget=200).text
    assert locate.locate(project, query, budget=200, ranked=False).spans[0].path == "src/a.py"


@pytest.mark.parametrize("budget", [200, 201, 500, 2000])
def test_numbered_context_is_unique_and_budgeted(project, budget):
    result = locate.locate(project, "cache", budget)
    assert len(result.text) <= int(budget * render.CHARS_PER_TOKEN)
    assert sum(map(len, result.spans)) == sum(map(len, lines.merge(result.spans)))
    assert sum(map(len, result.spans)) == sum(
        line.startswith("  ") for line in result.text.splitlines()
    )


def test_scope_has_component_boundaries_and_current_file_contents(project, tmp_path):
    assert locate.locate(project, "refreshToken", scope="./src/").total == 2
    (tmp_path / "src/b.py").write_text("def changed(): return newTerm\n")
    result = locate.locate(project, "new_term", scope="src/b.py")
    assert result.scanned == result.total == 1
    assert "src/b.py:1-1" in result.text
    assert "no matching lines" in locate.locate(project, "missingWord").text


@pytest.mark.parametrize("kwargs", [
    {"query": ""}, {"query": "!!!"}, {"query": "z" * 1025},
    {"query": "cache", "budget": 199}, {"query": "cache", "budget": 200001},
    {"query": "cache", "scope": "../src"}, {"query": "cache", "scope": "/tmp"},
])
def test_invalid_requests(project, kwargs):
    with pytest.raises(ValueError):
        locate.locate(project, **kwargs)


def test_scan_caps_and_unreadable_paths_are_explicit(project, monkeypatch, tmp_path):
    (tmp_path / "src/a.py").unlink()
    (tmp_path / "src/b.py").unlink()
    (tmp_path / "src/b.py").symlink_to(tmp_path / "src2/c.ts")
    result = locate.locate(project, "refreshToken", scope="src")
    assert result.scanned == 0 and result.total == 2
    assert "partial scan" in result.text and not result.spans
    monkeypatch.setattr(locate, "MAX_BYTES", 1)
    assert "partial scan" in locate.locate(project, "refreshToken").text


def test_hit_cap_reports_partial_and_oversized_line_is_never_claimed(project, tmp_path, monkeypatch):
    monkeypatch.setattr(locate, "MAX_HITS", 2)
    result = locate.locate(project, "cache", scope="src/a.py")
    assert "partial scan" in result.text
    (tmp_path / "src/a.py").write_text("cache = " + "7" * 2000)
    result = locate.locate(project, "cache", 200, "src/a.py")
    assert "no match fits budget" in result.text
    assert result.truncated and not result.spans


def test_cli_mcp_identical_and_discoverable(tmp_path, project, capsys, monkeypatch):
    monkeypatch.setattr(mcp_server, "_ROOTS", {})
    root = str(tmp_path)
    project.save(tmp_path / ".sightline/index.json")
    assert cli.main(["actions"]) == 0
    assert "locate" in json.loads(capsys.readouterr().out)["actions"]
    assert cli.main(["locate", "cacheExpired", "--scope", "src", "--root", root]) == 0
    tool = mcp_server.HANDLERS["sightline_locate"]
    result = tool({"root": root, "query": "cacheExpired", "scope": "src"})
    assert not result["isError"]
    assert result["content"][0]["text"] == capsys.readouterr().out
    assert tool({"root": root, "query": "cache", "budget": -1})["isError"]
    assert cli.main(["--root", root, "locate", "cache", "--budget", "1"]) == 2


def test_mcp_rebuilds_index_copied_from_another_root(project, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "_ROOTS", {})
    other = tmp_path / "other"
    other.mkdir()
    project.save(other / ".sightline/index.json")
    text = mcp_server.HANDLERS["sightline_locate"]({
        "root": str(other), "query": "cacheExpired"
    })["content"][0]["text"]
    assert "no matching lines" in text and "src/b.py" not in text


def test_bench_compares_parent_lines_even_if_file_is_later_deleted(tmp_path):
    bench = load_linebench()

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), "-c", "user.name=T", "-c", "user.email=t@example.com",
             *args], text=True
        ).strip()

    git("init", "-q")
    path = tmp_path / "test file.py"
    path.write_text("a\nb\nc\nd\ne\n")
    git("add", ".")
    git("commit", "-qm", "base")
    path.write_text("new\nmore\na\nb\nc\nupdated\ne\n")
    (tmp_path / "added.py").write_text("new\n")
    git("add", ".")
    git("commit", "-qm", "fix updated")
    target = git("rev-parse", "HEAD")
    path.unlink()
    git("commit", "-qam", "delete")
    assert bench.changed_spans(tmp_path, target) == [lines.Span(path.name, 4, 4)]
    assert bench.eligible_commits(tmp_path, 5, min_lines=1) == [target]
    rows = bench.evaluate(tmp_path, [target], [200], [0], subjects=True)
    assert [row["mode"] for row in rows] == ["map", "unranked", "locate"]
    assert all(row["needed_lines"] == 1 for row in rows)
    assert rows[-1]["line_recall"] == 0  # subject text only exists in the child
    assert git("worktree", "list", "--porcelain").count("worktree ") == 1


def test_root_file_and_spaces_in_map():
    assert lines.emitted_spans("./\n  test file.py [8]\n    4: def test()") == [
        lines.Span("test file.py", 4, 4)
    ]
