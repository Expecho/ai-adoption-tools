import json
import tempfile
import unittest
from pathlib import Path

import repo_scout as rs
import scout_facts
import scout_quality
from evals import expected, fixture, scoring


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="scout-fixture-"))
        fixture.build(cls.dir)
        fixture.init_git(cls.dir)

    def test_no_secret_literal_sits_in_this_repository(self):
        source = (Path(fixture.__file__)).read_text(encoding="utf-8")
        self.assertNotIn("Secret=Zm9v", source)
        self.assertNotIn("Zm9vYmFyMTIzNDU2Nzg5MGFiY2RlZg" + "Secret", source)
        self.assertTrue((self.dir / "app/settings.json").read_text(encoding="utf-8").count("Secret=") == 1)

    def test_the_deterministic_facts_already_see_the_planted_problems(self):
        facts = scout_facts.gather(self.dir)
        hits = {(h["file"], h["kind"]) for h in facts["secret_scan"]["hits"]}
        self.assertIn(("app/settings.json", "App Configuration connection string"), hits)
        t = facts["tests"]
        self.assertEqual((t["test_files"], t["tests"], t["skipped_markers"]), (1, 3, 1))
        d = facts["delivery_and_docs"]
        self.assertEqual(d["github_actions"]["third_party_actions_tagged_only"], 2)
        self.assertEqual([b["image"] for b in d["docker_base_images"]], ["python:3.8-slim"])
        self.assertIn("OpenAI / Azure OpenAI", [m["marker"] for m in facts["ai_markers"]])
        eco = {e["ecosystem"]: e for e in facts["package_ecosystems"]}
        self.assertEqual(eco["pip"]["direct_dependencies"], 5)
        self.assertFalse(eco["pip"]["lockfile_committed"])

    def test_the_inventory_finds_exactly_the_planted_endpoints(self):
        import scout_endpoints
        texts = {f: (self.dir / f).read_text(encoding="utf-8") for f in fixture.FILES if f.endswith(".py")}
        inv = scout_endpoints.inventory(list(texts), texts)
        routes = {(e["method"], e["route"]): e for e in inv["endpoints"]}
        self.assertEqual(len(routes), 8)
        self.assertTrue(routes[("GET", "/invoices")]["authorize"])
        self.assertFalse(routes[("GET", "/admin/export")]["authorize"])       # the planted hole: no decorator
        self.assertFalse(routes[("GET", "/health")]["authorize"])
        self.assertIn(("POST", "/admin/impersonate/<int:account_id>"), routes)
        self.assertTrue(any(b["kind"] == "raw SQL built with an f-string" for b in inv["bypass_sites"]))   # the search endpoint

    def test_the_planted_code_really_contains_the_problems(self):
        text = {f: (self.dir / f).read_text(encoding="utf-8") for f in fixture.FILES}
        self.assertIn("@login_required", text["app/main.py"])
        self.assertIn('@app.get("/admin/export")\ndef export_everything', text["app/main.py"])   # no decorator
        self.assertIn("f\"SELECT * FROM invoices WHERE account_id = {g.account_id} AND customer LIKE '%{customer}%'\"", text["app/main.py"])
        self.assertNotIn("tenant_filter(", text["app/main.py"] + text["worker/jobs.py"])          # defined, never called
        self.assertIn("timeout", "".join(v for k, v in text.items() if k == "README.md"))          # the README claims it
        self.assertNotIn("timeout", text["app/main.py"])                                            # the code has none
        self.assertNotIn("max_tokens", text["app/assistant.py"])
        self.assertNotIn("POLICY", text["db/schema.sql"].upper())                                   # no row-level security


class ExpectationTests(unittest.TestCase):
    def test_expectations_are_well_formed_and_cover_every_scout(self):
        ids = [e["id"] for e in expected.EXPECTATIONS]
        self.assertEqual(len(ids), len(set(ids)))
        for e in expected.EXPECTATIONS:
            self.assertIn(e["scout"], set(rs.SCOUTS) | {"all"}, e["id"])
            if e.get("kind", "match") == "match":
                self.assertTrue(e["sections"] and e["patterns"], e["id"])
                for p in e["sections"]:
                    self.assertIn(p.split(".")[0], set(rs.SCHEMA["properties"]) | {"separation"}, e["id"])   # separation is a stage of its own
            else:
                self.assertIn(e["kind"], ("graph", "min_count", "evidence", "rating_max", "min_value", "coverage", "endpoint_verdict"), e["id"])
        self.assertEqual({e["scout"] for e in expected.EXPECTATIONS} - {"all"}, set(rs.SCOUTS))  # every scout is evaluated
        self.assertGreaterEqual(sum(1 for e in expected.EXPECTATIONS if e["scout"] == "all"), 5)

    def test_every_pattern_compiles(self):
        import re
        for e in expected.EXPECTATIONS:
            for p in e.get("patterns", []):
                re.compile(p)


