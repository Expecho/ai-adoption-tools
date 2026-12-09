import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import repo_scout as rs
import scout_export as ex
import scout_verify as sv


def briefing() -> dict:
    return {
        "repo": {"name": "demo"},
        "overview": {"headline": "Order system.", "purpose": "Takes orders.", "capabilities": ["Create orders", "Refund orders"],
                     "integrations": [{"name": "Stripe", "description": "Payments", "evidence": "src/Pay.cs:10"}]},
        "security": {"rating": 3, "summary": "ok", "findings": [
            {"aspect": "Authentication", "status": "concern", "finding": "No authentication on the API.", "evidence": "src/Program.cs:12"},
            {"aspect": "Secrets", "status": "good", "finding": "Secrets come from Key Vault.", "evidence": "src/Vault.cs"}],
            "owasp": [], "data_protection": []},
        "data_isolation": {"rating": 3, "summary": "s", "levels": [], "violations": [
            {"title": "Tenant id from header", "detail": "The tenant is taken from a header.", "evidence": "src/Tenant.cs:5", "severity": "high"}]},
        "maintainability": {"rating": 3, "summary": "s", "findings": [], "measured": {"findings": [{"finding": "measured by the harness", "evidence": "x.cs"}]}},
        "separation": {"summary": "s", "coverage": {}, "endpoints": [
            {"id": "E1", "route": "/a", "verdict": "violation", "severity": "high", "summary": "No owner check.", "evidence": "src/A.cs:1"},
            {"id": "E2", "route": "/b", "verdict": "ok", "severity": "low", "summary": "Scoped.", "evidence": "src/B.cs:1"}],
            "code": [{"file": "src/Q.cs", "verdict": "risk", "severity": "medium", "why": "Raw SQL without a tenant filter.", "evidence": "src/Q.cs:9"}]},
        "risks": [{"title": "Open API", "detail": "Anyone can call it.", "severity": "high"}],
        "recommendations": [{"title": "Add auth", "detail": "Do it.", "priority": "high"}],
    }


def by_label(claims, label):
    return next(c for c in claims if c.label == label)


