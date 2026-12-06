import subprocess
import tempfile
import unittest
from pathlib import Path

import scout_maintainability as sm

LONG_CS = """namespace App
{
    public class Orders
    {
        public int Total(int a)
        {
            return a;
        }

        public string Decide(int x, string kind)
        {
            if (x > 1 && kind == "a")
            {
                for (var i = 0; i < x; i++)
                {
                    if (i % 2 == 0 || kind == "b")
                    {
                        while (x > 0)
                        {
                            x--;
                        }
                    }
                }
            }
            else if (x < 0)
            {
                return x > -5 ? "small" : "big";
            }
            return kind;
        }
    }
}
"""
PY = '''def small(a):
    return a


def branching(x, y):
    if x and y:
        for i in range(x):
            if i % 2 or y:
                while y:
                    y -= 1
    elif x < 0:
        raise ValueError
    return x


class K:
    def method(self):
        try:
            return 1
        except Exception:
            return 2
'''
VB = """Public Class C
    Public Sub Run(x As Integer)
        If x > 1 AndAlso x < 5 Then
            For i = 0 To x
            Next
        ElseIf x = 0 Then
        End If
    End Sub

    Private Function Name() As String
        Return "n"
    End Function
End Class
"""
TS = """export function route(req: Request) {
  if (req.a) {
    return 1;
  }
  return 2;
}

const handler = async (x: number) => {
  switch (x) {
    case 1:
      return 'a';
    case 2:
      return 'b';
  }
  return x ? 'y' : 'n';
};
"""


class FunctionTests(unittest.TestCase):
    def test_csharp_methods_with_allman_braces(self):
        fs = {f["name"]: f for f in sm.functions_in("a/Orders.cs", LONG_CS)}
        self.assertEqual(set(fs), {"Total", "Decide"})
        self.assertEqual(fs["Total"]["complexity"], 1)
        # if, &&, for, if, ||, while, else if, ternary = 8 decision points
        self.assertEqual(fs["Decide"]["complexity"], 9)
        self.assertGreaterEqual(fs["Decide"]["nesting"], 4)
        self.assertEqual(fs["Decide"]["line"], 10)
        self.assertGreater(fs["Decide"]["lines"], 15)

    def test_python_functions_by_indentation(self):
        fs = {f["name"]: f for f in sm.functions_in("a.py", PY)}
        self.assertEqual(set(fs), {"small", "branching", "method"})
        self.assertEqual(fs["small"]["complexity"], 1)
        self.assertEqual(fs["branching"]["complexity"], 1 + 8 - 1)  # if, and, for, if, or, while, elif = 7 decision points
        self.assertGreaterEqual(fs["branching"]["nesting"], 3)
        self.assertEqual(fs["method"]["complexity"], 2)

    def test_vb_subs_and_functions(self):
        fs = {f["name"]: f for f in sm.functions_in("a.vb", VB)}
        self.assertEqual(set(fs), {"Run", "Name"})
        self.assertEqual(fs["Run"]["complexity"], 1 + 4)  # If, AndAlso, For, ElseIf
        self.assertIsNone(fs["Run"]["nesting"])

    def test_typescript_functions_and_arrows(self):
        fs = {f["name"]: f for f in sm.functions_in("a.ts", TS)}
        self.assertEqual(set(fs), {"route", "handler"})
        self.assertEqual(fs["handler"]["complexity"], 1 + 3)  # two cases and the ternary
        self.assertEqual(sm.functions_in("a.txt", TS), [])
        self.assertEqual(sm.functions_in("a.cs", "no functions here\nint x = 3;\n"), [])

    def test_control_statements_and_calls_are_not_functions(self):
        cs = "class A\n{\n    void M()\n    {\n        if (x)\n        {\n            Foo(1);\n        }\n        return Bar(2);\n    }\n}\n"
        self.assertEqual([f["name"] for f in sm.functions_in("a.cs", cs)], ["M"])