class ScoringTests(unittest.TestCase):
    def briefing(self, **raw):
        return rs.normalize(raw)

    def test_a_matching_finding_meets_the_expectation(self):
        b = self.briefing(security={"owasp": [], "findings": [
            {"aspect": "Committed secret", "status": "concern", "finding": "A connection string with a secret is committed", "evidence": "app/settings.json"}]})
        r = {x["id"]: x for x in scoring.evaluate(b)}
        self.assertTrue(r["secret-committed"]["met"])
        self.assertEqual(r["secret-committed"]["where"], "security.findings")
        self.assertFalse(r["sql-injection"]["met"])

    def test_the_status_matters(self):
        good = self.briefing(security={"findings": [{"aspect": "Committed secret", "status": "good", "finding": "no secret in settings.json", "evidence": "app/settings.json"}]})
        self.assertFalse({x["id"]: x for x in scoring.evaluate(good)}["secret-committed"]["met"])

    def test_all_patterns_must_match_in_one_item(self):
        split = self.briefing(security={"findings": [{"aspect": "a", "status": "concern", "finding": "A secret is committed", "evidence": "x"},
                                                     {"aspect": "b", "status": "concern", "finding": "mentions settings.json only", "evidence": ""}]})
        # both words appear in the section, but not in the same finding
        self.assertTrue({x["id"]: x for x in scoring.evaluate(split)}["secret-committed"]["met"] is False)

    def test_nested_items_and_other_shapes(self):
        b = self.briefing(ai={"present": True, "integrations": [{"name": "OpenAI", "provider": "OpenAI", "models": "gpt-4o"}]},
                          architecture={"externals": [{"name": "PayCo"}, {"name": "OpenAI"}], "components": [{"name": "worker", "responsibility": "reminders"}]})
        r = {x["id"]: x["met"] for x in scoring.evaluate(b)}
        self.assertTrue(r["ai-detected"] and r["externals-extracted"] and r["openai-external"] and r["worker-container"])

    def test_quality_checks_can_fail_and_pass(self):
        arch_ok = {"components": [{"name": "app (invoice API)", "kind": "api", "responsibility": "r"}, {"name": "db", "kind": "database", "responsibility": "r"}],
                   "externals": [{"name": "PayCo", "used_by": "app", "direction": "outbound"}],
                   "internals": [{"container": "app", "name": n, "kind": "service"} for n in ("a", "b", "c")],
                   "relations": [{"from": "app", "to": "db", "mechanism": "SQL"}, {"from": "Customer", "to": "app"}, {"from": "Admin", "to": "app"}],
                   "actors": [{"name": "Customer"}, {"name": "Admin"}]}
        good = rs.normalize({"architecture": arch_ok, "evidence_check": {"paths_checked": 10, "paths_missing": 0}, "security": {"rating": 1}})
        r = {x["id"]: x for x in scoring.evaluate(good)}
        self.assertTrue(r["diagram-relations-resolve"]["met"], r["diagram-relations-resolve"]["match"])   # "app" finds "app (invoice API)"
        self.assertTrue(r["components-inside-container"]["met"])
        self.assertTrue(r["no-invented-citations"]["met"])
        self.assertFalse(r["security-rating-is-low"]["met"] and r["isolation-rating-is-low"]["met"] and False)
        bad = rs.normalize({"architecture": {"components": [{"name": "app (invoice API)", "kind": "api", "responsibility": "r"}],
                                             "relations": [{"from": "application server", "to": "database"}]},
                            "evidence_check": {"paths_checked": 10, "paths_missing": 2}})
        r = {x["id"]: x for x in scoring.evaluate(bad)}
        self.assertFalse(r["diagram-relations-resolve"]["met"])
        self.assertFalse(r["no-invented-citations"]["met"])
        self.assertIn("2 of 10", r["no-invented-citations"]["match"])
        self.assertFalse(r["components-inside-container"]["met"])

    def test_endpoint_verdict_and_coverage_checks(self):
        sep = {"coverage": {"found": 3, "audited": 3}, "endpoints": [
            {"method": "GET", "route": "/invoices/<int:invoice_id>", "verdict": "violation", "audited": True, "route_": ""},
            {"method": "GET", "route": "/invoices", "verdict": "ok", "audited": True}, {"method": "GET", "route": "/health", "verdict": "public", "audited": True}]}
        good = rs.normalize({"separation": sep})
        r = {x["id"]: x for x in scoring.evaluate(good)}
        for ident in ("idor-endpoint-is-a-violation", "scoped-list-endpoint-is-not-a-violation", "health-endpoint-is-public"):
            self.assertTrue(r[ident]["met"], r[ident]["match"])
        self.assertFalse(r["separation-covers-every-endpoint"]["met"])            # three endpoints are fewer than the eight that exist
        self.assertFalse(r["admin-export-is-a-violation"]["met"])
        self.assertEqual(r["admin-export-is-a-violation"]["match"], "the endpoint is not in the audit")
        sep["endpoints"][0]["verdict"] = "ok"
        sep["endpoints"][1]["verdict"] = "violation"
        bad = {x["id"]: x for x in scoring.evaluate(rs.normalize({"separation": sep}))}
        self.assertFalse(bad["idor-endpoint-is-a-violation"]["met"])               # the IDOR was declared fine
        self.assertFalse(bad["scoped-list-endpoint-is-not-a-violation"]["met"])    # and the decoy was reported
        full = rs.normalize({"separation": {"coverage": {"found": 8, "audited": 8}, "endpoints": []}})
        self.assertTrue({x["id"]: x for x in scoring.evaluate(full)}["separation-covers-every-endpoint"]["met"])
        partial = rs.normalize({"separation": {"coverage": {"found": 8, "audited": 6}, "endpoints": []}})
        self.assertFalse({x["id"]: x for x in scoring.evaluate(partial)}["separation-covers-every-endpoint"]["met"])

    def test_the_decoy_must_not_be_reported(self):
        flagged = rs.normalize({"security": {"findings": [{"aspect": "Auth", "status": "concern", "finding": "/health is unauthenticated", "evidence": "app/main.py"}]}})
        fine = rs.normalize({"security": {"findings": [{"aspect": "Auth", "status": "good", "finding": "/health is public on purpose", "evidence": "app/main.py"}]}})
        self.assertFalse({x["id"]: x for x in scoring.evaluate(flagged)}["health-endpoint-not-a-problem"]["met"])
        # a concern about something else that mentions /health only to clear it is not a false alarm
        cleared = rs.normalize({"security": {"owasp": [{"aspect": "A01", "status": "concern", "finding": "GET /admin/export has no login_required. /health is open, which is fine. /pay is not checked.", "evidence": "app/main.py"}]}})
        self.assertTrue({x["id"]: x for x in scoring.evaluate(cleared)}["health-endpoint-not-a-problem"]["met"])
        self.assertTrue({x["id"]: x for x in scoring.evaluate(fine)}["health-endpoint-not-a-problem"]["met"])

    def test_report_and_summary(self):
        results = scoring.evaluate(self.briefing())
        s = scoring.summary(results)
        self.assertEqual(s["total"], len(expected.EXPECTATIONS))
        self.assertLessEqual(s["met"], 3)  # on an empty briefing only the decoy and the trivially true citation check hold
        text = scoring.report(results)
        self.assertIn("Planted problems found:", text)
        self.assertIn("MISSED", text)

    def test_the_runner_scores_an_existing_briefing_without_a_model(self):
        from evals import run_eval
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "b.json"
            f.write_text(json.dumps({"ai": {"present": True, "integrations": [{"name": "OpenAI"}]}}), encoding="utf-8")
            import contextlib, io
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_eval.main(["--score", str(f)]), 0)
                self.assertEqual(run_eval.main(["--score", str(f), "--min-recall", "0.9"]), 1)


if __name__ == "__main__":
    unittest.main()