class CollectTests(unittest.TestCase):
    def test_claims_are_the_statements_that_can_be_checked_most_serious_first(self):
        claims = sv.collect(briefing())
        labels = [c.label for c in claims]
        self.assertIn("Authentication", labels)
        self.assertIn("Tenant id from header", labels)
        self.assertIn("Open API", labels)
        self.assertIn("/a", labels)                                   # an endpoint that is a violation
        self.assertNotIn("/b", labels)                                # an endpoint that is fine is not re-checked
        self.assertIn("Create orders", labels)                        # overview capability
        self.assertIn("Stripe", labels)                               # overview integration
        self.assertIn("headline", labels)
        self.assertNotIn("measured by the harness", [c.statement() for c in claims])   # harness measurements are not claims
        self.assertNotIn("Add auth", labels)                          # recommendations are actions, not claims
        priorities = [c.priority for c in claims]
        self.assertEqual(priorities, sorted(priorities))
        self.assertEqual(len({c.id for c in claims}), len(claims))

    def test_the_view_sent_to_the_verifier_has_the_claim_and_no_ratings(self):
        claim = by_label(sv.collect(briefing()), "Authentication")
        view = claim.view()
        self.assertEqual(view["statement"], "No authentication on the API.")
        self.assertEqual(view["evidence"], "src/Program.cs:12")
        self.assertEqual(view["status"], "concern")
        self.assertNotIn("rating", json.dumps(view))

    def test_batches_group_by_section_and_respect_the_limit(self):
        claims = sv.collect(briefing())
        groups, left_out = sv.batches(claims, 3, 5)
        self.assertEqual(sum(len(g) for g in groups), 5)
        self.assertEqual(left_out, len(claims) - 5)
        self.assertTrue(all(len(g) <= 3 for g in groups))
        kept = {c.id for g in groups for c in g}
        self.assertTrue({c.id for c in claims[:5]} == kept)           # the most serious ones are the ones kept


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.raw = briefing()
        self.claims = sv.collect(self.raw)
        self.id = lambda label: by_label(self.claims, label).id

    def test_confirmed_changes_nothing(self):
        before = copy.deepcopy(self.raw)
        s = sv.apply_results(self.claims, [{"id": self.id("Authentication"), "verdict": "confirmed", "reason": "src/Program.cs:12 has no UseAuthentication"}])
        self.assertEqual(self.raw, before)
        self.assertEqual((s["confirmed"], s["corrected"], s["refuted"]), (1, 0, 0))
        self.assertEqual(s["changes"], [])

    def test_corrected_rewrites_text_evidence_severity_and_status(self):
        s = sv.apply_results(self.claims, [{"id": self.id("Tenant id from header"), "verdict": "corrected", "reason": "a filter checks the header against the token",
                                            "text": "The tenant is taken from a header and checked against the token claims.", "severity": "low", "evidence": "src/Tenant.cs:5; src/Filter.cs:20"},
                                           {"id": self.id("Authentication"), "verdict": "corrected", "reason": "only the admin routes lack it", "status": "partial"}])
        v = self.raw["data_isolation"]["violations"][0]
        self.assertEqual((v["severity"], v["evidence"]), ("low", "src/Tenant.cs:5; src/Filter.cs:20"))
        self.assertIn("checked against the token", v["detail"])
        self.assertEqual(self.raw["security"]["findings"][0]["status"], "partial")
        self.assertEqual(s["corrected"], 2)
        change = next(c for c in s["changes"] if c["label"] == "Tenant id from header")
        self.assertEqual(change["before"]["severity"], "high")
        self.assertEqual(change["after"]["severity"], "low")

    def test_a_correction_that_changes_nothing_counts_as_confirmed(self):
        s = sv.apply_results(self.claims, [{"id": self.id("Authentication"), "verdict": "corrected", "reason": "same", "severity": "high"}])
        self.assertEqual((s["confirmed"], s["corrected"]), (1, 0))

    def test_an_invalid_value_from_the_verifier_is_not_applied(self):
        sv.apply_results(self.claims, [{"id": self.id("Authentication"), "verdict": "corrected", "reason": "r", "status": "terrible", "text": "Changed text."}])
        f = self.raw["security"]["findings"][0]
        self.assertEqual((f["status"], f["finding"]), ("concern", "Changed text."))

    def test_refuted_finding_is_removed_and_logged(self):
        s = sv.apply_results(self.claims, [{"id": self.id("Authentication"), "verdict": "refuted", "reason": "src/Startup.cs:30 registers a global [Authorize] filter"}])
        self.assertEqual([f["aspect"] for f in self.raw["security"]["findings"]], ["Secrets"])
        self.assertEqual(s["refuted"], 1)
        self.assertEqual(s["changes"][0]["after"], {})
        self.assertIn("Startup.cs:30", s["changes"][0]["reason"])

    def test_refuted_endpoint_keeps_its_row_and_gets_the_verdict_the_code_supports(self):
        sv.apply_results(self.claims, [{"id": self.id("/a"), "verdict": "refuted", "reason": "src/A.cs:1 checks the owner", "separation_verdict": "ok"}])
        ep = self.raw["separation"]["endpoints"][0]
        self.assertEqual(ep["verdict"], "ok")
        self.assertEqual(len(self.raw["separation"]["endpoints"]), 2)

    def test_refuted_without_a_reason_is_not_trusted(self):
        s = sv.apply_results(self.claims, [{"id": self.id("Authentication"), "verdict": "refuted", "reason": "  "}])
        self.assertEqual(len(self.raw["security"]["findings"]), 2)
        self.assertEqual((s["refuted"], s["unverifiable"]), (0, 1))

    def test_refuted_overview_capability_is_removed_and_headline_can_be_rewritten(self):
        sv.apply_results(self.claims, [{"id": self.id("Refund orders"), "verdict": "refuted", "reason": "no refund handler exists"},
                                       {"id": self.id("headline"), "verdict": "corrected", "reason": "it is a quoting tool", "text": "Quotation system."}])
        self.assertEqual(self.raw["overview"]["capabilities"], ["Create orders"])
        self.assertEqual(self.raw["overview"]["headline"], "Quotation system.")

    def test_unknown_duplicate_and_missing_results(self):
        s = sv.apply_results(self.claims, [{"id": "C999", "verdict": "refuted", "reason": "x"},
                                           {"id": self.id("Authentication"), "verdict": "confirmed", "reason": "ok"},
                                           {"id": self.id("Authentication"), "verdict": "refuted", "reason": "again"},
                                           {"id": self.id("Secrets"), "verdict": "maybe", "reason": "x"}])
        self.assertEqual(len(self.raw["security"]["findings"]), 2)    # only the first result for an id counts
        self.assertEqual(s["checked"], 1)


