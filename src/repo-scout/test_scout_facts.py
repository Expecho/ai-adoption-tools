import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import scout_facts as sf

# assembled at run time so that no secret-looking literal sits in this file
FAKE_SECRET = "Sec" + "ret=" + "Zm9vYmFyMTIzNDU2Nzg5MA"
FAKE_CONN = "Endpoint=https://fixture.invalid;Id=fixtureid;" + FAKE_SECRET


def make_repo(files: dict[str, str], git: bool = True) -> Path:
    d = Path(tempfile.mkdtemp())
    for name, text in files.items():
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    if git:
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "fix: first"]):
            subprocess.run(["git", *args], cwd=d, capture_output=True)
    return d


class FactsTests(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo({
            "src/app.py": "import openai\nprint('x')\n",
            "src/settings.json": json.dumps({"ConnectionStrings": {"cfg": FAKE_CONN}, "Password": "changeme-please", "Token": "abcdefghijklmnop"}),
            "requirements.txt": "flask==2.0\nrequests\n# comment\n",
            "package.json": json.dumps({"dependencies": {"a": "1", "b": "2"}, "devDependencies": {"c": "3"}}),
            "package-lock.json": "{}",
            "tests/test_app.py": "def test_a():\n    assert 1\n\ndef test_b():\n    pass\n\n@pytest.mark.skip\ndef test_c():\n    assert 1\n",
            "web/app.spec.ts": "it('works', () => { expect(1).toBe(1) })\nxit('later', () => {})\n",
            ".github/workflows/ci.yml": "jobs:\n  b:\n    steps:\n      - uses: actions/checkout@v4\n      - uses: org/x@" + "a" * 40 + "\n",
            "Dockerfile": "FROM python:3.8-slim\nFROM node@sha256:abc AS b\n",
            ".env": "API_KEY=thisisarealvalue123\n",
            "id_rsa": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----\n",
            "README.md": "# hi\n", "docs/adr/0001.md": "x",
        })

    def test_secret_scan_reports_files_and_kinds_but_never_values(self):
        facts = sf.gather(self.repo)
        text = json.dumps(facts)
        for value in ("Zm9vYmFyMTIzNDU2Nzg5MA", "thisisarealvalue123", "abcdefghijklmnop", "changeme-please", "fixtureid"):
            self.assertNotIn(value, text)
        hits = {(h["file"], h["kind"]) for h in facts["secret_scan"]["hits"]}
        self.assertIn(("src/settings.json", "App Configuration connection string"), hits)
        self.assertIn(("id_rsa", "private key block"), hits)
        kinds = {h["kind"] for h in facts["secret_scan"]["hits"] if h["file"] == ".env"}
        self.assertEqual(kinds, {"credential-like key=value in a configuration file"})
        generic = next(h for h in facts["secret_scan"]["hits"] if h["file"] == "src/settings.json" and h["kind"].startswith("credential-like"))
        self.assertEqual(generic["hits"], 1)            # Token
        self.assertEqual(generic["placeholder_like"], 1)  # Password: changeme-please
        self.assertIn(".env", facts["secret_scan"]["sensitive_file_names_tracked"])

    def test_counts_are_exact(self):
        facts = sf.gather(self.repo)
        t = facts["tests"]
        self.assertEqual(t["test_files"], 2)
        self.assertEqual(t["tests"], 4)            # 3 python + 1 ts (xit is counted as skipped only)
        self.assertEqual(t["skipped_markers"], 2)  # pytest skip + xit
        self.assertEqual(facts["package_ecosystems"][0]["ecosystem"], "npm")
        eco = {e["ecosystem"]: e for e in facts["package_ecosystems"]}
        self.assertEqual(eco["npm"]["direct_dependencies"], 3)
        self.assertTrue(eco["npm"]["lockfile_committed"])
        self.assertEqual(eco["pip"]["direct_dependencies"], 2)
        self.assertFalse(eco["pip"]["lockfile_committed"])
        d = facts["delivery_and_docs"]
        self.assertEqual(d["github_actions"], {"workflows": 1, "third_party_actions_pinned_to_sha": 1, "third_party_actions_tagged_only": 1})
        self.assertEqual([b["digest_pinned"] for b in d["docker_base_images"]], [False, True])
        self.assertEqual(d["docs"]["adr_files"], 1)
        self.assertEqual(facts["languages_by_file_count"][0]["language"], "Python")

    def test_ai_markers_and_git_activity(self):
        facts = sf.gather(self.repo)
        self.assertIn("OpenAI / Azure OpenAI", [m["marker"] for m in facts["ai_markers"]])
        g = facts["git_activity"]
        self.assertTrue(g["git"])
        self.assertEqual(g["total_commits"], 1)
        self.assertEqual(g["fix_commits_last_12_months"], 1)
        self.assertEqual(g["fix_commits_that_touch_tests"], 1)

    def test_scope_limits_everything_to_a_folder_and_works_without_git(self):
        scoped = sf.gather(self.repo / "tests")
        self.assertEqual(scoped["tracked_files"], 1)
        self.assertEqual(scoped["tests"]["tests"], 3)
        plain = make_repo({"a/test_x.py": "def test_x():\n    assert 1\n"}, git=False)
        facts = sf.gather(plain)
        self.assertEqual(facts["git_activity"], {"git": False})
        self.assertEqual(facts["tests"]["tests"], 1)

    def test_maintainability_is_a_section_and_can_be_left_out_or_selected(self):
        facts = sf.gather(self.repo)
        self.assertIn("maintainability", facts)
        base = json.loads(sf.format_facts(facts, exclude=("maintainability",)))
        self.assertNotIn("maintainability", base)
        self.assertIn("secret_scan", base)
        only = json.loads(sf.format_facts(facts, limit=20000, only=("maintainability", "tests")))
        self.assertEqual(set(only), {"maintainability", "tests"})

    def test_format_stays_within_the_limit(self):
        big = sf.gather(self.repo)
        big["secret_scan"]["hits"] = big["secret_scan"]["hits"] * 40
        self.assertLessEqual(len(sf.format_facts(big, limit=3000)), 3000)


if __name__ == "__main__":
    unittest.main()
