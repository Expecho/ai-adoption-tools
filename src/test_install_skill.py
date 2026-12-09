import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import install_skill as inst


def front_matter(skill_md: Path) -> dict:
    front = skill_md.read_text(encoding="utf-8").split("---", 2)[1]
    return dict(re.findall(r"^([a-z-]+):\s*(.+)$", front, re.M))


def help_flags(script: Path) -> set[str]:
    out = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True).stdout
    return set(re.findall(r"--[a-z-]+", out))


class InstallTests(unittest.TestCase):
    def test_both_tools_can_be_installed(self):
        self.assertEqual(inst.tools(), ["harness-assessment", "repo-scout"])

    def test_every_skill_file_is_well_formed_and_names_real_scripts_and_flags(self):
        for tool in inst.tools():
            folder = inst.HERE / tool
            fields = front_matter(folder / "SKILL.md")
            self.assertEqual(fields["name"], tool)
            self.assertIn("description", fields)
            self.assertEqual(fields["disable-model-invocation"], "true", tool)   # a run costs money: only the user starts it
            text = (folder / "SKILL.md").read_text(encoding="utf-8")
            scripts = re.findall(r"SKILL_DIR/(\w+\.py)", text)
            self.assertTrue(scripts, tool)
            known = set().union(*(help_flags(folder / s) for s in set(scripts)))
            for script in scripts:
                self.assertTrue((folder / script).is_file(), script)
            for flag in re.findall(r"`(--[a-z-]+)", text):
                self.assertIn(flag, known, f"{tool}: {flag}")

    def test_install_copies_the_program_and_leaves_out_tests_and_caches(self):
        needed = {"repo-scout": ["SKILL.md", "repo_scout.py", "scout_workspace.py", "scout_verify.py", "plugin/verify.md", "plugin/agents/security-scout.md"],
                  "harness-assessment": ["SKILL.md", "harness_assessment.py", "plugin/.claude-plugin/plugin.json", "plugin/skills/assess/SKILL.md"]}
        for tool, files in needed.items():
            with tempfile.TemporaryDirectory() as d:
                target = inst.install(tool, Path(d))
                names = {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}
                for f in files:
                    self.assertIn(f, names, f"{tool}: {f}")
                self.assertFalse([n for n in names if n.split("/")[-1].startswith("test_") or "evals/" in n or n.endswith(".pyc")], tool)

    def test_the_installed_copies_run_on_their_own(self):
        for tool, script in (("repo-scout", "repo_scout.py"), ("harness-assessment", "harness_assessment.py")):
            with tempfile.TemporaryDirectory() as d:
                target = inst.install(tool, Path(d))
                r = subprocess.run([sys.executable, str(target / script), "--help"], capture_output=True, text=True, cwd=d)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue((target / "plugin").is_dir())

    def test_command_line_unknown_tool_and_list(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(inst.main(["nope", "--dest", d]), 2)
            self.assertEqual(inst.main(["repo-scout", "--dest", d]), 0)
            self.assertTrue((Path(d) / "repo-scout" / "SKILL.md").is_file())
            self.assertEqual(inst.main(["--list"]), 0)


if __name__ == "__main__":
    unittest.main()