class VerifyRunTests(unittest.TestCase):
    def fake(self, answer, failing=()):
        calls = []

        def run_claude(label, prompt, schema, allowed, repo, model, max_turns, timeout, dump_dir=None):
            calls.append({"label": label, "prompt": prompt, "schema": schema, "allowed": allowed, "model": model})
            if label in failing:
                raise RuntimeError("boom")
            ids = [c["id"] for c in json.loads(prompt.split("CLAIMS (JSON)\n", 1)[1])]
            return {"results": [answer(i) for i in ids]}, {"cost_usd": 0.5, "duration_s": 1, "turns": 3}
        return run_claude, calls

    def verify_with(self, raw, run_claude, **kw):
        return sv.verify(raw, Path("."), run_claude, ["Read"], model=kw.pop("model", None), max_turns=5, timeout=60, jobs=1, batch_size=kw.pop("batch_size", 4),
                         max_claims=kw.pop("max_claims", 100), instructions="INSTRUCTIONS", say=lambda m: None, **kw)

    def test_every_batch_is_a_new_session_with_the_claims_only(self):
        raw = briefing()
        claim_text = json.dumps(raw["security"]["findings"][0])
        run_claude, calls = self.fake(lambda i: {"id": i, "verdict": "confirmed", "reason": "ok"})
        s = self.verify_with(raw, run_claude, model="sonnet")
        self.assertGreater(len(calls), 1)
        for c in calls:
            self.assertTrue(c["prompt"].startswith("INSTRUCTIONS"))
            self.assertEqual(c["schema"], sv.RESULT_SCHEMA)
            self.assertEqual(c["model"], "sonnet")
            self.assertNotIn('"rating"', c["prompt"])                 # no ratings or scout summaries leak into the fresh context
        self.assertEqual(s["checked"], s["claims"])
        self.assertEqual(s["confirmed"], s["claims"])
        self.assertAlmostEqual(s["cost_usd"], 0.5 * len(calls))
        self.assertIs(raw["verification"], s)
        self.assertEqual(s["not_checked"], 0)
        self.assertTrue(claim_text)

    def test_a_failed_batch_leaves_its_claims_untouched_and_is_counted(self):
        raw = briefing()
        run_claude, _ = self.fake(lambda i: {"id": i, "verdict": "refuted", "reason": "no"}, failing={"verify-01"})
        total = len(sv.collect(copy.deepcopy(raw)))
        s = self.verify_with(raw, run_claude, batch_size=3)
        self.assertEqual(s["batches_failed"], 1)
        self.assertEqual(s["not_checked"], 3)
        self.assertEqual(s["checked"], total - 3)

    def test_the_claim_limit_is_reported(self):
        raw = briefing()
        run_claude, calls = self.fake(lambda i: {"id": i, "verdict": "confirmed", "reason": "ok"})
        s = self.verify_with(raw, run_claude, max_claims=4)
        self.assertEqual(s["checked"], 4)
        self.assertEqual(s["left_out"], s["claims"] - 4)
        self.assertEqual(s["not_checked"], s["claims"] - 4)

    def test_a_briefing_without_claims_is_not_sent_anywhere(self):
        raw = {"repo": {"name": "x"}}
        run_claude, calls = self.fake(lambda i: {})
        s = self.verify_with(raw, run_claude)
        self.assertEqual(calls, [])
        self.assertEqual(s["claims"], 0)