class DuplicationTests(unittest.TestCase):
    BLOCK = "\n".join(f"    value_{i} = compute_something({i}) + other_value_{i}" for i in range(12)) + "\n"

    def test_a_copied_block_is_found_and_unique_code_is_not(self):
        texts = {"src/a.py": "def a():\n" + self.BLOCK + "    return 1\n", "src/b.py": "def b():\n" + self.BLOCK + "    return 2\n",
                 "src/c.py": "\n".join(f"unique_line_number_{i} = {i} * 7919" for i in range(30)) + "\n"}
        d = sm.duplication(texts, list(texts))
        self.assertGreaterEqual(d["duplicated_lines"], 12)
        self.assertGreater(d["duplicated_share"], 0.3)
        self.assertEqual(d["top_pairs"][0]["files"], ["src/a.py", "src/b.py"])
        self.assertGreaterEqual(d["top_pairs"][0]["duplicated_lines_about"], 12)
        self.assertNotIn("src/c.py", " ".join(d["top_pairs"][0]["files"]))

    def test_imports_braces_comments_and_generated_files_are_ignored(self):
        boiler = "\n".join(f"import module_number_{i}" for i in range(10)) + "\n" + "\n".join("{" for _ in range(10)) + "\n"
        comments = "\n".join(f"# a long comment that repeats number {i % 2}" for i in range(12)) + "\n"
        texts = {"a.py": boiler + comments, "b.py": boiler + comments, "x.designer.cs": self.BLOCK * 2, "y.designer.cs": self.BLOCK * 2}
        self.assertEqual(sm.duplication(texts, list(texts))["duplicated_lines"], 0)

    def test_a_block_repeated_inside_one_file_counts(self):
        texts = {"a.py": self.BLOCK + "x = 1\n" * 3 + "\n".join(f"filler_{i} = unique_filler_value_{i}" for i in range(8)) + "\n" + self.BLOCK}
        self.assertGreater(sm.duplication(texts, list(texts))["duplicated_lines"], 0)


class HygieneTests(unittest.TestCase):
    def test_markers_suppressions_and_commented_out_code(self):
        texts = {"a.py": "# TODO: x\n# FIXME later\nx = 1  # noqa\ny: int = 'a'  # type: ignore\n# if x:\n#     return 3;\nz = 3\n",
                 "b.ts": "// HACK around the bug\nconst a: any = 1; // @ts-ignore\n// eslint-disable-next-line\n",
                 "c.cs": "#pragma warning disable CS0168\n[SuppressMessage(\"a\", \"b\")]\n// var x = Foo();\nclass C {}\n"}
        h = sm.hygiene(texts, list(texts))
        self.assertEqual(h["debt_markers"]["total"], 3)
        self.assertEqual(h["debt_markers"]["by_kind"], {"TODO": 1, "FIXME": 1, "HACK": 1})
        s = h["suppressed_warnings"]["by_kind"]
        self.assertEqual(s["noqa"], 1)
        self.assertEqual(s["type: ignore"], 1)
        self.assertEqual(s["@ts-ignore / @ts-nocheck / @ts-expect-error"], 1)
        self.assertEqual(s["eslint-disable"], 1)
        self.assertEqual(s["#pragma warning disable"], 1)
        self.assertEqual(s["SuppressMessage"], 1)
        self.assertEqual(s["TypeScript any (: any, as any)"], 1)
        self.assertEqual(h["commented_out_code_lines"]["total"], 3)


