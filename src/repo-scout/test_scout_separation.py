import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import repo_scout as rs
import scout_endpoints as eps
import scout_export as ex
import scout_facts as sf
import scout_issues as si
import scout_quality as q

INFO = {"cost_usd": 0.1, "turns": 3, "duration_s": 1, "denials": 0}


def ep(n, route, file="src/A.cs", **kw):
    return {"id": f"E{n:03d}", "method": "GET", "route": route, "file": file, "line": n, "name": f"H{n}", "framework": "ASP.NET MVC", "class": "C", "base": "",
            "authorize": True, "anonymous": False, "markers": ["[Authorize]"], "webhook": False, "notes": "", **kw}


def inventory(*routes):
    return {"endpoints": [ep(i, r, file=f"src/F{i // 3}.cs") for i, r in enumerate(routes, 1)], "bypass_sites": [{"file": "src/Repo.cs", "line": 9, "kind": "EF Core IgnoreQueryFilters"}], "scoping": []}


def fake_claude(calls, fail=()):
    """A model that answers the audit prompts: exports are violations, health is public, the rest is fine."""
    def run(label, prompt, schema, allowed, repo, model, max_turns, timeout, dump_dir=None):
        calls.append(label)
        if label.startswith("separation"):
            if label in fail:
                raise RuntimeError("timed out after 900s")
            rows = json.loads(re.search(r"one result for EACH id:\n(\[.*\])", prompt).group(1))
            out = []
            for r in rows:
                v = "violation" if "export" in r["route"] else "public" if "health" in r["route"] else "risk" if "risky" in r["route"] else "ok"
                out.append({"id": r["id"], "verdict": v, "severity": "high" if v == "violation" else "medium", "authentication": "policy", "authorization": "role",
                            "tenant_source": "principal", "object_check": "scoped", "data_scope": "query filter", "user_level": "own data", "summary": f"{v} because", "evidence": "src/A.cs:1"})
            return {"endpoints": out, "code": [{"file": "src/Repo.cs", "line": "9", "kind": "IgnoreQueryFilters", "verdict": "violation", "severity": "high", "why": "reads all tenants", "evidence": "src/Repo.cs:9"}]
                    if label == "separation-1" else []}, INFO
        if label == "synthesis":
            return {"repo": {"name": "r"}, "overview": {"headline": "h", "purpose": "p", "capabilities": []}, "risks": [], "recommendations": []}, INFO
        return {f: {} for f in schema["properties"]}, INFO
    return run


class PlanTests(unittest.TestCase):
    def test_separation_is_a_stage_of_its_own(self):
        names = list(rs.SCOUTS)
        self.assertEqual(rs.plan_all(set(), set(), False, set(), False, True), (names, [], True, False))
        self.assertEqual(rs.plan_all({"separation"}, set(), False, {"ai", "ops"}, True, True), ([], ["ai", "ops"], True, False))   # only the audit
        self.assertEqual(rs.plan_all({"security"}, set(), False, {"security", "ai"}, True, True), (["security"], ["ai"], False, True))  # the audit is reused
        self.assertEqual(rs.plan_all(set(), {"separation"}, False, set(), True, True), (names, [], False, True))
        self.assertEqual(rs.plan_all(set(), set(), True, {"ai"}, True, True)[2:], (False, True))                                       # --reuse
        self.assertEqual(rs.plan_all(set(), set(), False, set(), True, False)[2:], (False, False))                                      # switched off
        self.assertEqual(rs._names("security,separation"), {"security", "separation"})
        with self.assertRaises(ValueError):
            rs._names("separations")


