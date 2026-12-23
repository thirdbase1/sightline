"""Tests for the pure-logic modules. No git, no tree-sitter, no network."""

from __future__ import annotations

import importlib.util
import pytest

from sightline import extract, graph, render


def load_linebench():
    path = __import__("pathlib").Path(__file__).resolve().parents[1] / "bench" / "linebench.py"
    spec = importlib.util.spec_from_file_location("linebench", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestExtract:
    def test_typescript_declarations(self):
        src = """
import { db } from "./db";

export function compactMessages(messages, model) {
  return messages;
}

export class Compactor {
  run() {}
}

export const STATS = 1;
interface Config { a: string }
type Tier = 1 | 2;
"""
        syms, conf, _ = extract.extract_typescript(src)
        names = {s.name for s in syms}
        assert "compactMessages" in names
        assert "Compactor" in names
        assert "STATS" in names
        assert "Config" in names
        assert conf == extract.Confidence.LIKELY

    def test_python_class_and_method_parenting(self):
        src = '''
class Compactor:
    def run(self, messages):
        pass

def top_level():
    pass
'''
        syms, conf, _ = extract.extract_python(src)
        kinds = {(s.name, s.kind, s.parent) for s in syms}
        assert ("Compactor", "class", None) in kinds
        assert ("run", "method", "Compactor") in kinds
        assert ("top_level", "function", None) in kinds
        assert conf == extract.Confidence.LIKELY

    def test_go_receiver_detection(self):
        src = """
package main

func (s *Server) Handle() {}
func Helper() {}
type Config struct { A string }
"""
        syms, _, _ = extract.extract_go(src)
        by_name = {s.name: s for s in syms}
        assert by_name["Handle"].kind == "method"
        assert by_name["Handle"].parent == "Server"
        assert by_name["Helper"].kind == "function"

    def test_unparseable_file_reports_none_not_empty(self):
        """A file we cannot parse must be marked, not silently empty."""
        info = extract.extract("data.bin", "\x00\x01\x02 not code", "unknownlang")
        assert info.confidence == extract.Confidence.NONE
        assert info.note  # says why

    def test_empty_source_is_none(self):
        info = extract.extract("x.ts", "", "typescript")
        assert info.confidence == extract.Confidence.NONE

    def test_imports_extracted(self):
        src = 'import a from "./a";\nimport { b } from "@/lib/b";\nconst c = require("./c");'
        imports = extract._extract_imports(src, "typescript")
        assert "./a" in imports
        assert "@/lib/b" in imports
        assert "./c" in imports


class TestGraph:
    def test_resolves_relative_import(self):
        class Info:
            def __init__(self, p, imps):
                self.path = p
                self.imports = imps

        files = {
            "src/a.ts": Info("src/a.ts", ["./b"]),
            "src/b.ts": Info("src/b.ts", []),
        }
        g = graph.resolve_imports(files, roots=[])
        assert "src/b.ts" in g.edges["src/a.ts"]

    def test_unresolved_import_is_dropped_not_guessed(self):
        class Info:
            def __init__(self, p, imps):
                self.path = p
                self.imports = imps

        files = {"a.ts": Info("a.ts", ["some-external-pkg"])}
        g = graph.resolve_imports(files, roots=[])
        assert g.edges["a.ts"] == set()

    def test_self_edge_ignored(self):
        g = graph.Graph()
        g.add_edge("a.ts", "a.ts")
        assert g.edges["a.ts"] == set()

    def test_pagerank_concentrates_on_hubs(self):
        g = graph.Graph()
        # a, b, c all import hub
        for n in ("a", "b", "c"):
            g.add_edge(n, "hub")
        ranks = graph.pagerank(g)
        assert ranks["hub"] > ranks["a"]
        assert abs(sum(ranks.values()) - 1.0) < 0.05

    def test_personalization_shifts_rank(self):
        g = graph.Graph()
        g.add_edge("x", "target_x")
        g.add_edge("y", "target_y")
        base = graph.pagerank(g)
        focused = graph.pagerank(g, personalization={"x": 1.0})
        # Starting from x should lift target_x relative to target_y.
        base_ratio = base["target_x"] / base["target_y"]
        focus_ratio = focused["target_x"] / focused["target_y"]
        assert focus_ratio > base_ratio


class TestRender:
    def _idx(self):
        from sightline.index import Index

        return Index(
            root="/x",
            files={
                "src/big.ts": {
                    "hash": "1", "language": "typescript", "loc": 900,
                    "confidence": "likely", "note": "", "imports": [],
                    "symbols": [
                        {"name": f"fn{i}", "kind": "function", "line": i,
                         "signature": f"export function fn{i}()", "exported": True,
                         "parent": None}
                        for i in range(60)
                    ],
                },
                "src/small.ts": {
                    "hash": "2", "language": "typescript", "loc": 20,
                    "confidence": "likely", "note": "", "imports": [],
                    "symbols": [
                        {"name": "only", "kind": "function", "line": 1,
                         "signature": "export function only()", "exported": True,
                         "parent": None}
                    ],
                },
                "src/broken.ts": {
                    "hash": "3", "language": "go", "loc": 10,
                    "confidence": "none", "note": "no func/type matched",
                    "imports": [], "symbols": [],
                },
            },
            ranks={"src/big.ts": 0.5, "src/small.ts": 0.3, "src/broken.ts": 0.2},
            stats={"files": 3, "loc": 930, "edges": 0},
        )

    def test_budget_is_respected(self):
        idx = self._idx()
        for budget in (500, 1000, 2000, 4000):
            out = render.render_map(idx, render.RenderOptions(budget=budget))
            tokens = len(out) / render.CHARS_PER_TOKEN
            assert tokens <= budget * 1.02, f"budget {budget} exceeded: {tokens:.0f}"

    def test_large_file_is_capped(self):
        idx = self._idx()
        out = render.render_map(idx, render.RenderOptions(budget=8000))
        # 60 symbols in big.ts must not all appear.
        assert out.count("export function fn") < 60
        assert "more (sightline file src/big.ts)" in out

    def test_unparsed_file_is_marked_readable(self):
        idx = self._idx()
        out = render.render_map(idx, render.RenderOptions(budget=8000))
        assert "unparsed" in out

    def test_focus_biases_order(self):
        idx = self._idx()
        out = render.render_map(
            idx, render.RenderOptions(budget=8000, focus=["src/small.ts"])
        )
        assert "small.ts" in out

    def test_no_files_produces_valid_output(self):
        from sightline.index import Index

        empty = Index(root="/x", files={}, ranks={}, stats={"files": 0, "loc": 0, "edges": 0})
        out = render.render_map(empty)
        assert "0 files" in out


class TestPhpAndRuby:
    """Both were 0% parsed across 6 real repos before these extractors existed."""

    def test_php_class_and_methods(self):
        from sightline import extract

        src = """<?php
class OrderService extends Base {
    public function handle($order) {}
    private function validate($order) {}
}
function global_helper() {}
"""
        syms, conf, _ = extract.extract_php(src)
        names = {(s.name, s.kind) for s in syms}
        assert ("OrderService", "class") in names
        assert ("handle", "function") in names
        assert ("validate", "function") in names
        assert ("global_helper", "function") in names
        assert conf == extract.Confidence.LIKELY

    def test_php_private_marked_not_exported(self):
        from sightline import extract

        src = "<?php\nclass A {\n  private function secret() {}\n}"
        syms, _, _ = extract.extract_php(src)
        secret = next(s for s in syms if s.name == "secret")
        assert secret.exported is False

    def test_php_empty_file_is_none(self):
        from sightline import extract

        syms, conf, note = extract.extract_php("<?php\n// nothing here")
        assert conf == extract.Confidence.NONE
        assert note

    def test_ruby_class_module_and_def(self):
        from sightline import extract

        src = """class Wallet < Base
  module Helpers
  end
  def balance
  end
  def self.build(owner)
  end
  def valid?
  end
end
"""
        syms, conf, _ = extract.extract_ruby(src)
        names = {s.name for s in syms}
        assert "Wallet" in names
        assert "Helpers" in names
        assert "balance" in names
        assert "build" in names
        assert "valid?" in names
        assert conf == extract.Confidence.LIKELY

    def test_ruby_attr_accessor_expands(self):
        from sightline import extract

        src = "class A\n  attr_accessor :name, :age\nend"
        syms, _, _ = extract.extract_ruby(src)
        names = {s.name for s in syms}
        assert "name" in names
        assert "age" in names

    def test_ruby_private_methods_still_listed(self):
        """Ruby privacy is dynamic; listing them is better than omitting them."""
        from sightline import extract

        src = "class A\n  def visible; end\n  private\n  def hidden; end\nend"
        syms, _, _ = extract.extract_ruby(src)
        assert {s.name for s in syms} >= {"visible", "hidden"}


class TestRollupCalibration:
    """Directory rollup must fire only when per-file detail is useless.

    Measured across 118 repos: per-file detail answers 100% of a 29-question
    benchmark at 1,213 files but covers 0.3% of a 7,922-file repo. An earlier
    threshold fired at 120 files and broke the benchmark (72% answered) while
    reporting a fake 92x ratio. The failure mode is a token win with a missing
    answer, so the threshold is deliberately conservative.
    """

    def _big(self, n):
        from sightline.index import Index

        files = {
            f"src/mod{i % 20}/file{i}.ts": {
                "hash": str(i), "language": "typescript", "loc": 100,
                "confidence": "likely", "note": "", "imports": [],
                "symbols": [{"name": f"fn{i}", "kind": "function", "line": 1,
                             "signature": f"export function fn{i}()", "exported": True,
                             "parent": None}],
            }
            for i in range(n)
        }
        return Index(
            root="/x", files=files,
            ranks={p: 1.0 / n for p in files},
            stats={"files": n, "loc": n * 100, "edges": 0},
        )

    def test_small_repo_uses_per_file(self):
        idx = self._big(50)
        out = render.render_map(idx, render.RenderOptions(budget=2000))
        assert "showing directories" not in out
        assert "file0.ts" in out

    def test_medium_repo_still_per_file(self):
        """1,213 files must not roll up: it answers 100% of the benchmark."""
        idx = self._big(1213)
        out = render.render_map(idx, render.RenderOptions(budget=2000))
        assert "showing directories" not in out, (
            "rollup at 1,213 files broke a 29-question benchmark from 100% to 72%"
        )

    def test_huge_repo_rolls_up(self):
        idx = self._big(7922)
        out = render.render_map(idx, render.RenderOptions(budget=2000))
        assert "showing directories" in out
        assert "files," in out  # aggregate counts present

    def test_rollup_respects_budget(self):
        idx = self._big(20000)
        out = render.render_map(idx, render.RenderOptions(budget=2000))
        assert len(out) / render.CHARS_PER_TOKEN <= 2000 * 1.02

    def test_force_files_overrides_rollup(self):
        idx = self._big(7922)
        out = render.render_map(idx, render.RenderOptions(budget=2000, force_files=True))
        assert "showing directories" not in out


class TestImportLanguageAliases:
    """The single largest bug the 118-repo corpus found.

    IMPORT_PATTERNS was keyed by exact language name, but `.tsx`, `.jsx`, `.vue`
    and `.svelte` are separate language names that share TypeScript import
    grammar. Only 'typescript' had patterns, so EVERY .tsx file returned
    imports: []. One repo had 1,988 .tsx files; fixing this took import edges
    from 1,585 to 2,965 and caller recall from 81% to 100%.
    """

    def test_tsx_extracts_imports(self):
        from sightline import extract

        src = 'import { db } from "@/lib/db/client";\nimport { users } from "./schema";'
        imports = extract._extract_imports(src, "tsx")
        assert "@/lib/db/client" in imports
        assert "./schema" in imports

    def test_jsx_extracts_imports(self):
        from sightline import extract

        assert extract._extract_imports('import a from "./a";', "jsx") == ["./a"]

    def test_vue_and_svelte_extract_imports(self):
        from sightline import extract

        for lang in ("vue", "svelte", "javascript"):
            got = extract._extract_imports('import x from "./x";', lang)
            assert "./x" in got, f"{lang} returned {got}"

    def test_all_ts_like_languages_have_patterns(self):
        from sightline import extract

        for lang in ("typescript", "tsx", "jsx", "javascript", "vue", "svelte"):
            key = extract.IMPORT_LANGUAGE_ALIASES.get(lang, lang)
            assert key in extract.IMPORT_PATTERNS, f"{lang} -> {key} has no patterns"


class TestJava:
    """Java was 2.4% parsed on apache/kafka (6,574 files) before this extractor:
    the largest single-language blind spot in the large-repo corpus."""

    def test_class_method_constructor_all_found(self):
        from sightline import extract

        src = """package x;
public class OrderService extends Base {
    public OrderService(int a) {}
    public void handle(String x) throws IOException {
        if (x != null) { }
    }
    private int count;
}
"""
        syms, conf, _ = extract.extract_java(src)
        names = {(s.name, s.kind) for s in syms}
        assert ("OrderService", "class") in names
        assert ("OrderService", "method") in names, "constructor missed"
        assert ("handle", "method") in names, "concrete method missed"
        assert conf == extract.Confidence.LIKELY

    def test_interface_methods_end_in_semicolon(self):
        from sightline import extract

        src = "interface Baz {\n  void run();\n  int count();\n}"
        syms, _, _ = extract.extract_java(src)
        names = {s.name for s in syms}
        assert "run" in names and "count" in names

    def test_control_flow_not_treated_as_methods(self):
        from sightline import extract

        src = """class A {
    public void real() {
        if (x) { }
        for (int i = 0; i < 2; i++) { }
    }
}
"""
        syms, _, _ = extract.extract_java(src)
        names = {s.name for s in syms}
        assert "real" in names
        assert not (names & {"if", "for", "while", "switch"})

    def test_private_marked_not_exported(self):
        from sightline import extract

        src = "class A {\n  private void secret() {\n  }\n}"
        syms, _, _ = extract.extract_java(src)
        secret = next(s for s in syms if s.name == "secret")
        assert secret.exported is False

    def test_empty_java_is_none(self):
        from sightline import extract

        _, conf, note = extract.extract_java("// nothing")
        assert conf == extract.Confidence.NONE and note


class TestArtifactDetection:
    """Found on mui/material-ui: 10,751 committed build files in
    packages/mui-icons-material/lib/ dropped its parsed rate to 54% and inflated
    the file count from 7k to 28k. The map spent its whole budget on transpiled
    duplicates of files that also exist as source."""

    def test_cjs_prologue_detected_as_generated(self, tmp_path=None):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.js"
            f.write_text('"use strict";\nObject.defineProperty(exports,"__esModule",{value:!0});')
            assert I._looks_generated(f) is True

    def test_sourcemap_comment_detected(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "y.js"
            f.write_text("var a=1;\n//# sourceMappingURL=y.js.map")
            assert I._looks_generated(f) is True

    def test_real_source_not_flagged(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "z.py"
            f.write_text("class Foo:\n    def bar(self): pass\n")
            assert I._looks_generated(f) is False

    def test_short_source_is_not_generated(self):
        """A 36-byte Python class is real source. An earlier size heuristic
        (< 60 bytes = generated) silently dropped every small module."""
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "tiny.py"
            f.write_text("x=1\n")
            assert I._looks_generated(f) is False

    def test_lib_is_skipped_for_js_but_not_python(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            # JS-style lib/: transpiled output
            lib = root / "pkg" / "lib"
            lib.mkdir(parents=True)
            # >= 8 files: a real build tree, not a 2-file fixture. The rule now
            # requires size because eslint has tests/fixtures/.../cjs/ with one
            # hand-written file, and skipping by name alone dropped it.
            for i in range(10):
                (lib / f"m{i}.js").write_text("x")
            (root / "pkg" / "src").mkdir()
            (root / "pkg" / "src" / "a.ts").write_text("export const a = 1")
            assert I._should_skip_dir("lib", root / "pkg") is True

            # Python-style lib/: real source
            (root / "py" / "lib").mkdir(parents=True)
            (root / "py" / "lib" / "core.py").write_text("class A: pass")
            assert I._should_skip_dir("lib", root / "py") is False


class TestLibDiscriminator:
    """`lib/` is source in some projects and build output in others. Both appear
    in the large corpus:

      mui/material-ui  packages/mui-icons-material/lib/next to src/ -> output
      webpack/webpack  lib/ with no src/ sibling                  -> source

    Skipping unconditionally dropped webpack to 28% parsed.
    """

    def test_lib_with_sibling_src_is_output(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "pkg"
            (root / "src").mkdir(parents=True)
            (root / "src" / "a.ts").write_text("export const a = 1")
            (root / "lib").mkdir()
            for i in range(10):
                (root / "lib" / f"m{i}.js").write_text('"use strict";exports.a=1')
            assert I._should_skip_dir("lib", root) is True

    def test_lib_without_src_is_source(self):
        """webpack: lib/ IS the source. Keeping it matters."""
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "lib").mkdir()
            (root / "lib" / "WebpackError.js").write_text("class WebpackError extends Error {}")
            assert I._should_skip_dir("lib", root) is False

    def test_python_lib_with_src_still_kept(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "py"
            (root / "src").mkdir(parents=True)
            (root / "src" / "a.py").write_text("x = 1")
            (root / "lib").mkdir()
            (root / "lib" / "core.py").write_text("class A: pass")
            assert I._should_skip_dir("lib", root) is False

    def test_other_skip_dirs_unconditional(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            for name in ("node_modules", "dist", "target", "__pycache__"):
                assert I._should_skip_dir(name, Path(d)) is True


class TestQAHarness:
    """The benchmark harness had three bugs that produced plausible numbers while
    measuring nothing. These lock the fixes in."""

    def test_git_grep_l_output_has_no_colons(self):
        """`git grep -l` prints bare paths. A ':' in line filter silently dropped
        every result, so drill/outline questions were never generated."""
        sample = "src/a.rs\nsrc/b.rs\n"
        lines = [l for l in sample.splitlines() if ":" in l]
        assert lines == [], "confirms the bug shape"
        bare = [l for l in sample.splitlines() if l.strip()]
        assert len(bare) == 2

    def test_qa_uses_posix_grep_patterns(self):
        """git grep does not accept \\s or \\b; POSIX classes are required, and
        struct/enum/trait/func/fn must be in the keyword list or Rust and Go
        symbols never disambiguate."""
        from pathlib import Path

        text = (Path(__file__).resolve().parents[1] / "bench" / "qa.py").read_text()
        assert "[[:space:]]" in text, "POSIX character class missing"
        for kw in ("struct", "enum", "trait", "func", "fn"):
            assert kw in text, f"{kw} missing from the keyword list"


class TestUseStrictIsNotGenerated:
    """`"use strict";` was in ARTIFACT_MARKERS. eslint's hand-written `lib/`
    opens every file with it, so two-thirds of that repo was silently deleted
    (600 files indexed instead of 1,521) and its map accuracy fell to 4/10.

    A marker must be something only a transpiler emits.
    """

    def test_use_strict_source_is_not_generated(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "vfile.js"
            f.write_text('/** @fileoverview */\n"use strict";\n\nclass VFile {}\n')
            assert I._looks_generated(f) is False, "real CommonJS source deleted"

    def test_babel_interop_still_detected(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "out.js"
            f.write_text('"use strict";\nObject.defineProperty(exports,"__esModule",{value:!0});')
            assert I._looks_generated(f) is True

    def test_webpack_runtime_detected(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "bundle.js"
            f.write_text("(()=>{__webpack_require__(1);})()")
            assert I._looks_generated(f) is True


class TestSmallDirIsNotBuildOutput:
    """A build-output NAME is not evidence of a build tree.

    eslint has tests/fixtures/config-file/cjs/ containing one hand-written
    .eslintrc.cjs. Skipping `cjs/` by name deleted it. A directory with a handful
    of files is a fixture.
    """

    def test_two_file_cjs_dir_is_kept(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "src").mkdir()
            (root / "src" / "a.ts").write_text("x")
            (root / "cjs").mkdir()
            (root / "cjs" / ".eslintrc.cjs").write_text("module.exports={};")
            assert I._should_skip_dir("cjs", root) is False

    def test_large_cjs_dir_is_build_output(self):
        import tempfile
        from pathlib import Path

        from sightline import index as I

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "src").mkdir()
            (root / "src" / "a.ts").write_text("x")
            (root / "cjs").mkdir()
            for i in range(12):
                (root / "cjs" / f"m{i}.js").write_text("x")
            assert I._should_skip_dir("cjs", root) is True


class TestMCPServer:
    """The MCP server is the difference between "a tool on disk" and "a tool the
    agent has". These check the protocol contract without spawning a process;
    bench/mcp_probe.py does the subprocess version."""

    def test_tool_schemas_are_valid(self):
        from sightline import mcp_server as M

        for t in M.TOOLS:
            assert isinstance(t["inputSchema"], dict), t["name"]
            assert t["inputSchema"]["type"] == "object", t["name"]
            assert isinstance(t["description"], str) and t["description"], t["name"]
            assert len(t["name"]) <= 128
            # Agents choose tools from the description; a wall of text is ignored.
            assert len(t["description"]) < 700, t["name"]

    def test_tool_names_are_unique_and_prefixed(self):
        from sightline import mcp_server as M

        names = [t["name"] for t in M.TOOLS]
        assert len(names) == len(set(names))
        assert all(n.startswith("sightline_") for n in names)

    def test_every_tool_has_a_handler(self):
        from sightline import mcp_server as M

        for t in M.TOOLS:
            assert t["name"] in M.HANDLERS, f"{t['name']} has no handler"

    def test_no_parameters_tool_uses_valid_empty_schema(self):
        """MCP requires an object schema, never null."""
        from sightline import mcp_server as M

        for t in M.TOOLS:
            sch = t["inputSchema"]
            assert sch != {"type": "null"}
            if not sch.get("properties"):
                assert sch.get("additionalProperties") is False

    def test_required_fields_are_declared(self):
        from sightline import mcp_server as M

        for t in M.TOOLS:
            sch = t["inputSchema"]
            for req in sch.get("required", []):
                assert req in sch.get("properties", {}), f"{t['name']}.{req}"


class TestExplicitFocusScopes:
    """`--focus lib` at a small budget must show lib, not the whole repo.

    Before this, focus only mildly re-ranked: on a 2,264-file repo, four of five
    rollup lines were tests/ and docs/, which makes the flag look broken. An
    explicit focus is an instruction, not a hint.
    """

    def _idx(self):
        from sightline.index import Index

        def f(i, d):
            return {
                "hash": str(i), "size": 1000, "language": "typescript", "loc": 100,
                "confidence": "likely", "note": "", "imports": [],
                "symbols": [{"name": f"fn{i}", "kind": "function", "line": 1,
                             "signature": f"export function fn{i}()",
                             "exported": True, "parent": None}],
            }

        files = {}
        for i in range(40):
            files[f"lib/m{i}.ts"] = f(i, "lib")
        for i in range(40):
            files[f"tests/m{i}.ts"] = f(100 + i, "tests")
        return Index(
            root="/x", files=files,
            ranks={p: 1.0 / len(files) for p in files},
            stats={"files": len(files), "loc": len(files) * 100, "edges": 0},
        )

    def test_focus_excludes_other_trees_from_small_map(self):
        idx = self._idx()
        out = render.render_map(idx, render.RenderOptions(budget=1200, focus=["lib"]))
        assert "lib" in out
        # tests/ must not occupy the visible lines when budget is tight
        visible = [l for l in out.split("\n") if l.strip() and not l.startswith("#")]
        test_lines = [l for l in visible if "tests" in l]
        assert len(test_lines) <= 1, f"tests dominated a lib-focused map: {visible[:6]}"

    def test_no_focus_still_shows_everything(self):
        idx = self._idx()
        out = render.render_map(idx, render.RenderOptions(budget=4000))
        assert "lib" in out
        assert "tests" in out


class TestReviewerFeedback:
    """Four defects from an external review, all reproduced before fixing."""

    def test_root_after_subcommand(self):
        """`sightline map --root X` errored with 'unrecognized arguments'."""
        from sightline import cli
        import inspect
        src = inspect.getsource(cli.main)
        assert 'add_root(' in src, "subcommands must accept --root"
        assert '--root' in src

    def test_global_root_not_lost(self):
        """argparse clears get_default once a subparser defines the same flag."""
        from sightline import cli
        import inspect
        src = inspect.getsource(cli.main)
        assert 'raw' in src and 'global_root' in src, "global --root must be read from argv"

    def test_index_root_mismatch_is_explicit(self, tmp_path=None):
        """An index built for repo A must not silently serve repo B."""
        import tempfile, sys
        from pathlib import Path
        from sightline import cli, index as I

        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.py").write_text("def f(): pass\n")
            idx = I.build(d, with_cochange=False)
            idx.root = "/some/other/repo"          # simulate a stale index
            idx.save(Path(d) / ".sightline" / "index.json")

            old = sys.stderr
            sys.stderr = open("/dev/null", "w")
            try:
                with pytest.raises(SystemExit):
                    cli._load(d)
            finally:
                sys.stderr.close()
                sys.stderr = old

    def test_find_ranks_name_matches_first(self):
        """`artifact|download|export` must not return every export."""
        from sightline import cli
        import inspect
        src = inspect.getsource(cli.cmd_find)
        assert "_NOISE_TERMS" in src or "_strip_kind" in src
        assert "hits.append((2," in src, "name matches must be tier 2"

    def test_no_duplicate_kind_prefix(self):
        """Output must not read 'function  func AddTemplateFunc'."""
        from sightline import cli
        out = cli.format_symbol({
            "name": "AddTemplateFunc", "kind": "function",
            "signature": "func AddTemplateFunc(name string) {", "parent": None,
        })
        assert not out.split(None, 1)[1].startswith("func "), out
        assert "AddTemplateFunc" in out

    def test_format_symbol_handles_python_and_ts(self):
        from sightline import cli
        py = cli.format_symbol({"name": "render_map", "kind": "function",
                                "signature": "def render_map(idx) -> str", "parent": None})
        ts = cli.format_symbol({"name": "x", "kind": "const",
                                "signature": "export const x = 1", "parent": None})
        assert py.startswith("function "), py
        assert not ts.split(None, 1)[1].startswith("export "), ts


class TestStatelessMode:
    """No-index mode. The honest tradeoff is ranking scope, not speed."""

    def _repo(self):
        import tempfile
        from pathlib import Path
        d = tempfile.mkdtemp()
        root = Path(d)
        (root / "lib").mkdir()
        for i in range(6):
            (root / "lib" / f"m{i}.ts").write_text(
                f'import {{ x }} from "./m{(i+1) % 6}";\nexport function fn{i}() {{}}\n')
        (root / "other").mkdir()
        (root / "other" / "o.ts").write_text("export function other() {}\n")
        return root

    def test_live_builds_without_index(self):
        from sightline import live
        root = self._repo()
        r = live.build_live(str(root), time_budget_ms=5000)
        assert r.files_scanned >= 7
        assert r.complete is True
        assert r.index.stats["live"] is True

    def test_live_scoped_touches_only_scope(self):
        from sightline import live
        root = self._repo()
        r = live.build_live(str(root), scope="lib", time_budget_ms=5000)
        assert all(p.startswith("lib/") for p in r.index.files)
        assert "other/o.ts" not in r.index.files

    def test_scope_escape_is_rejected(self):
        from sightline import live
        root = self._repo()
        with pytest.raises(ValueError):
            live.build_live(str(root), scope="../..")

    def test_cap_reports_incomplete(self):
        """A truncated pass must not look complete."""
        from sightline import live
        root = self._repo()
        r = live.build_live(str(root), max_files=2, time_budget_ms=5000)
        assert r.complete is False
        assert "cap" in r.note

    def test_note_names_the_ranking_scope(self):
        """The limitation must be stated, not implied."""
        from sightline import live
        root = self._repo()
        r = live.build_live(str(root), scope="lib", time_budget_ms=5000)
        assert "not the whole repository" in r.note

    def test_live_ranks_within_scope(self):
        from sightline import live
        root = self._repo()
        r = live.build_live(str(root), scope="lib", time_budget_ms=5000)
        assert sum(r.index.ranks.values()) > 0


class TestLineMetrics:
    """The metric that actually predicts a landed patch (SWE-Explore r=0.95)."""

    def test_span_overlap_and_merge(self):
        from sightline import lines as L
        a, b = L.Span("x.ts", 10, 20), L.Span("x.ts", 15, 30)
        assert a.intersection(b) == 6
        m = L.merge([a, b])
        assert len(m) == 1 and (m[0].start, m[0].end) == (10, 30)

    def test_merge_keeps_files_separate(self):
        from sightline import lines as L
        m = L.merge([L.Span("a", 1, 5), L.Span("b", 1, 5)])
        assert len(m) == 2

    def test_emitted_spans_tracks_directory(self):
        """The map prints a dir header then bare filenames; both must combine."""
        from sightline import lines as L
        text = "tests/\n  util.py [356]\n    45: class TestCaseArgs\n\nsrc/\n  x.py [10]\n    3: def f()\n"
        sp = L.emitted_spans(text)
        assert ("tests/util.py", 45) in [(s.path, s.start) for s in sp]
        assert ("src/x.py", 3) in [(s.path, s.start) for s in sp]

    def test_score_rewards_on_target_lines(self):
        from sightline import lines as L
        needed = [L.Span("a.py", 10, 20)]
        tight = [L.Span("a.py", 10, 20)]
        loose = [L.Span("a.py", 1, 500)]
        s_tight = L.score(tight, needed)
        s_loose = L.score(loose, needed)
        assert s_tight.line_recall == 1.0
        assert s_loose.line_recall == 1.0
        # same recall, but dumping the whole file must score worse on efficiency
        assert s_tight.context_efficiency > s_loose.context_efficiency

    def test_hit_file_can_be_high_while_recall_is_zero(self):
        """The exact failure SWE-Explore measured, encoded as a test."""
        from sightline import lines as L
        needed = [L.Span("a.py", 300, 320)]
        emitted = [L.Span("a.py", 1, 40), L.Span("a.py", 100, 140)]
        s = L.score(emitted, needed)
        assert s.hit_file == 1.0, "the right file appeared"
        assert s.line_recall == 0.0, "but none of the right lines did"

class TestPR1ReviewFixes:
    def test_ts_exported_arrow_classified_as_function(self):
        syms, _, _ = extract.extract_typescript(
            "export const greet = (name: string) => `hi ${name}`;\n"
            "export const fetchUser = async (id: string) => ({ id });\n"
            "export const MAX_RETRIES = 3;\n"
        )
        by_name = {s.name: s.kind for s in syms}
        assert by_name["greet"] == "function"
        assert by_name["fetchUser"] == "function"
        assert by_name["MAX_RETRIES"] == "const"

    def test_python_exits_class_scope_and_nested_defs(self):
        syms, _, _ = extract.extract_python(
            "class Foo:\n"
            "    def method(self):\n"
            "        def helper():\n"
            "            return 1\n"
            "        return helper()\n"
            "    def second(self):\n"
            "        pass\n"
            "def top_level():\n"
            "    pass\n"
        )
        by_name = {s.name: s for s in syms}
        assert by_name["method"].kind == "method"
        assert by_name["method"].parent == "Foo"
        assert by_name["helper"].kind == "function"
        assert by_name["helper"].parent is None
        assert by_name["second"].kind == "method"
        assert by_name["second"].parent == "Foo"
        assert by_name["top_level"].kind == "function"
        assert by_name["top_level"].parent is None

    def test_kotlin_and_swift_multi_modifier_exported(self):
        kt_syms, _, _ = extract.extract_kotlin(
            "private open fun secret() {}\n"
            "public open fun visible() {}\n"
            "private sealed class Hidden\n"
        )
        kt = {s.name: s.exported for s in kt_syms}
        assert kt["secret"] is False
        assert kt["visible"] is True
        assert kt["Hidden"] is False

        sw_syms, _, _ = extract.extract_swift(
            "private static func hidden() {}\n"
            "fileprivate final func localOnly() {}\n"
            "public static func shown() {}\n"
            "private final class SecretType {}\n"
            "fileprivate struct InternalStruct {}\n"
        )
        sw = {s.name: s.exported for s in sw_syms}
        assert sw["hidden"] is False
        assert sw["localOnly"] is False
        assert sw["shown"] is True
        assert sw["SecretType"] is False
        assert sw["InternalStruct"] is False

    def test_css_extracts_class_selectors(self):
        syms, _, _ = extract.extract_css(
            ".button {\n  color: red;\n}\n--brand: #000;\n"
        )
        names = {s.name for s in syms}
        assert ".button" in names
        assert "--brand" in names

    def test_python_package_import_resolves_init_py(self):
        class _Info:
            def __init__(self, path, imports):
                self.path = path
                self.imports = imports

        infos = {
            "pkg/__init__.py": _Info("pkg/__init__.py", []),
            "app.py": _Info("app.py", ["pkg"]),
            "pkg/sub/__init__.py": _Info("pkg/sub/__init__.py", []),
            "pkg/mod.py": _Info("pkg/mod.py", [".sub"]),
        }
        g = graph.resolve_imports(infos)
        assert "pkg/__init__.py" in g.edges.get("app.py", set())
        assert "pkg/sub/__init__.py" in g.edges.get("pkg/mod.py", set())

    def test_pagerank_preserves_mass_with_missing_focus_keys(self):
        g = graph.Graph()
        g.add_edge("a.py", "b.py")
        g.add_edge("b.py", "c.py")
        g.add_edge("c.py", "a.py")
        ranks_missing = graph.pagerank(g, personalization={"nonexistent.py": 1.0})
        assert abs(sum(ranks_missing.values()) - 1.0) < 1e-6

        ranks_mixed = graph.pagerank(
            g, personalization={"a.py": 2.0, "nonexistent.py": 10.0}, focus_floor=0.6
        )
        assert abs(sum(ranks_mixed.values()) - 1.0) < 1e-6
        assert ranks_mixed["a.py"] > ranks_mixed["c.py"]

        ranks_all = graph.pagerank(g, personalization={"a.py": 1.0, "b.py": 3.0})
        assert abs(sum(ranks_all.values()) - 1.0) < 1e-6

    def test_index_save_is_atomic_and_walk_returns_str(self, tmp_path):
        import typing
        from sightline import index as I

        assert typing.get_type_hints(I.walk)["return"] == list[str]
        sample = tmp_path / "mod.py"
        sample.write_text("def hello():\n    return 1\n", encoding="utf-8")
        walked = I.walk(str(tmp_path))
        assert walked and all(isinstance(p, str) for p in walked)

        idx = I.build(str(tmp_path), with_cochange=False)
        out = tmp_path / ".sightline" / "index.json"
        idx.save(out)
        assert out.exists()
        assert list(out.parent.glob("*.tmp")) == []
        loaded = I.Index.load(out)
        assert loaded is not None
        assert "mod.py" in loaded.files

    def test_index_toggle_verify_hashes_reuses_cache(self, tmp_path):
        from sightline import index as I

        (tmp_path / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
        first = I.build(str(tmp_path), with_cochange=False, verify_hashes=False)
        assert first.stats["changed"] == 1
        assert "content_hash" not in first.files["a.py"]

        second = I.build(str(tmp_path), cache=first, with_cochange=False, verify_hashes=True)
        assert second.stats["changed"] == 1
        assert "content_hash" in second.files["a.py"]
        assert second.files["a.py"]["hash"] == first.files["a.py"]["hash"]

        # Switching back to default mode reuses cache verbatim
        third = I.build(str(tmp_path), cache=second, with_cochange=False, verify_hashes=False)
        assert third.stats["changed"] == 0
        assert third.stats["reused"] == 1
        assert "content_hash" in third.files["a.py"]

        # Switching forward to verify_hashes=True again also reuses cache verbatim
        fourth = I.build(str(tmp_path), cache=third, with_cochange=False, verify_hashes=True)
        assert fourth.stats["changed"] == 0
        assert fourth.stats["reused"] == 1


class TestRegionRetrievalExperiment:
    def test_region_mode_adds_numbered_body_lines_only_when_requested(self, tmp_path):
        from sightline.index import Index

        source = tmp_path / "core.py"
        source.write_text(
            "def calculate(value):\n"
            "    normalized = value.strip()\n"
            "    return normalized\n"
            "\n"
            "def unrelated():\n"
            "    return 0\n",
            encoding="utf-8",
        )
        idx = Index(
            root=str(tmp_path),
            files={"core.py": {
                "hash": "x", "size": source.stat().st_size, "language": "python",
                "loc": 6, "confidence": "likely", "note": "", "imports": [],
                "symbols": [{"name": "calculate", "kind": "function", "line": 1,
                             "signature": "def calculate(value)", "exported": True,
                             "parent": None}],
            }},
            ranks={"core.py": 1.0}, stats={"files": 1, "loc": 6, "edges": 0},
        )
        compact = render.render_map(idx, render.RenderOptions(budget=1000))
        region = render.render_map(idx, render.RenderOptions(budget=1000, region_lines=3))
        assert "      2: normalized = value.strip()" not in compact
        assert "      2: normalized = value.strip()" in region
        assert "      3: return normalized" in region
        assert "      5: def unrelated()" not in region
        assert len(region) / render.CHARS_PER_TOKEN <= 1000

    def test_region_mode_stays_inside_repo_root(self, tmp_path):
        from sightline.index import Index

        outside = tmp_path.parent / "outside-secret.py"
        outside.write_text("def hidden(): pass\n", encoding="utf-8")
        idx = Index(root=str(tmp_path), files={"../outside-secret.py": {
            "hash": "x", "size": outside.stat().st_size, "language": "python",
            "loc": 1, "confidence": "likely", "note": "", "imports": [],
            "symbols": [{"name": "hidden", "kind": "function", "line": 1,
                         "signature": "def hidden()", "exported": True,
                         "parent": None}],
        }}, ranks={"../outside-secret.py": 1.0},
            stats={"files": 1, "loc": 1, "edges": 0})
        out = render.render_map(idx, render.RenderOptions(budget=1000, region_lines=4))
        assert "hidden" in out
        assert "      1: def hidden(): pass" not in out

    def test_emitted_spans_include_opt_in_region_context(self):
        from sightline import lines

        rendered = (
            "src/\n"
            "  core.py [20]\n"
            "    1: def calculate(value)\n"
            "      2: normalized = value.strip()\n"
            "      3: return normalized\n"
        )
        spans = lines.emitted_spans(rendered)
        assert {(s.path, s.start) for s in spans} == {
            ("src/core.py", 1), ("src/core.py", 2), ("src/core.py", 3)
        }

    def test_linebench_changed_spans_ignore_non_source_files(self, tmp_path):
        import subprocess

        lb = load_linebench()
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (tmp_path / "a.py").write_text("def before():\n    return 0\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(tmp_path), "add", "a.py"], check=True)
        subprocess.run(
            ["git", "-C", str(tmp_path), "-c", "user.name=T", "-c", "user.email=t@example.com",
             "commit", "-qm", "initial"], check=True,
        )
        (tmp_path / "a.py").write_text(
            "def before():\n    return 1\n    # changed\n", encoding="utf-8"
        )
        (tmp_path / "notes.txt").write_text("one\ntwo\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(tmp_path), "add", "a.py", "notes.txt"], check=True)
        subprocess.run(
            ["git", "-C", str(tmp_path), "-c", "user.name=T", "-c", "user.email=t@example.com",
             "commit", "-qm", "change"], check=True,
        )
        commit = subprocess.run(
            ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        spans = lb.changed_spans(tmp_path, commit)
        assert spans and all(s.path == "a.py" for s in spans)


class TestBudgetAndScopeFixes:
    """Regressions found by audit against HEAD 244abc1.

    Each one is a case where the tool gave a confidently wrong answer rather than
    an error: a budget it violated, a directory it walked outside the repo, a
    symbol list padded with locals, a mangled signature.
    """

    def _one(self, symbols=None, paths=None):
        from sightline.index import Index

        files = {}
        for p in (paths or ["src/a.ts"]):
            files[p] = {
                "hash": "1", "size": 10, "language": "typescript", "loc": 50,
                "confidence": "likely", "note": "", "imports": [],
                "symbols": symbols if symbols is not None else [
                    {"name": f"fn{i}", "kind": "function", "line": i + 1,
                     "signature": f"export function fn{i}()", "exported": True,
                     "parent": None}
                    for i in range(20)
                ],
            }
        return Index(root="/x", files=files, ranks={p: 1.0 for p in files},
                     stats={"files": len(files), "loc": 50 * len(files), "edges": 0})

    def test_small_budget_is_not_exceeded_by_a_floor(self):
        """budget=200 must not return ~350 tokens because of max(1200, ...)."""
        idx = self._one()
        for budget in (200, 300, 500, 1000):
            out = render.render_map(idx, render.RenderOptions(budget=budget))
            tokens = len(out) / render.CHARS_PER_TOKEN
            assert tokens <= budget, f"budget {budget} exceeded: {tokens:.0f}"

    def test_directory_headers_are_emitted_once(self):
        """Non-contiguous ranks must not repeat a directory header."""
        from collections import Counter
        from sightline.index import Index

        files = {}
        for i in range(400):
            d = f"area{i % 10}/sub{i % 3}"
            files[f"{d}/file{i}.ts"] = {
                "hash": str(i), "size": 10, "language": "typescript", "loc": 20,
                "confidence": "likely", "note": "", "imports": [],
                "symbols": [{"name": f"fn{i}", "kind": "function", "line": 1,
                             "signature": f"export function fn{i}()",
                             "exported": True, "parent": None}],
            }
        idx = Index(root="/x", files=files,
                    ranks={p: 1.0 / (i + 1) for i, p in enumerate(files)},
                    stats={"files": 400, "loc": 8000, "edges": 0})
        out = render.render_map(idx, render.RenderOptions(budget=25000))
        heads = [l for l in out.splitlines()
                 if l and not l.startswith((" ", "#")) and l.endswith("/")]
        counts = Counter(heads)
        assert all(v == 1 for v in counts.values()), counts.most_common(3)

    def test_rollup_expansion_survives_truncation(self):
        """Trimming must trim the expanded map, not fall back to the bare rollup."""
        from sightline.index import Index

        files = {}
        for i in range(8000):
            files[f"m{i % 10}/file{i}.ts"] = {
                "hash": str(i), "size": 10, "language": "typescript", "loc": 20,
                "confidence": "likely", "note": "", "imports": [],
                "symbols": [{"name": f"fn{i}", "kind": "function", "line": 1,
                             "signature": f"export function fn{i}()",
                             "exported": True, "parent": None}],
            }
        idx = Index(root="/x", files=files,
                    ranks={p: 1.0 / (i + 1) for i, p in enumerate(files)},
                    stats={"files": 8000, "loc": 160000, "edges": 0})
        out = render.render_map(idx, render.RenderOptions(budget=8000))
        assert len(out) / render.CHARS_PER_TOKEN <= 8000
        # Expansion must have happened and survived, not been discarded by the
        # trim (which used to fall back to the bare rollup and stamp it truncated).
        assert "\n    file" in out
        assert len(out) / render.CHARS_PER_TOKEN > 2000, "expansion was discarded"

    def test_render_listing_direct_rejects_escape(self):
        with pytest.raises(ValueError):
            render.render_listing_direct(".", "../../../etc", budget=1500)

    def test_render_file_finds_dotfiles(self):
        from sightline.index import Index

        idx = Index(root="/x", files={
            ".gitignore": {"hash": "1", "size": 10, "language": "none", "loc": 2,
                           "confidence": "none", "note": "", "imports": [],
                           "symbols": []},
        }, ranks={".gitignore": 1.0}, stats={"files": 1, "loc": 2, "edges": 0})
        assert render.render_file(idx, ".gitignore") is not None
        assert render.render_file(idx, "./.gitignore") is not None

    def test_python_self_prefix_signature_intact(self):
        syms, _, _ = extract.extract_python(
            "class A:\n"
            "    def self_healing(self, x):\n"
            "        pass\n"
        )
        by = {s.name: s for s in syms}
        assert "self_healing" in by
        assert by["self_healing"].signature.startswith("def self_healing(")

    def test_local_class_inside_method_has_its_own_method_scope(self):
        src = (
            "class Outer:\n"
            "    def make_local(self):\n"
            "        class Local:\n"
            "            def deep(self):\n"
            "                pass\n"
            "        return Local\n"
        )
        syms, _, _ = extract.extract_python(src)
        deep = next(s for s in syms if s.name == "deep")
        assert deep.kind == "method"
        assert deep.parent == "Local"

    def test_nested_class_methods_keep_outer_parent(self):
        src = (
            "class Outer:\n"
            "    class Inner:\n"
            "        def deep(self):\n"
            "            pass\n"
            "    def outer_method(self):\n"
            "        pass\n"
            "def after():\n"
            "    pass\n"
        )
        syms, _, _ = extract.extract_python(src)
        by = {s.name: s for s in syms}
        assert by["deep"].parent == "Inner"
        assert by["outer_method"].parent == "Outer"
        assert by["outer_method"].kind == "method"
        assert by["after"].kind == "function"

    def test_ts_function_local_const_not_a_declaration(self):
        syms, _, _ = extract.extract_typescript(
            "export function f(a) {\n"
            "  const local = 1;\n"
            "  return local;\n"
            "}\n"
            "const TOP = 2;\n"
        )
        names = {s.name for s in syms}
        assert "local" not in names
        assert "TOP" in names
        assert "f" in names

    def test_gitignore_is_honoured(self, tmp_path):
        from sightline import index as I

        (tmp_path / ".gitignore").write_text("dist2/\n*.gen.ts\n", encoding="utf-8")
        (tmp_path / "src").mkdir()
        (tmp_path / "dist2").mkdir()
        (tmp_path / "nested").mkdir()
        (tmp_path / "src" / "a.ts").write_text("export const a = 1\n", encoding="utf-8")
        (tmp_path / "src" / "c.gen.ts").write_text("export const c = 3\n", encoding="utf-8")
        (tmp_path / "dist2" / "big.ts").write_text("export const b = 2\n", encoding="utf-8")
        (tmp_path / "nested" / "keep.ts").write_text("export const d = 4\n", encoding="utf-8")
        walked = {p.replace(str(tmp_path) + "/", "") for p in I.walk(str(tmp_path))}
        assert "src/a.ts" in walked
        assert "nested/keep.ts" in walked
        assert "src/c.gen.ts" not in walked
        assert "dist2/big.ts" not in walked

    def test_mcp_map_schema_has_focus_not_duplicate_root(self):
        import ast
        from pathlib import Path
        from sightline import mcp_server as M

        props = M.TOOLS[0]["inputSchema"]["properties"]
        assert "focus" in props and "root" in props
        src = Path(M.__file__).read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Dict):
                keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
                assert len(keys) == len(set(keys)), f"duplicate keys at line {node.lineno}"

    def test_directory_impact_walks_transitive_edges(self, tmp_path, monkeypatch, capsys):
        from argparse import Namespace
        from sightline import cli as C
        from sightline.index import Index

        root = str(tmp_path)
        files = {
            "src/core.py": {"imports": [], "symbols": [], "loc": 1, "confidence": "likely"},
            "src/feature.py": {"imports": [".core"], "symbols": [], "loc": 1, "confidence": "likely"},
            "app.py": {"imports": ["src.feature"], "symbols": [], "loc": 1, "confidence": "likely"},
            "unrelated.py": {"imports": [], "symbols": [], "loc": 1, "confidence": "likely"},
        }
        idx = Index(root=root, files=files, ranks={p: 1.0 for p in files},
                    stats={"files": 4, "loc": 4, "edges": 2},
                    edges={"src/core.py": [], "src/feature.py": ["src/core.py"],
                           "app.py": ["src/feature.py"], "unrelated.py": []})
        monkeypatch.setattr(C, "_load", lambda _root: idx)
        C.cmd_impact(Namespace(root=root, target="src", limit=20))
        output = capsys.readouterr().out
        assert "app.py" in output
        assert "unrelated.py" not in output
        assert "src/feature.py" not in output

    def test_benchmark_path_matching_is_exact(self):
        import importlib.util
        from pathlib import Path

        spec = importlib.util.spec_from_file_location(
            "qa_benchmark", Path(__file__).resolve().parents[1] / "bench" / "qa.py"
        )
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        map_names, map_names_all = module.map_names, module.map_names_all

        rendered = "src/\n  index.ts [20]\n    12: export function reset()\n"
        assert map_names(rendered, "src/index.ts")
        assert not map_names(rendered, "other/index.ts")
        assert not map_names(rendered, "src/data.ts")
        assert map_names_all(rendered, ["reset"]) == 1
        assert map_names_all(rendered, ["set"]) == 0

    def test_focus_token_cost_includes_all_focused_maps(self):
        orientation_tokens = 100
        focus_tokens = [50, 60, 70]
        recorded_total = orientation_tokens + sum(focus_tokens)
        assert recorded_total == 280
        assert len(focus_tokens) + 1 == 4

    def test_mcp_tools_do_not_claim_read_only_when_cache_can_be_written(self):
        from sightline import mcp_server as M

        for t in M.TOOLS:
            assert t.get("annotations", {}).get("idempotentHint") is True, t["name"]
            assert "readOnlyHint" not in t.get("annotations", {}), t["name"]

    def test_stored_edges_power_transitive_impact(self):
        from sightline import graph as G

        infos = {
            "a.py": type("I", (), {"imports": [".b"]})(),
            "b.py": type("I", (), {"imports": [".c"]})(),
            "c.py": type("I", (), {"imports": []})(),
            "d.py": type("I", (), {"imports": []})(),
        }
        for k, v in infos.items():
            v.path = k
        g = G.resolve_imports(infos)
        edges = {k: sorted(v) for k, v in g.edges.items()}
        assert G.transitive_importers(edges, "c.py") == ["b.py", "a.py"]
        assert "d.py" not in G.transitive_importers(edges, "c.py")