class SizeChurnAndToolingTests(unittest.TestCase):
    def test_sizes_exclude_tests_and_report_the_worst(self):
        texts = {"src/Big.cs": LONG_CS * 3, "tests/BigTests.cs": LONG_CS * 40, "src/small.py": PY}
        size, lines = sm.sizes(texts, list(texts))
        self.assertEqual(size["production_files"], 2)
        self.assertEqual(size["largest_files"][0]["file"], "src/Big.cs")
        self.assertEqual(size["most_complex_functions"][0]["name"], "Decide")
        self.assertEqual(size["most_complex_functions"][0]["complexity"], 9)
        self.assertEqual(size["functions_with_complexity_over_15"], 0)
        self.assertEqual(lines["tests/BigTests.cs"], len([l for l in (LONG_CS * 40).splitlines() if l.strip()]))

    def test_churn_ranks_by_commits_and_size_and_flags_one_dominant_author(self):
        d = Path(tempfile.mkdtemp())
        (d / "src").mkdir()

        def git(*a, email="a@example.com"):
            subprocess.run(["git", "-c", "user.name=t", f"-c", f"user.email={email}", *a], cwd=d, capture_output=True, check=True)

        git("init", "-q")
        for i in range(6):
            (d / "src/hot.py").write_text("\n".join(f"line_{k} = {i}" for k in range(60)), encoding="utf-8")
            (d / "src/cold.py").write_text("x = 1\n" * 5, encoding="utf-8") if i == 0 else None
            git("add", "-A")
            git("commit", "-q", "-m", f"change {i}", email="solo@example.com")
        (d / "src/hot.py").write_text("changed\n", encoding="utf-8")
        git("add", "-A")
        git("commit", "-q", "-m", "other author", email="other@example.com")
        c = sm.churn(d, {"src/hot.py": 60, "src/cold.py": 5})
        self.assertTrue(c["git"])
        self.assertEqual(c["hotspots"][0]["file"], "src/hot.py")
        self.assertEqual(c["hotspots"][0]["commits_last_12_months"], 7)
        self.assertEqual(c["hotspots"][0]["distinct_authors"], 2)
        self.assertGreaterEqual(c["hotspots"][0]["top_author_share"], 0.8)
        self.assertEqual(c["hotspots_with_one_dominant_author"], 1)
        self.assertEqual(sm.churn(Path(tempfile.mkdtemp()), {}), {"git": False})

    def test_gather_measures_production_and_test_duplication_apart(self):
        block = "\n".join(f"    value_{i} = compute_something({i}) + other_value_{i}" for i in range(12)) + "\n"
        texts = {"src/a.py": "def a():\n" + block, "src/b.py": "def b():\n" + block, "tests/test_a.py": "def t():\n" + block, "tests/test_b.py": "def u():\n" + block,
                 "src/c.py": "\n".join(f"unique_{i} = {i} * 7919" for i in range(20)) + "\n"}
        m = sm.gather(Path(tempfile.mkdtemp()), list(texts), texts)
        self.assertGreater(m["duplication"]["production_code"]["duplicated_share"], 0.3)
        self.assertGreater(m["duplication"]["test_code"]["duplicated_share"], 0.5)
        self.assertEqual(m["duplication"]["production_code"]["top_pairs"][0]["files"], ["src/a.py", "src/b.py"])
        self.assertEqual(m["duplication"]["test_code"]["top_pairs"][0]["files"], ["tests/test_a.py", "tests/test_b.py"])
        self.assertEqual(set(m), {"note", "size_and_complexity", "duplication", "hygiene", "change_hotspots", "tooling"})

    def test_tooling_detection(self):
        files = [".editorconfig", "Directory.Build.props", "web/tsconfig.json", ".github/workflows/ci.yml", ".husky/pre-commit", "sonar-project.properties", "eslint.config.mjs"]
        texts = {"Directory.Build.props": "<TreatWarningsAsErrors>true</TreatWarningsAsErrors><Nullable>enable</Nullable><EnableNETAnalyzers>true</EnableNETAnalyzers>",
                 "web/tsconfig.json": '{"compilerOptions": {"strict": true}}', ".github/workflows/ci.yml": "steps:\n  - run: npm run lint\n"}
        t = sm.tooling(files, texts)
        self.assertTrue(t["editorconfig"] and t["eslint"] and t["sonar_config"] and t["pre_commit"] and t["lint_or_format_step_in_ci"])
        self.assertEqual(t["dotnet_analyzers"], {"treat_warnings_as_errors": True, "nullable_enabled": True, "net_analyzers": True, "global_analyzer_config": False})
        self.assertTrue(t["typescript_strict"])
        bare = sm.tooling(["a.py"], {})
        self.assertFalse(bare["editorconfig"] or bare["eslint"] or bare["lint_or_format_step_in_ci"])
        self.assertIsNone(bare["dotnet_analyzers"])
        self.assertIsNone(bare["typescript_strict"])


if __name__ == "__main__":
    unittest.main()
