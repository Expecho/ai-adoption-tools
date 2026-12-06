import re
import unittest

import repo_scout as rs
import scout_issues as si


def f(aspect, status, finding="f", evidence="", **kw):
    return {"aspect": aspect, "status": status, "finding": finding, "evidence": evidence, **kw}


def briefing():
    return rs.normalize({
        "repo": {"name": "Acme"},
        "security": {"rating": 2, "owasp": [f("A01 Access", "concern", "no check", "app/main.py:46"), f("A02 Crypto", "partial"), f("A03 Injection", "good"),
                                            f("A09 Logging", "unknown")],
                     "data_protection": [f("Encryption at rest", "concern", "off", "infra/main.bicep")], "findings": [f("Committed secret", "concern", "a secret is committed", "app/settings.json")]},
        "data_isolation": {"rating": 2, "violations": [{"title": "IDOR on invoices", "detail": "by id only", "severity": "high", "evidence": "app/main.py:30"},
                                                     {"title": "Low one", "detail": "d", "severity": "low"}],
                           "levels": [f("API", "concern"), f("Cache", "partial"), f("Jobs", "unknown")]},
        "dependencies": {"findings": [f("Pinning", "concern"), f("Actions", "partial")],
                         "lifecycle": [{"component": "Python", "version": "3.8", "eol": "2024-10", "status": "eol", "evidence": "Dockerfile"},
                                       {"component": "Node", "version": "18", "status": "ending"}, {"component": "Go", "version": "1.22", "status": "supported"}],
                         "licences": [{"licence": "AGPL-3.0", "risk": "high", "notes": "pymupdf"}, {"licence": "MIT", "risk": "ok"}, {"licence": "LGPL", "risk": "medium"}]},
        "resilience": {"findings": [f("Retry", "concern")], "dependencies": [{"dependency": "PayCo", "on_failure": "errors", "handled": "unhandled"},
                                                                             {"dependency": "Cache", "on_failure": "slow", "handled": "partial"}, {"dependency": "DB", "on_failure": "x", "handled": "handled"}]},
        "scalability": {"findings": [f("Pagination", "concern")]},
        "tests": {"gaps": [{"area": "Tenant isolation", "severity": "high", "detail": "no test", "evidence": "tests/"}], "findings": [f("Assertions", "partial")]},
        "maintainability": {"hotspots": [{"file": "app/legacy.py", "reason": "190 lines", "advice": "split it"}], "findings": [f("Duplication", "concern")]},
        "architecture": {"findings": [f("Layering", "concern")]}, "deployment": {"findings": [f("Rollback", "partial")]}, "database": {"findings": []},
        "ai": {"present": True, "findings": [f("Prompt handling", "concern")]}, "stack_findings": [f("Versions", "partial")],
        "risks": [{"title": "Export is public", "detail": "d", "severity": "high"}],
    })


class CollectTests(unittest.TestCase):
    def setUp(self):
        self.issues, self.unknown = si.collect(briefing())

    def sections(self):
        seen = []
        for i in self.issues:
            if not seen or seen[-1] != i["section"]:
                seen.append(i["section"])
        return seen

    def test_security_comes_first_then_isolation_then_the_rest_in_a_fixed_order(self):
        self.assertEqual(self.sections()[:2], ["security", "data_isolation"])
        order = [k for k, _ in si.SECTIONS]
        self.assertEqual(self.sections(), sorted(self.sections(), key=order.index))
        self.assertEqual(self.sections()[-1], "risks")

    def test_severity_comes_from_the_status_and_the_section(self):
        by = {(i["section"], i["title"]): i["severity"] for i in self.issues}
        self.assertEqual(by[("security", "A01 Access")], "high")        # a concern in security
        self.assertEqual(by[("security", "A02 Crypto")], "medium")      # partial in security
        self.assertEqual(by[("dependencies", "Pinning")], "medium")     # a concern elsewhere
        self.assertEqual(by[("dependencies", "Actions")], "low")        # partial elsewhere
        self.assertEqual(by[("data_isolation", "IDOR on invoices")], "high")   # keeps the scout's own severity
        self.assertEqual(by[("data_isolation", "Low one")], "low")
        self.assertEqual(by[("tests", "Tenant isolation")], "high")
        self.assertEqual(by[("maintainability", "app/legacy.py")], "medium")
        self.assertEqual(by[("resilience", "When PayCo fails")], "high")
        self.assertEqual(by[("resilience", "When Cache fails")], "medium")
        self.assertEqual(by[("dependencies", "Python 3.8")], "high")    # end of life
        self.assertEqual(by[("dependencies", "Node 18")], "medium")     # support ends
        self.assertEqual(by[("dependencies", "AGPL-3.0")], "high")
        self.assertEqual(by[("dependencies", "LGPL")], "medium")

    def test_what_is_met_or_unknown_is_not_an_issue(self):
        titles = {i["title"] for i in self.issues}
        for not_an_issue in ("A03 Injection", "A09 Logging", "Jobs", "Go 1.22", "MIT", "When DB fails"):
            self.assertNotIn(not_an_issue, titles)
        self.assertEqual(self.unknown["security"], 1)
        self.assertEqual(self.unknown["data_isolation"], 1)

    def test_within_a_section_the_worst_come_first_and_ids_are_unique(self):
        sec = [i for i in self.issues if i["section"] == "security"]
        self.assertEqual([i["severity"] for i in sec], sorted((i["severity"] for i in sec), key=si.RANK.get))
        ids = [i["id"] for i in self.issues]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sec[0]["id"], "SEC-01")
        self.assertTrue(all(re.fullmatch(r"[A-Z]+-\d\d", i) for i in ids))

    def test_the_cited_evidence_and_its_check_travel_with_the_issue(self):
        a = rs.normalize({"security": {"findings": [f("Committed secret", "concern", "x", "app/settings.json", check="missing", missing="app/settings.json")]}})
        i = si.collect(a)[0][0]
        self.assertEqual((i["evidence"], i["check"], i["missing"]), ("app/settings.json", "missing", "app/settings.json"))