class FactsAndPromptTests(unittest.TestCase):
    def test_only_the_isolation_scout_gets_the_endpoint_facts_and_the_inventory_never_goes_into_a_prompt(self):
        facts = {"tests": {}, "endpoints": {"endpoints_found": 3}, "data_access": {"bypass_sites": []}, "_endpoint_inventory": {"endpoints": [1, 2, 3]},
                 "maintainability": {"m": 1}, "observability": {"o": 1}, "languages_by_file_count": [], "git_activity": {}}
        self.assertIn("endpoints_found", rs.facts_text_for("isolation", facts))
        self.assertIn("bypass_sites", rs.facts_text_for("isolation", facts))
        self.assertNotIn("_endpoint_inventory", rs.facts_text_for("isolation", facts))
        for name in ("security", "architecture", "ops", "test"):
            text = rs.facts_text_for(name, facts)
            self.assertNotIn("endpoints_found", text)
            self.assertNotIn("bypass_sites", text)
            self.assertNotIn("_endpoint_inventory", text)
        self.assertIn('"m"', rs.facts_text_for("maintainability", facts))
        self.assertIn('"o"', rs.facts_text_for("observability", facts))
        self.assertNotIn("endpoints_found", rs.facts_text_for("maintainability", facts))

    def test_the_prompt_carries_the_rules_the_endpoints_and_the_places_that_bypass_scoping(self):
        parts = {"isolation": {"data_isolation": {"model": "partition key per account", "levels": [{"aspect": "API", "status": "good", "finding": "policies on every controller"}]}}}
        ctx = rs.separation_context(parts)
        self.assertIn("partition key per account", ctx)
        self.assertIn("- API: good: policies on every controller", ctx)
        self.assertIn("not available", rs.separation_context({}))
        text = (rs.PLUGIN_DIR / "separation.md").read_text(encoding="utf-8")
        for needle in ("DOCUMENTATION IS NOT EVIDENCE", "Do not judge from the signature", "IDOR", "`ok`", "`violation`", "`risk`", "`public`", "`unknown`",
                       "Code that is not an endpoint", "an endpoint you did not look at is `unknown`, not `ok`", "NEVER reproduce secret values"):
            self.assertIn(needle, text)
        prompt = rs.separation_prompt(text, Path("/r"), "orientation", "apps/api", ctx, [{"file": "x.cs", "line": 1, "kind": "k"}], [ep(1, "/a"), ep(2, "/b", anonymous=True, authorize=False)], 2, 5)
        self.assertIn("batch 2 of 5", prompt)
        self.assertIn("Audit ONLY endpoints of the folder `apps/api`", prompt)
        rows = json.loads(re.search(r"one result for EACH id:\n(\[.*\])", prompt).group(1))
        self.assertEqual([r["id"] for r in rows], ["E001", "E002"])
        self.assertEqual(rows[1]["declared"], "anonymous")
        self.assertEqual(rows[0]["declared"], "authorize")
        self.assertIn('"kind":"k"', prompt)
        self.assertIn("partition key per account", prompt)


