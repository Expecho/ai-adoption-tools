import re
import unittest

import repo_scout as rs
import scout_export as ex
from test_scout_diagrams import sample_briefing


class MermaidTests(unittest.TestCase):
    def setUp(self):
        self.a = sample_briefing()

    def test_containers_flowchart(self):
        m = ex.mermaid_containers("Acme", self.a["architecture"])
        self.assertTrue(m.startswith("flowchart LR\n"))
        for text in ('subgraph sys["Acme"]', "web<br/>Single-page app · Angular", '[("docdb', "-->|", "PayCo", "(("):
            self.assertIn(text, m)
        self.assertEqual(sum(1 for l in m.splitlines() if l.strip() == "end"), 1)
        self.assertEqual(ex.mermaid_containers("x", {"components": [], "actors": [], "externals": [], "relations": []}), "")
        ids = re.findall(r"^\s+(\w+)(?:\(\(|\[\(|\[\[|\[|\{\{)", m, re.M)
        self.assertEqual(len(ids), len(set(ids)))

    def test_hostile_text_cannot_break_out_of_a_label(self):
        evil = rs.normalize({"architecture": {
            "components": [{"name": 'a"]\n    x[("injected', "kind": "api", "responsibility": "r"}, {"name": "b", "kind": "api", "responsibility": "r"}],
            "relations": [{"from": 'a"]\n    x[("injected', "to": "b", "mechanism": 'x"| y --> z; click a "javascript:alert(1)'}]}})["architecture"]
        m = ex.mermaid_containers('s"\nend', evil)
        self.assertNotIn('injected"', m)
        self.assertNotIn("\n    x[", m)
        self.assertNotIn('click a "', m)
        for line in m.splitlines():
            self.assertEqual(line.count('"') % 2, 0, line)  # every label is closed

    def test_deployment_flowchart_nests_and_survives_cycles(self):
        m = ex.mermaid_deployment(self.a["deployment"]["topology"])
        self.assertTrue(m.startswith("flowchart TB\n"))
        self.assertEqual(sum(1 for l in m.splitlines() if l.strip().startswith("subgraph")), sum(1 for l in m.splitlines() if l.strip() == "end"))
        for text in ("prod", "AKS cluster", "api namespace", 'h2_0["api"]', "loop-a", "loop-b"):
            self.assertIn(text, m)
        self.assertEqual(ex.mermaid_deployment([]), "")


class MarkdownTests(unittest.TestCase):
    def test_full_report(self):
        a = sample_briefing()
        a["security"]["owasp"] = [{"aspect": "A01 | Broken", "status": "concern", "finding": "line1\nline2 | pipe", "evidence": "x.cs", "check": "missing", "missing": "x.cs"}]
        md = ex.to_markdown(a, {"generated": "now", "failed": ["ai"], "scope": "apps/api"})
        for text in ("# Repo scout: Acme", "Scope: apps/api", "**Not assessed:** ai", "## Scores", "## 3. Architecture", "```mermaid", "flowchart LR", "flowchart TB",
                     "### Containers (C4 level 2)", "## 10. Tests", "## Risks and recommendations", "CONCERN", "(not found in the repository: x.cs)"):
            self.assertIn(text, md)
        self.assertIn("A01 \\| Broken", md)         # a pipe cannot split a table row
        self.assertNotIn("line1\nline2", md)        # a newline cannot split a table row
        rows = [l for l in md.splitlines() if l.startswith("|") and "A01" in l]
        self.assertEqual(len(rows), 1)
        self.assertEqual(md.count("```"), 4)

    def test_maintainability_in_the_markdown(self):
        n = rs.normalize({"maintainability": {"rating": 3, "summary": "s", "verdict": "v", "hotspots": [{"file": "a.cs", "reason": "big | ugly", "advice": "split"}],
                                              "findings": [], "measured": {"size_and_complexity": {"code_files": 2, "most_complex_functions": [{"file": "a.cs", "name": "M", "line": 1, "lines": 9, "complexity": 20}]},
                                                                           "duplication": {"production_code": {"duplicated_share": 0.05}}, "hygiene": {}, "change_hotspots": {}}}})
        md = ex.to_markdown(n, {"generated": "now"})
        for text in ("## 11. Maintainability 3/5", "### Hardest to change", "big \\| ugly", "### Measured (approximate", "| M | a.cs:1 | 20 | 9 |"):
            self.assertIn(text, md)

    def test_empty_briefing_still_renders(self):
        md = ex.to_markdown(rs.normalize({}))
        self.assertIn("# Repo scout: repository", md)
        self.assertNotIn("```mermaid", md)
        self.assertIn("## Risks and recommendations", md)


if __name__ == "__main__":
    unittest.main()