class RenderTests(unittest.TestCase):
    def test_page_structure_summary_and_filters(self):
        out = si.render_issues_html(briefing(), {"generated": "now", "report_file": "report.html", "scope": "apps/api"}, rs.CSS)
        for text in ("<title>Issues: Acme</title>", "How the severity is set", 'id="s-security"', 'id="s-data_isolation"', 'data-sev="high"', 'class="issue high"',
                     'href="report.html"', "Scope: apps/api", "SEC-01", "Could not be determined", "Overall risks", "Total"):
            self.assertIn(text, out)
        self.assertLess(out.index('id="s-security"'), out.index('id="s-data_isolation"'))
        self.assertLess(out.index('id="s-data_isolation"'), out.index('id="s-dependencies"'))
        self.assertEqual(out.count("<script>"), 1)
        self.assertRegex(out, r'id="tools"[^>]* hidden>')
        issues, _ = si.collect(briefing())
        self.assertEqual(out.count('<article class="issue '), len(issues))

    def test_hostile_text_is_escaped(self):
        a = rs.normalize({"security": {"findings": [f("<img src=x>", "concern", "<script>alert(1)</script>", "<i>x</i>")]},
                          "data_isolation": {"violations": [{"title": "<b>t</b>", "detail": "<u>d</u>", "severity": "high"}]},
                          "repo": {"name": "<svg onload=1>"}})
        out = si.render_issues_html(a, {"generated": "<x>", "report_file": '"><script>'}, "")
        page = re.sub(r"<script>.*?</script>", "", out, flags=re.S)
        for bad in ("<img", "<script", "<i>x</i>", "<b>t</b>", "<u>d</u>", "<svg onload", "<x>", 'href=""><'):
            self.assertNotIn(bad, page)
        self.assertIn('href="&quot;&gt;&lt;script&gt;"', out)   # the link target is escaped, it cannot break out of the attribute

    def test_no_issues_and_not_assessed(self):
        out = si.render_issues_html(rs.normalize({}), {"generated": "now", "failed": ["security", "test"]}, "")
        self.assertIn("No issues were found", out)
        self.assertIn("Not assessed:</b> security, test", out)
        self.assertIn("0 issues", out)

    def test_page_shows_the_evidence_badges(self):
        a = rs.normalize({"security": {"findings": [f("Secret", "concern", "x", "nowhere/Gone.cs", check="missing", missing="nowhere/Gone.cs"),
                                                      f("Auth", "concern", "y", "app/main.py", check="ok"), f("Doc", "concern", "z", "doc only: README", check="doc")]}})
        out = si.render_issues_html(a, {"generated": "now"}, "")
        for text in ("not found in the repository: nowhere/Gone.cs", "✓", "unverified (doc only)"):
            self.assertIn(text, out)


class LinkTests(unittest.TestCase):
    def test_the_main_report_links_to_the_issues_page(self):
        n = briefing()
        out = rs.render_html(n, {"generated": "now", "issues_file": "out/report-issues.html"})
        self.assertIn('<a href="out/report-issues.html" class="issues-link">All issues ›</a>', out)
        self.assertIn('<a href="out/report-issues.html">all issues</a> (a separate page)', out)
        self.assertLess(out.index("issues-link"), out.index('href="#overview"'))   # first in the contents bar
        plain = rs.render_html(n, {"generated": "now"})
        self.assertNotIn("All issues", plain)
        hostile = rs.render_html(n, {"generated": "now", "issues_file": '"><script>x</script>'})
        self.assertNotIn('"><script>x', re.sub(r"<script>.*?</script>", "", hostile, flags=re.S).replace(rs.SCRIPT, ""))

    def test_the_tool_writes_both_pages_and_links_them_to_each_other(self):
        import contextlib
        import io
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            d = Path(d)
            (d / "repo").mkdir()
            src = d / "b.json"
            src.write_text(json.dumps({"repo": {"name": "Acme"}, "security": {"findings": [f("Committed secret", "concern", "x", "app/settings.json")]}}), encoding="utf-8")
            (d / "reports").mkdir()
            self.assertEqual(rs.main([str(d / "repo"), "--from-json", str(src), "--out", str(d / "reports" / "r.html")]), 0)
            main_page = (d / "reports" / "r.html").read_text(encoding="utf-8")
            issues_page = (d / "reports" / "r-issues.html").read_text(encoding="utf-8")
            self.assertIn('href="r-issues.html"', main_page)
            self.assertIn('href="r.html"', issues_page)
            self.assertIn("Committed secret", issues_page)
            # a chosen location in another folder gets a relative link, in both directions
            (d / "x").mkdir()
            self.assertEqual(rs.main([str(d / "repo"), "--from-json", str(src), "--out", str(d / "reports" / "r.html"), "--issues", str(d / "x" / "i.html")]), 0)
            self.assertIn('href="../x/i.html"', (d / "reports" / "r.html").read_text(encoding="utf-8"))
            self.assertIn('href="../reports/r.html"', (d / "x" / "i.html").read_text(encoding="utf-8"))
            # and it can be switched off
            (d / "reports" / "r-issues.html").unlink()
            self.assertEqual(rs.main([str(d / "repo"), "--from-json", str(src), "--out", str(d / "reports" / "off.html"), "--no-issues"]), 0)
            self.assertFalse((d / "reports" / "off-issues.html").exists())
            self.assertNotIn("All issues", (d / "reports" / "off.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