class ArtifactTests(unittest.TestCase):
    def corrected(self):
        raw = briefing()
        raw["verification"] = {"confirmed": 5, "corrected": 1, "refuted": 1, "unverifiable": 1, "claims": 9, "checked": 3, "not_checked": 6, "cost_usd": 1.5, "model": "sonnet",
                               "changes": [{"id": "C1", "where": "security > findings", "label": "Authentication", "verdict": "refuted", "reason": "global filter in src/Startup.cs:30",
                                            "before": {"statement": "No authentication on the API."}, "after": {}},
                                           {"id": "C2", "where": "data_isolation > violations", "label": "Tenant id from header", "verdict": "corrected", "reason": "token check",
                                            "before": {"statement": "The tenant is taken from a header.", "severity": "high"}, "after": {"statement": "Checked against the token.", "severity": "low"}},
                                           {"id": "C3", "where": "risks", "label": "Open API", "verdict": "unverifiable", "reason": "needs the gateway config",
                                            "before": {"statement": "Anyone can call it."}, "after": {"statement": "Anyone can call it."}}]}
        return raw

    def test_normalize_keeps_the_verification_and_is_empty_without_a_run(self):
        self.assertEqual(rs.normalize(briefing())["verification"], {})
        n = rs.normalize(self.corrected())["verification"]
        self.assertEqual((n["checked"], n["not_checked"]), (3, 6))
        self.assertEqual([c["verdict"] for c in n["changes"]], ["refuted", "corrected", "unverifiable"])

    def test_the_report_lists_what_was_corrected_and_only_has_the_section_after_a_run(self):
        plain = rs.render_html(rs.normalize(briefing()), {"generated": "now", "model": None})
        self.assertNotIn('id="verification"', plain)
        self.assertNotIn('href="#verification"', plain)
        page = rs.render_html(rs.normalize(self.corrected()), {"generated": "now", "model": None})
        self.assertIn('id="verification"', page)
        self.assertIn('href="#verification"', page)
        self.assertIn("global filter in src/Startup.cs:30", page)
        self.assertIn("severity: high → low", page)
        self.assertIn("6 claims were not checked", page)
        self.assertIn("could not be verified", page)

    def test_the_markdown_lists_the_verification(self):
        md = ex.to_markdown(rs.normalize(self.corrected()), {})
        self.assertIn("## Verification", md)
        self.assertIn("global filter in src/Startup.cs:30", md)

    def test_instructions_are_read_only_and_cover_every_verdict(self):
        text = (rs.PLUGIN_DIR / "verify.md").read_text(encoding="utf-8")
        for word in ("read-only", "NEVER reproduce secret values", "confirmed", "corrected", "refuted", "unverifiable", "Documentation is not evidence", "disprove"):
            self.assertIn(word, text)


class CommandLineTests(unittest.TestCase):
    def test_the_flag_runs_the_verification_on_a_saved_briefing_and_writes_the_corrected_json(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            repo = d / "repo"
            repo.mkdir()
            (repo / "a.txt").write_text("x", encoding="utf-8")
            saved = d / "saved.json"
            saved.write_text(json.dumps(briefing()), encoding="utf-8")

            def fake(label, prompt, schema, allowed, root, model, max_turns, timeout, dump_dir=None):
                claims = json.loads(prompt.split("CLAIMS (JSON)\n", 1)[1])
                auth = next(c for c in claims if c.get("label") == "Authentication")
                return {"results": [{"id": c["id"], "verdict": "refuted" if c["id"] == auth["id"] else "confirmed", "reason": "global filter in Startup.cs"} for c in claims]}, \
                       {"cost_usd": 0.25, "duration_s": 1, "turns": 2}

            with mock.patch.object(rs, "run_claude", fake), mock.patch.object(rs.scout_facts, "tracked_files", return_value=["a.txt"]):
                code = rs.main([str(repo), "--from-json", str(saved), "--out", str(d / "r.html"), "--json", str(d / "out.json"), "--md", str(d / "r.md"),
                                "--verification-run", "--verify-batch", "50"])
            self.assertEqual(code, 0)
            out = json.loads((d / "out.json").read_text(encoding="utf-8"))
            self.assertEqual([f["aspect"] for f in out["security"]["findings"]], ["Secrets"])
            self.assertEqual(out["verification"]["refuted"], 1)
            self.assertIn('id="verification"', (d / "r.html").read_text(encoding="utf-8"))
            self.assertIn("## Verification", (d / "r.md").read_text(encoding="utf-8"))

    def test_without_the_flag_nothing_is_verified(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "repo").mkdir()
            (d / "saved.json").write_text(json.dumps(briefing()), encoding="utf-8")
            with mock.patch.object(rs, "run_claude", side_effect=AssertionError("no model call expected")):
                code = rs.main([str(d / "repo"), "--from-json", str(d / "saved.json"), "--out", str(d / "r.html")])
            self.assertEqual(code, 0)
            self.assertNotIn('id="verification"', (d / "r.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