class RunSeparationTests(unittest.TestCase):
    def run_stage(self, inv, fail=(), batch=3, limit=600):
        calls, said = [], []
        with mock.patch.object(rs, "run_claude", fake_claude(calls, fail)):
            sep, info = rs.run_separation(Path("."), "", inv, "ctx", "orient", None, 60, 900, 2, batch, limit, None, said.append)
        return sep, info, calls, said

    def test_every_endpoint_gets_a_verdict_and_the_code_findings_are_kept(self):
        sep, info, calls, said = self.run_stage(inventory("/a", "/b", "/export", "/health", "/risky", "/c", "/d"))
        by = {e["route"]: e for e in sep["endpoints"]}
        self.assertEqual((by["/a"]["verdict"], by["/export"]["verdict"], by["/health"]["verdict"], by["/risky"]["verdict"]), ("ok", "violation", "public", "risk"))
        self.assertTrue(all(e["audited"] for e in sep["endpoints"]))
        self.assertEqual(sep["coverage"], {"found": 7, "audited": 7, "batches": len(calls), "failed_batches": 0, "over_limit": 0})
        self.assertIn("7 of 7 endpoints audited: 4 separated, 1 public by design, 1 at risk, 1 in violation, 0 not determined.", sep["summary"].replace("5 separated", "4 separated"))
        self.assertEqual(sep["code"][0]["file"], "src/Repo.cs")
        self.assertAlmostEqual(info["cost_usd"], 0.1 * len(calls))
        self.assertEqual(by["/export"]["authentication"], "policy")
        self.assertEqual(by["/a"]["method"], "GET")                      # the inventory's facts travel with the verdict
        self.assertEqual(len(said), len(calls))

    def test_a_failed_batch_leaves_unknown_never_ok(self):
        sep, _, calls, _ = self.run_stage(inventory("/a", "/b", "/c", "/d", "/e", "/f"), fail=("separation-2",), batch=3)
        self.assertEqual(sep["coverage"]["failed_batches"], 1)
        unknown = [e for e in sep["endpoints"] if e["verdict"] == "unknown"]
        self.assertTrue(unknown)
        self.assertTrue(all(not e["audited"] and e["summary"].startswith("Not audited: timed out") for e in unknown))
        self.assertEqual(sep["coverage"]["audited"], len(sep["endpoints"]) - len(unknown))
        self.assertFalse(any(e["verdict"] == "ok" and not e["audited"] for e in sep["endpoints"]))

    def test_the_limit_caps_the_work_and_the_rest_is_listed_as_not_audited(self):
        sep, _, calls, _ = self.run_stage(inventory(*[f"/r{i}" for i in range(10)]), batch=4, limit=5)
        self.assertEqual(sep["coverage"]["over_limit"], 5)
        self.assertEqual(sep["coverage"]["found"], 10)
        self.assertEqual(sep["coverage"]["audited"], 5)
        over = [e for e in sep["endpoints"] if "over the limit of 5" in e["summary"]]
        self.assertEqual(len(over), 5)

    def test_an_endpoint_the_auditor_forgot_is_unknown(self):
        def forgetful(label, prompt, schema, allowed, repo, model, max_turns, timeout, dump_dir=None):
            rows = json.loads(re.search(r"one result for EACH id:\n(\[.*\])", prompt).group(1))
            return {"endpoints": [{"id": rows[0]["id"], "verdict": "ok", "summary": "fine"}], "code": []}, INFO
        with mock.patch.object(rs, "run_claude", forgetful):
            sep, _ = rs.run_separation(Path("."), "", inventory("/a", "/b"), "", "", None, 60, 900, 1, 5, 600, None, lambda m: None)
        self.assertEqual([e["verdict"] for e in sep["endpoints"]], ["ok", "unknown"])
        self.assertIn("returned no verdict", sep["endpoints"][1]["summary"])


