import tempfile
import unittest
from pathlib import Path

import repo_scout as rs
import scout_quality as q

TRACKED = ["apps/api/Endpoints/Webhook.cs", "tools/helm/app/values-prod.yaml", "Directory.Packages.props", "tests/Tenant/IsolationTests.cs",
           ".github/workflows/main.yaml", "docs/adr/0001-use-cosmos.md", "src/Dockerfile"]


class EvidenceTests(unittest.TestCase):
    def check(self, evidence, roots=(), context=""):
        extra = ["apps/api/Some Folder/2 Business Rules/Recovery.cs", "WebServices/Acme.Orders.Api/Dockerfile"]
        return q.check_evidence(evidence, q.build_index(TRACKED + extra), list(roots), context)

    def test_existing_paths_pass_with_line_numbers_and_separators(self):
        self.assertEqual(self.check("apps/api/Endpoints/Webhook.cs:28-53")[0], "ok")
        self.assertEqual(self.check("apps\\api\\Endpoints\\Webhook.cs; tools/helm/app/values-prod.yaml:12")[0], "ok")
        self.assertEqual(self.check("Webhook.cs, Directory.Packages.props")[0], "ok")      # a bare name is found by its suffix
        self.assertEqual(self.check("tests/Tenant/")[0], "ok")                              # a directory
        self.assertEqual(self.check("main.yaml:33 (Bicep Complete mode)")[0], "ok")
        self.assertEqual(self.check("apps/api/Some Folder/2 Business Rules/Recovery.cs:15-60; Directory.Packages.props")[0], "ok")  # a path with spaces
        self.assertEqual(self.check("Api/Dockerfile FROM aspnet:8.0")[0], "ok")        # abbreviated directory: the file exists

    def test_missing_paths_are_flagged(self):
        check, missing = self.check("apps/api/Endpoints/Invented.cs:10")
        self.assertEqual((check, missing), ("missing", ["apps/api/Endpoints/Invented.cs"]))
        check, missing = self.check("apps/api/Endpoints/Webhook.cs and apps/api/Endpoints/Ghost.cs")
        self.assertEqual((check, missing), ("partial", ["apps/api/Endpoints/Ghost.cs"]))
        self.assertEqual(self.check("Nope.cs")[0], "missing")
        self.assertEqual(self.check("apps/api/Endpoints/Webhook.cs; tools/Invented/Thing.cs")[0], "partial")

    def test_things_that_are_not_paths_are_not_held_against_the_finding(self):
        for text in ("12 of 30 runs failed", "System.Text.Json 8.0", "net8.0, v1.2.3", "gh run list --limit 30", "https://example.com/a/b.json",
                     "az monitor metrics list", "Microsoft.Extensions.Http.Resilience", "appsettings.Production.json", "e.g. Polly", "",
                     "982 tracked .cs files and 12 .bicep, 34 .ps1", ".sln, .vbproj", "grep of .cs/.ts/.tsx/.razor", "about 2898 .ts/.tsx files"):
            self.assertIn(self.check(text)[0], ("none", "ok"), text)

    def test_a_claimed_absence_is_not_checked(self):
        self.assertEqual(self.check("CODEOWNERS, .github/CODEOWNERS, docs/CODEOWNERS", context="No CODEOWNERS file exists")[0], "none")
        self.assertEqual(self.check("apps/Ghost/Missing.cs", context="Authorization is missing here")[0], "none")
        self.assertEqual(self.check("apps/Ghost/Missing.cs", context="Authorization is enforced")[0], "missing")
        self.assertEqual(self.check("apps/api/Endpoints/Webhook.cs", context="No signature check")[0], "ok")  # a found file still counts

    def test_absence_inside_the_evidence_text_is_not_held_against_the_finding(self):
        self.assertEqual(self.check("apps/api/Endpoints/Webhook.cs:46; no conftest.py or fixtures")[0], "ok")
        self.assertEqual(self.check("no pytest.ini, .coveragerc or pyproject.toml; Directory.Packages.props has no pytest-cov")[0], "ok")
        self.assertEqual(self.check("apps/api/Endpoints/Webhook.cs; tools/Invented/Thing.cs")[0], "partial")  # no negation: still caught

    def test_a_file_name_that_looks_like_a_negation_does_not_silence_the_check(self):
        for name in ("apps/Ghost/Missing.cs", "apps/Ghost/no-data.json", "apps/Ghost/Empty.cs", "apps/Ghost/not_found.py"):
            self.assertEqual(self.check(name)[0], "missing", name)
            self.assertEqual(self.check(name, context="Authorization is enforced")[0], "missing", name)

    def test_live_and_doc_only_are_labelled_not_checked(self):
        self.assertEqual(self.check("live: gh api repos/o/r/branches/main/protection: 2 reviews")[0], "live")
        self.assertEqual(self.check("doc only: README.md says all endpoints require auth")[0], "doc")

    def test_untracked_files_that_exist_on_disk_count(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ssl").mkdir()
            (Path(d) / "ssl" / "localhost.key").write_text("x")
            self.assertEqual(self.check("ssl/localhost.key", [Path(d)])[0], "ok")
            self.assertEqual(self.check("ssl/localhost.key")[0], "missing")

    def test_validate_walks_the_whole_briefing_and_counts(self):
        data = {"security": {"findings": [{"aspect": "a", "evidence": "apps/api/Endpoints/Webhook.cs:1"},
                                          {"aspect": "b", "evidence": "nowhere/Gone.cs"}, {"aspect": "c", "evidence": "live: x"}]},
                "tech_stack": [{"name": "x", "evidence": "doc only: README"}], "other": "no evidence key"}
        counts = q.validate_evidence(data, TRACKED, [])
        self.assertEqual((counts["citations"], counts["ok"], counts["missing"], counts["live"], counts["doc"]), (4, 1, 1, 1, 1))
        self.assertEqual(counts["paths_checked"], 2)
        self.assertEqual(counts["paths_missing"], 1)
        self.assertEqual(data["security"]["findings"][1]["check"], "missing")
        self.assertEqual(data["security"]["findings"][1]["missing"], "nowhere/Gone.cs")

    def test_report_shows_the_check(self):
        raw = {"security": {"findings": [{"aspect": "x", "status": "good", "finding": "f", "evidence": "nowhere/Gone.cs"}]}}
        q.validate_evidence(raw, TRACKED, [])
        out = rs.render_html(rs.normalize(raw), {"generated": "now", "evidence": q.validate_evidence(raw, TRACKED, [])})
        self.assertIn("not found in the repository", out)
        self.assertIn("nowhere/Gone.cs", out)


def fnd(statuses, aspect="Thing"):
    return [{"aspect": f"{aspect} {i}", "status": s, "finding": "f", "evidence": ""} for i, s in enumerate(statuses)]


class RatingTests(unittest.TestCase):
    def norm(self, **sections):
        return rs.normalize(sections)

    def test_rating_follows_the_mix_of_findings(self):
        n = self.norm(security={"rating": 5, "owasp": fnd(["good"] * 6 + ["partial"] * 2 + ["concern"] * 2)})
        self.assertEqual(q.apply_ratings(n)["security"]["rating"], 4.0)   # 6.0+1.0 of 10 points = 0.7 -> 3.8 -> 4.0
        self.assertEqual(n["security"]["model_rating"], 5)
        self.assertIn("derived from 10 findings (6 good, 2 partial, 2 concern)", n["security"]["rating_note"])
        self.assertIn("the scout itself rated it 5", n["security"]["rating_note"])

    def test_the_rule_is_the_same_whatever_the_model_says(self):
        a = q.apply_ratings(self.norm(security={"rating": 1, "owasp": fnd(["good"] * 10)}))["security"]["rating"]
        b = q.apply_ratings(self.norm(security={"rating": 5, "owasp": fnd(["good"] * 10)}))["security"]["rating"]
        self.assertEqual((a, b), (5.0, 5.0))

    def test_few_findings_keep_the_scouts_rating(self):
        n = q.apply_ratings(self.norm(security={"rating": 4, "owasp": fnd(["concern", "concern"])}))
        self.assertEqual(n["security"]["rating"], 4.0)
        self.assertEqual(n["security"]["rating_note"] if "rating_note" in n["security"] else "", "")

    def test_a_committed_secret_caps_security(self):
        findings = fnd(["good"] * 9) + [{"aspect": "Committed secret", "status": "concern", "finding": "A connection string with a secret is committed", "evidence": ""}]
        n = q.apply_ratings(self.norm(security={"rating": 5, "findings": findings}))
        self.assertEqual(n["security"]["rating"], 2.5)
        self.assertIn("capped at 2.5 by a committed secret", n["security"]["rating_note"])

    def test_caps_for_isolation_dependencies_and_tests(self):
        n = q.apply_ratings(self.norm(
            data_isolation={"levels": fnd(["good"] * 8), "violations": [{"title": "t", "severity": "high"}]},
            dependencies={"findings": fnd(["good"] * 6), "lifecycle": [{"component": ".NET 6", "status": "eol"}], "licences": [{"licence": "AGPL", "risk": "high"}]},
            tests={"findings": fnd(["good"] * 8), "gaps": [{"area": f"g{i}", "severity": "high", "detail": "d"} for i in range(3)]}))
        self.assertEqual(n["data_isolation"]["rating"], 2.0)
        self.assertEqual(n["dependencies"]["rating"], 2.5)
        self.assertEqual(n["tests"]["rating"], 2.5)

    def test_dimensioned_sections_use_the_mean_of_derived_dimension_ratings(self):
        dims = [{"dimension": d, "rating": 5, "summary": "s"} for d in ("Concurrency", "Parallelisation", "Tech stack")]
        findings = fnd(["concern", "concern", "partial"], "Concurrency") + fnd(["good", "good"], "Parallelisation")
        n = q.apply_ratings(self.norm(scalability={"rating": 5, "dimensions": dims, "findings": findings}))
        s = n["scalability"]
        by = {d["dimension"]: d["rating"] for d in s["dimensions"]}
        self.assertEqual(by["Concurrency"], 1.5)       # 0.5 of 3 points -> 1 + 4/6
        self.assertEqual(by["Parallelisation"], 5.0)
        self.assertEqual(by["Tech stack"], 5.0)         # fewer than two findings: the scout's rating is kept
        self.assertEqual(s["rating"], 4.0)             # mean of 1.5, 5 and 5 = 3.83
        self.assertEqual(q.apply_ratings(n)["scalability"]["rating"], 4.0)  # applying it again changes nothing
        self.assertEqual(s["model_rating"], 5)
        self.assertEqual(s["dimensions"][0]["model_rating"], 5)

    def test_ratings_appear_in_the_report_with_their_note(self):
        raw = {"security": {"rating": 5, "owasp": fnd(["concern"] * 4)}}
        out = rs.render_html(rs.normalize(raw), {"generated": "now"})
        self.assertIn("Rating derived from 4 findings", out)


if __name__ == "__main__":
    unittest.main()
