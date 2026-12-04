import os
import tempfile
import unittest
from pathlib import Path

import harness_assessment as ha


class PathTests(unittest.TestCase):
    def test_existing_dir_resolves(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ha.normalize_repo_path(f'"{d}"'), Path(d).resolve())

    def test_tilde_expands(self):
        self.assertEqual(ha.normalize_repo_path("~"), Path(os.path.expanduser("~")).resolve())

    def test_missing_or_empty_rejected(self):
        with self.assertRaises(ValueError):
            ha.normalize_repo_path("   ")
        with self.assertRaises(ValueError):
            ha.normalize_repo_path(os.path.join(tempfile.gettempdir(), "does-not-exist-xyz"))


class NormalizeTests(unittest.TestCase):
    def pillars(self, **scores):
        return {"pillars": [{"id": pid, "score": scores.get(pid, 4), "summary": "s", "indicators": []}
                            for pid, _, _ in ha.PILLARS]}

    def test_gate_failure_caps_overall_at_3(self):
        a = ha.normalize(self.pillars(security=1))
        self.assertEqual(a["verdict"]["gate_status"], "fail")
        self.assertEqual(a["verdict"]["overall_score"], 3.0)
        self.assertGreater(a["verdict"]["mean_score"], 3.0)

    def test_gates_pass_keeps_mean(self):
        a = ha.normalize(self.pillars())
        self.assertEqual(a["verdict"]["gate_status"], "pass")
        self.assertEqual(a["verdict"]["overall_score"], 4.0)

    def test_garbage_is_coerced(self):
        a = ha.normalize({"pillars": [{"id": "gates", "score": "99", "indicators": [{"status": "weird"}]}],
                          "timeline": "nope", "recommendations": [{"priority": "urgent"}]})
        gates = next(p for p in a["pillars"] if p["id"] == "gates")
        self.assertEqual(gates["score"], 5)
        self.assertEqual(gates["indicators"][0]["status"], "unknown")
        self.assertEqual(len(a["pillars"]), len(ha.PILLARS))
        self.assertEqual(a["timeline"], [])
        self.assertEqual(a["recommendations"][0]["priority"], "medium")
        self.assertEqual(len(a["workflow"]["steps"]), len(ha.WORKFLOW_STEPS))


class ExtensionsRuleTests(unittest.TestCase):
    INV = {"skills": [{"name": "s"}], "commands": [], "agents": [], "mcp_servers": [], "tools": []}

    def conds(self, **st):
        base = {f"E{i}": "met" for i in range(1, 8)}
        base.update(st)
        return [{"indicator": f"{k} thing", "status": v, "evidence": ""} for k, v in base.items()]

    def score(self, **st):
        return ha.derive_extensions_score(self.conds(**st), self.INV)[0]

    def test_ladder(self):
        self.assertEqual(self.score(), 5)
        self.assertEqual(self.score(E7="absent"), 4)
        self.assertEqual(self.score(E4="absent"), 3)
        self.assertEqual(self.score(E3="partial"), 2)  # a partial pin is not a pass
        self.assertEqual(self.score(E2="absent"), 2)
        self.assertEqual(self.score(E1="absent"), 1)

    def test_unknown_is_lenient_for_e1_to_e3_only(self):
        self.assertEqual(self.score(E2="unknown"), 5)
        self.assertEqual(self.score(E4="unknown"), 3)

    def test_nothing_in_use_passes(self):
        empty = {k: [] for k in ("skills", "commands", "agents", "mcp_servers", "tools")}
        self.assertEqual(ha.derive_extensions_score(self.conds(E1="absent"), empty)[0], 4)

    def test_incomplete_conditions_keep_model_score(self):
        self.assertIsNone(ha.derive_extensions_score(self.conds()[:3], self.INV))

    def test_normalize_overrides_model_score(self):
        data = {"inventory": {"skills": [{"name": "s", "location": "x"}]},
                "pillars": [{"id": "extensions", "score": 3, "summary": "x", "indicators": self.conds(E3="partial")}]}
        p = next(p for p in ha.normalize(data)["pillars"] if p["id"] == "extensions")
        self.assertEqual(p["score"], 2)
        self.assertIn("strict rule", p["summary"])


class RenderTests(unittest.TestCase):
    def test_output_is_escaped_and_self_contained(self):
        a = ha.normalize({"repo": {"name": "<script>x</script>"},
                          "verdict": {"headline": "use `AGENTS.md` & <b>more</b>"},
                          "timeline": [{"when": "2026-01", "milestone": "added `.mcp.json`"}]})
        out = ha.render_html(a, {"generated": "now"})
        self.assertNotIn("<script", out)
        self.assertIn("<code>AGENTS.md</code>", out)
        self.assertIn("&lt;b&gt;more&lt;/b&gt;", out)
        self.assertNotIn("http://", out.replace("http://www.w3.org", ""))
        for section in ("verdict", "pillars", "flow", "timeline", "gaps"):
            self.assertIn(f'id="{section}"', out)

    def test_inventory_rendered_and_escaped(self):
        a = ha.normalize({"inventory": {
            "skills": [{"name": "grill", "location": ".claude/skills/grill/SKILL.md", "description": "<img src=x> interview"}, {"location": "no name"}],
            "mcp_servers": [{"name": "playwright", "config_file": ".mcp.json", "pinned": "maybe"}],
            "agents": "garbage"}})
        self.assertEqual(len(a["inventory"]["skills"]), 1)  # item without a name is dropped
        self.assertEqual(a["inventory"]["agents"], [])
        out = ha.render_html(a, {"generated": "now"})
        self.assertIn('id="inventory"', out)
        self.assertIn("<code>grill</code>", out)
        self.assertNotIn("<img", out)
        self.assertIn("None configured.", out)

    def test_extract_json_from_text(self):
        self.assertEqual(ha._extract_json('here: {"a": 1} done'), {"a": 1})
        self.assertIsNone(ha._extract_json("no json"))


class CommandTests(unittest.TestCase):
    def test_command_is_read_only_and_isolated(self):
        cmd = ha.build_command("claude", Path("."), None, 10)
        self.assertIn("--plugin-dir", cmd)
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "user")
        self.assertIn("Write", cmd[cmd.index("--disallowedTools"):])
        self.assertTrue((ha.PLUGIN_DIR / "skills" / ha.SKILL_NAME / "SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