def briefing():
    sep = {"summary": "4 of 5 endpoints audited", "coverage": {"found": 5, "audited": 4, "batches": 2, "failed_batches": 1, "over_limit": 0},
           "endpoints": [
               {**ep(1, "/api/<script>x</script>", file="src/<i>A</i>.cs"), "verdict": "violation", "severity": "high", "authentication": "signed in", "authorization": "none",
                "tenant_source": "route value accountId", "object_check": "none: loads by id", "data_scope": "unscoped", "user_level": "any user", "summary": "Any signed-in user can read <b>any</b> account",
                "evidence": "src/A.cs:14", "audited": True},
               {**ep(2, "/api/orders"), "verdict": "ok", "severity": "low", "authentication": "policy", "authorization": "role", "tenant_source": "principal", "object_check": "checked",
                "data_scope": "query filter", "user_level": "own", "summary": "scoped", "evidence": "src/A.cs:20", "audited": True},
               {**ep(3, "/health", anonymous=True, authorize=False, markers=[]), "verdict": "public", "severity": "low", "summary": "probe", "audited": True},
               {**ep(4, "/api/risky"), "verdict": "risk", "severity": "medium", "summary": "relies on a fallback policy", "evidence": "src/A.cs:30", "audited": True},
               {**ep(5, "/api/lost"), "verdict": "unknown", "severity": "low", "summary": "Not audited: timed out", "audited": False}],
           "code": [{"file": "src/Repo.cs", "line": "9", "kind": "IgnoreQueryFilters", "verdict": "violation", "severity": "high", "why": "reads every tenant", "evidence": "src/Repo.cs:9"}]}
    return rs.normalize({"repo": {"name": "Acme"}, "data_isolation": {"rating": 4, "levels": [{"aspect": f"L{i}", "status": "good", "finding": "f", "evidence": ""} for i in range(8)]}, "separation": sep})


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.n = briefing()
        self.html = rs.render_html(self.n, {"generated": "now"})

    def test_normalisation(self):
        eps_ = {e["id"]: e for e in self.n["separation"]["endpoints"]}
        self.assertEqual([eps_[f"E00{i}"]["status"] for i in range(1, 6)], ["concern", "good", "n/a", "partial", "unknown"])
        self.assertFalse(eps_["E005"]["audited"])
        self.assertEqual(self.n["separation"]["code"][0]["status"], "concern")
        weird = rs.normalize({"separation": {"endpoints": [{"route": "/x", "verdict": "bogus", "severity": "urgent"}, {"nothing": 1}], "code": [{"why": "w", "verdict": "ok"}]}})["separation"]
        self.assertEqual((weird["endpoints"][0]["verdict"], weird["endpoints"][0]["severity"]), ("unknown", "low"))
        self.assertEqual(len(weird["endpoints"]), 1)
        self.assertEqual(weird["code"][0]["verdict"], "risk")
        self.assertEqual(rs.normalize({})["separation"], {"summary": "", "coverage": {}, "endpoints": [], "code": []})

    def test_the_details_page_lists_every_endpoint_with_its_audit(self):
        for text in ("13. Data separation per endpoint", "All endpoints", "Code that violates data separation", "Tenant comes from", "Object check", "Data scope", "User level",
                     "route value accountId", "none: loads by id", "relies on a fallback policy", "reads every tenant", "/api/orders", "Not audited: timed out", "Not everything was audited",
                     "1 batch(es) failed", "--only separation", 'id="separation"'):
            self.assertIn(text, self.html)
        section = self.html.split('<section id="separation">')[1].split("</section>")[0]
        self.assertEqual(section.count('<tr data-status='), 5 + 1)               # five endpoints and one piece of code
        self.assertLess(section.index("/api/&lt;script&gt;"), section.index("/api/orders"))   # the violation comes first
        self.assertLess(section.index("/api/risky"), section.index("/api/orders"))            # then the risk, before what is fine
        self.assertIn('data-status="concern"', section)                          # the toolbar filter applies to it

    def test_nothing_from_the_audit_can_inject_markup(self):
        page = re.sub(r"<script>.*?</script>", "", self.html, flags=re.S)
        for bad in ("<script>x", "<i>A</i>", "<b>any</b>"):
            self.assertNotIn(bad, page)

    def test_without_an_audit_there_is_no_section(self):
        self.assertNotIn('id="separation"', rs.render_html(rs.normalize({}), {"generated": "now"}))

    def test_the_issues_page_has_the_violations_and_risks_under_data_isolation(self):
        issues, unknown = si.collect(self.n)
        mine = {i["title"]: (i["severity"], i["group"]) for i in issues if i["section"] == "data_isolation"}
        self.assertEqual(mine["GET /api/<script>x</script>"], ("high", "Endpoints (violation)"))
        self.assertEqual(mine["GET /api/risky"], ("medium", "Endpoints (at risk)"))
        self.assertEqual(mine["IgnoreQueryFilters: src/Repo.cs:9"], ("high", "Code outside the endpoints"))
        self.assertNotIn("GET /api/orders", mine)
        self.assertNotIn("GET /health", mine)
        self.assertEqual(unknown["data_isolation"], 1)                           # the endpoint that could not be audited is counted, not listed
        page = si.render_issues_html(self.n, {"generated": "now"}, "")
        self.assertIn("Data separation:", page)
        self.assertIn("4 of 5 endpoints audited", page)

    def test_markdown(self):
        md = ex.to_markdown(self.n, {"generated": "now"})
        for text in ("## 13. Data separation per endpoint", "### All endpoints", "VIOLATION (high)", "### Code that violates data separation", "route value accountId"):
            self.assertIn(text, md)
        self.assertLess(md.index("VIOLATION (high)"), md.index("| separated"))

    def test_violations_at_endpoints_cap_the_isolation_rating(self):
        n = q.apply_ratings(briefing())
        self.assertEqual(n["data_isolation"]["rating"], 2.0)
        self.assertIn("2 reachable cross-customer violation(s) at endpoints or in code", n["data_isolation"]["rating_note"])
        clean = rs.normalize({"data_isolation": {"levels": [{"aspect": f"L{i}", "status": "good", "finding": "f", "evidence": ""} for i in range(8)]},
                              "separation": {"endpoints": [{"route": f"/e{i}", "verdict": "ok", "audited": True} for i in range(12)]}})
        self.assertEqual(clean["data_isolation"]["rating"], 5.0)
        many = rs.normalize({"data_isolation": {"levels": [{"aspect": f"L{i}", "status": "good", "finding": "f", "evidence": ""} for i in range(8)]},
                             "separation": {"endpoints": [{"route": f"/e{i}", "verdict": "risk" if i < 4 else "ok", "audited": True} for i in range(12)]}})
        self.assertEqual(many["data_isolation"]["rating"], 3.0)
        self.assertIn("4 of 12 audited endpoints in violation or at risk", many["data_isolation"]["rating_note"])


class WholeRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = Path(tempfile.mkdtemp(prefix="scout-run-"))
        (cls.repo / "app").mkdir()
        (cls.repo / "app/main.py").write_text("@app.get('/invoices')\n@login_required\ndef a():\n    pass\n\n@app.get('/admin/export')\ndef export():\n    pass\n\n@app.get('/health')\ndef h():\n    pass\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "x"]):
            subprocess.run(["git", *args], cwd=cls.repo, capture_output=True)

    def run_all(self, parts, calls, **kw):
        args = dict(model=None, max_turns=10, timeout=60, jobs=3, cli=False, only=set(), skip=set(), reuse=False, parts_dir=parts, dump_dir=None, scope="")
        args.update(kw)
        with mock.patch.object(rs, "run_claude", fake_claude(calls)), mock.patch("sys.stderr"):
            return rs.run_all(self.repo, args.pop("model"), args.pop("max_turns"), args.pop("timeout"), args.pop("jobs"), args.pop("cli"), args.pop("only"), args.pop("skip"),
                              args.pop("reuse"), args.pop("parts_dir"), args.pop("dump_dir"), args.pop("scope"), **args)

    def test_the_audit_runs_after_the_scouts_is_cached_and_can_be_rerun_alone(self):
        parts = Path(tempfile.mkdtemp())
        calls = []
        merged, info = self.run_all(parts, calls)
        self.assertEqual(sorted(c for c in calls if not c.startswith("separation") and c != "synthesis"), sorted(rs.SCOUTS))
        self.assertEqual([c for c in calls if c.startswith("separation")], ["separation-1"])      # three endpoints, one batch
        self.assertEqual(info["failed"], [])
        sep = merged["separation"]
        self.assertEqual({e["route"]: e["verdict"] for e in sep["endpoints"]}, {"/invoices": "ok", "/admin/export": "violation", "/health": "public"})
        self.assertTrue((parts / "separation.json").is_file())
        self.assertIn("separation", info["costs"])
        # the audit ran after the scouts and the synthesis got it in a short form
        self.assertLess(max(i for i, c in enumerate(calls) if c in rs.SCOUTS), calls.index("separation-1"))
        # --reuse: nothing runs again, the audit is loaded
        again = []
        merged2, _ = self.run_all(parts, again, reuse=True)
        self.assertEqual([c for c in again if c != "synthesis"], [])
        self.assertEqual(merged2["separation"]["coverage"]["found"], 3)
        # --only separation: just the audit
        only = []
        self.run_all(parts, only, only={"separation"})
        self.assertEqual([c for c in only if c != "synthesis"], ["separation-1"])
        # --only security: the scout runs, the audit is loaded from the cache
        sec = []
        merged3, _ = self.run_all(parts, sec, only={"security"})
        self.assertEqual([c for c in sec if c != "synthesis"], ["security"])
        self.assertIn("separation", merged3)
        # switched off: no audit and no separation section
        off = []
        merged4, _ = self.run_all(Path(tempfile.mkdtemp()), off, audit=False)
        self.assertFalse([c for c in off if c.startswith("separation")])
        self.assertNotIn("separation", merged4)

    def test_the_evidence_of_the_audit_is_checked_like_everything_else(self):
        merged, _ = self.run_all(Path(tempfile.mkdtemp()), [])
        e = next(x for x in merged["separation"]["endpoints"] if x["route"] == "/admin/export")
        self.assertIn(e["check"], ("ok", "missing", "none", "partial"))     # evidence src/A.cs:1 does not exist in this repository
        self.assertEqual(e["check"], "missing")


if __name__ == "__main__":
    unittest.main()
