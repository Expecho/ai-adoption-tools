import os
import re
import tempfile
import unittest
from pathlib import Path

import repo_scout as rs


def without_our_script(page: str) -> str:
    """The page minus its own single script (which holds no data from the briefing); asserts that it is the only one."""
    scripts = re.findall(r"<script>.*?</script>", page, re.S)
    assert len(scripts) == 1 and scripts[0].startswith("<script>(function(){"), scripts
    return page.replace(scripts[0], "")


class PathTests(unittest.TestCase):
    def test_existing_dir_resolves(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(rs.normalize_repo_path(f'"{d}"'), Path(d).resolve())

    def test_missing_or_empty_rejected(self):
        with self.assertRaises(ValueError):
            rs.normalize_repo_path("  ")
        with self.assertRaises(ValueError):
            rs.normalize_repo_path(os.path.join(tempfile.gettempdir(), "does-not-exist-xyz"))


class NormalizeTests(unittest.TestCase):
    def test_empty_input_gives_complete_shape(self):
        a = rs.normalize({})
        for key in ("repo", "overview", "tech_stack", "architecture", "deployment", "security", "database",
                    "scalability", "resilience", "risks", "recommendations"):
            self.assertIn(key, a)
        self.assertIsNone(a["security"]["rating"])
        self.assertEqual(a["security"]["owasp"], [])
        self.assertEqual(a["data_isolation"]["violations"], [])
        self.assertEqual(a["database"]["summary"], "Not assessed.")

    def test_garbage_is_coerced(self):
        a = rs.normalize({
            "security": {"rating": "99", "findings": [{"aspect": "auth", "status": "weird"}, "junk"]},
            "scalability": {"rating": "x"},
            "tech_stack": [{"name": "Postgres", "category": "nonsense"}, {"category": "language"}],
            "risks": [{"title": "t", "severity": "urgent"}],
            "architecture": {"components": "nope", "relations": [{"from": "a"}]},
            "database": {"stores": [{"name": "pg", "kind": "relational"}, {"kind": "no name"}]},
        })
        self.assertEqual(a["security"]["rating"], 5.0)
        self.assertEqual(a["security"]["findings"][0]["status"], "unknown")
        self.assertEqual(len(a["security"]["findings"]), 1)
        self.assertIsNone(a["scalability"]["rating"])
        self.assertEqual([t["category"] for t in a["tech_stack"]], ["other"])
        self.assertEqual(a["risks"][0]["severity"], "medium")
        self.assertEqual(a["architecture"]["components"], [])
        self.assertEqual(a["architecture"]["relations"], [])
        self.assertEqual(len(a["database"]["stores"]), 1)


class RenderTests(unittest.TestCase):
    def test_output_is_escaped_and_self_contained(self):
        a = rs.normalize({
            "repo": {"name": "<script>x</script>"},
            "overview": {"headline": "uses `AGENTS.md` & <b>more</b>", "capabilities": ["<img src=x>"]},
            "security": {"rating": 3, "findings": [{"aspect": "a", "status": "concern", "finding": "<i>bad</i>", "evidence": "f.py"}]},
        })
        out = rs.render_html(a, {"generated": "now"})
        self.assertNotIn("<script", without_our_script(out))
        self.assertNotIn("<img", out)
        self.assertNotIn("<i>bad", out)
        self.assertIn("<code>AGENTS.md</code>", out)
        self.assertIn("&lt;b&gt;more&lt;/b&gt;", out)
        self.assertNotIn("http://", out.replace("http://www.w3.org", ""))
        for section in ("overview", "stack", "architecture", "deployment", "security", "database", "quality", "risks"):
            self.assertIn(f'id="{section}"', out)

    def test_status_cell_is_centered_and_rating_shown(self):
        a = rs.normalize({"resilience": {"rating": 4, "summary": "ok",
                                         "findings": [{"aspect": "probes", "status": "good", "finding": "f", "evidence": "e"}]}})
        out = rs.render_html(a, {"generated": "now"})
        self.assertIn('<td class="c"><span class="f"', out)
        self.assertIn("4/5", out)
        self.assertIn("not rated", out)  # security was not rated

    def test_security_and_isolation_sections_rendered_and_escaped(self):
        a = rs.normalize({
            "security": {"rating": 3, "summary": "s",
                         "owasp": [{"aspect": "A01 Broken Access Control", "status": "concern", "finding": "<b>x</b>", "evidence": "a.cs"}],
                         "data_protection": [{"aspect": "Encryption at rest", "status": "good", "finding": "TDE", "evidence": "main.bicep"}]},
            "data_isolation": {"model": "tenant column <i>", "rating": 2, "summary": "s",
                               "levels": [{"aspect": "API", "status": "concern", "finding": "f", "evidence": "e"}],
                               "violations": [{"title": "IDOR in <script>", "detail": "d", "severity": "high", "evidence": "x.cs:10"},
                                              {"title": "low one", "severity": "weird"}]},
        })
        self.assertEqual([v["severity"] for v in a["data_isolation"]["violations"]], ["high", "medium"])
        out = rs.render_html(a, {"generated": "now"})
        for text in ("OWASP Top 10 (2021)", "Encryption, key management and data masking", "<th>Layer</th>",
                     "Risks and violations", "A01 Broken Access Control"):
            self.assertIn(text, out)
        self.assertNotIn("<script", without_our_script(out))
        self.assertNotIn("<b>x</b>", out)
        self.assertIn('callout bad', out)  # a high-severity violation

    def test_scalability_dimensions_and_verdict(self):
        a = rs.normalize({"scalability": {
            "rating": 3, "summary": "s", "verdict": "scales to <b>2</b> replicas",
            "dimensions": [{"dimension": "Concurrency", "rating": 2, "summary": "static cache"}, {"rating": 3}, "junk"]}})
        self.assertEqual([d["dimension"] for d in a["scalability"]["dimensions"]], ["Concurrency"])
        out = rs.render_html(a, {"generated": "now"})
        self.assertIn("Scaling verdict:", out)
        self.assertNotIn("<b>2</b>", out)
        self.assertIn("<th>Dimension</th>", out)
        self.assertEqual(rs.normalize({})["scalability"]["dimensions"], [])

    def test_resilience_dimensions_and_verdict(self):
        a = rs.normalize({"resilience": {
            "rating": 2, "summary": "s", "verdict": "when <i>db</i> fails",
            "dimensions": [{"dimension": "Retry mechanisms", "rating": 4, "summary": "Polly"}, {"rating": 1}]}})
        self.assertEqual([d["dimension"] for d in a["resilience"]["dimensions"]], ["Retry mechanisms"])
        out = rs.render_html(a, {"generated": "now"})
        self.assertIn("Failure verdict:", out)
        self.assertNotIn("<i>db</i>", out)
        self.assertIn("Retry mechanisms", out)

    def test_resilience_dependency_table(self):
        a = rs.normalize({"resilience": {"dependencies": [
            {"dependency": "DocStore", "on_failure": "requests fail with <b>500</b>", "handled": "unhandled", "evidence": "Db.cs:1"},
            {"dependency": "PayCo", "on_failure": "x", "handled": "bogus"}, {"on_failure": "no name"}]}})
        self.assertEqual([d["handled"] for d in a["resilience"]["dependencies"]], ["unhandled", "unknown"])
        out = rs.render_html(a, {"generated": "now"})
        self.assertIn("What happens when a dependency fails", out)
        self.assertIn("unhandled", out)
        self.assertNotIn("<b>500</b>", out)
        self.assertEqual(rs.normalize({})["resilience"]["dependencies"], [])

    def test_architecture_stack_dependencies_and_ai_sections(self):
        a = rs.normalize({
            "architecture": {"style": "monolith", "findings": [{"aspect": "Layering", "status": "concern", "finding": "<u>x</u>", "evidence": "a.cs"}]},
            "stack_findings": [{"aspect": "Versions", "status": "partial", "finding": "mismatch", "evidence": "global.json"}],
            "dependencies": {"rating": 3, "summary": "s",
                             "ecosystems": [{"ecosystem": "npm", "manifests": "package.json", "direct": 120, "lockfile": "yes"}, {"manifests": "x"}],
                             "licences": [{"licence": "AGPL-3.0", "packages": "1", "risk": "high", "notes": "<b>n</b>"}, {"licence": "MIT", "risk": "bogus"}],
                             "lifecycle": [{"component": ".NET 6", "version": "6.0", "eol": "2024-11-12", "status": "eol", "evidence": "global.json"},
                                           {"component": "x", "status": "weird"}]},
            "ai": {"present": False, "summary": "s",
                   "integrations": [{"name": "Azure OpenAI", "provider": "Microsoft", "models": "gpt-4o 2024-08-06"}],
                   "mcp": [{"name": "acme-mcp", "role": "server", "scope": "runtime", "transport": "http", "tools": "<i>search</i>"}, {"name": "x", "role": "?"}],
                   "capabilities": [{"name": "assess", "kind": "skill", "scope": "dev-time"}, {"name": "y", "kind": "weird"}],
                   "findings": [{"aspect": "Data residency", "status": "unknown", "finding": "f", "evidence": "e"}]},
        })
        self.assertEqual([e["direct"] for e in a["dependencies"]["ecosystems"]], ["120"])
        self.assertEqual([x["risk"] for x in a["dependencies"]["licences"]], ["high", "unknown"])
        self.assertEqual([x["status"] for x in a["dependencies"]["lifecycle"]], ["eol", "unknown"])
        self.assertFalse(a["ai"]["present"])  # present means runtime AI in the product, not dev-time tooling
        self.assertEqual([m["role"] for m in a["ai"]["mcp"]], ["server", "unknown"])
        self.assertEqual([c["kind"] for c in a["ai"]["capabilities"]], ["skill", "other"])
        out = rs.render_html(a, {"generated": "now"})
        for text in ("Architecture findings", "Stack findings", "8. Dependencies", "9. AI integrations", "MCP servers and clients",
                     "Lifecycle of runtimes", "verify them before acting", "Models and AI services", "dev-time"):
            self.assertIn(text, out)
        for bad in ("<u>x</u>", "<b>n</b>", "<i>search</i>"):
            self.assertNotIn(bad, out)
        for section in ("dependencies", "ai"):
            self.assertIn(f'id="{section}"', out)

    def test_tests_section(self):
        a = rs.normalize({"tests": {
            "rating": 3, "summary": "s", "verdict": "mostly <b>smoke</b> tests",
            "suites": [{"layer": "unit", "count": 412, "framework": "xUnit"}, {"layer": "weird"}, {"count": "3"}],
            "tooling": [{"name": "Playwright", "kind": "e2e", "usage": "ui flows"}, {"name": "x", "kind": "bogus"}, {"kind": "e2e"}],
            "gaps": [{"area": "Tenant isolation <i>", "severity": "high", "detail": "no cross-tenant tests", "evidence": "tests/"},
                     {"area": "x", "severity": "urgent"}],
            "findings": [{"aspect": "Assertion quality", "status": "concern", "finding": "f", "evidence": "e"}]}})
        self.assertEqual([s["layer"] for s in a["tests"]["suites"]], ["unit", "other"])
        self.assertEqual(a["tests"]["suites"][0]["count"], "412")
        self.assertEqual([t["kind"] for t in a["tests"]["tooling"]], ["e2e", "other"])
        self.assertEqual([g["severity"] for g in a["tests"]["gaps"]], ["high", "medium"])
        out = rs.render_html(a, {"generated": "now"})
        for text in ("10. Tests", "What tests exist", "What is used for testing", "Biggest gaps", "Do the tests deliver value?"):
            self.assertIn(text, out)
        self.assertNotIn("<b>smoke</b>", out)
        self.assertNotIn("<i>", out.split('id="tests"')[1].split('id="risks"')[0])
        self.assertIn('id="tests"', out)
        self.assertEqual(rs.normalize({})["tests"]["gaps"], [])

    def test_ai_governance_card_only_for_runtime_ai(self):
        dev = rs.normalize({"ai": {"present": False, "summary": "s", "capabilities": [{"name": "assess", "kind": "skill", "scope": "dev-time"}]}})
        out = rs.render_html(dev, {"generated": "now"})
        self.assertIn("No AI runs in the product itself", out)
        self.assertNotIn("AI governance", out)
        self.assertNotIn("Models, data residency", out)  # no governance findings for dev tooling only
        runtime = rs.normalize({"ai": {"present": True, "rating": 3, "summary": "s",
                                       "integrations": [{"name": "Azure OpenAI"}], "findings": []}})
        out = rs.render_html(runtime, {"generated": "now"})
        self.assertIn("AI governance", out)
        self.assertNotIn("No AI runs in the product itself", out)



    def test_maintainability_section_normalised_rated_and_rendered(self):
        measured = {"size_and_complexity": {"code_files": 40, "code_lines": 9000, "files_over_2000_lines": 12, "functions_with_complexity_over_30": 3,
                                            "largest_files": [{"file": "src/Big.vb", "lines": 5000}],
                                            "most_complex_functions": [{"file": "src/Big.vb", "name": "Convert<script>", "line": 10, "lines": 300, "complexity": 99, "nesting": None}]},
                    "duplication": {"production_code": {"duplicated_share": 0.3, "duplicated_lines": 900, "top_pairs": [{"files": ["a.vb", "b.vb"], "duplicated_lines_about": 400}]},
                                    "test_code": {"duplicated_share": 0.1}},
                    "hygiene": {"debt_markers": {"total": 7}, "suppressed_warnings": {"total": 3}, "commented_out_code_lines": {"total": 2}},
                    "change_hotspots": {"hotspots": [{"file": "src/Big.vb", "commits_last_12_months": 50, "lines": 5000, "distinct_authors": 2, "top_author_share": 0.9}]},
                    "tooling": {"editorconfig": True, "eslint": False, "prettier": False, "python_linters": [], "typescript_strict": None, "sonar_config": False,
                                "pre_commit": False, "lint_or_format_step_in_ci": False, "dotnet_analyzers": None}}
        raw = {"maintainability": {"rating": 5, "summary": "s", "verdict": "A newcomer will trip over <b>Big.vb</b> first",
                                   "hotspots": [{"file": "src/Big.vb", "reason": "5000 lines", "advice": "split"}, {"reason": "no file"}],
                                   "findings": [{"aspect": f"a{i}", "status": "good", "finding": "f", "evidence": ""} for i in range(8)], "measured": measured}}
        n = rs.normalize(raw)
        mt = n["maintainability"]
        self.assertEqual(len(mt["hotspots"]), 1)
        self.assertEqual(mt["rating"], 2.5)   # eight good findings would be 5, but 12 files over 2000 lines and 30% duplication cap it
        self.assertIn("capped at 2.5", mt["rating_note"])
        out = rs.render_html(n, {"generated": "now"})
        for text in ("11. Maintainability", "Measured by the harness", "Hardest to change", "Most complex functions", "Files that change most", "Could a newcomer change it safely?",
                     "30% / 10%"):
            self.assertIn(text, out)
        self.assertNotIn("<script>alert", out)
        self.assertNotIn("Convert<script>", out)
        self.assertNotIn("<b>Big.vb</b>", out)
        self.assertIn('id="maintainability"', out)
        empty = rs.normalize({})
        self.assertEqual(empty["maintainability"]["measured"], {})
        self.assertNotIn("Measured by the harness", rs.render_html(empty, {"generated": "now"}))

    def test_no_ai_found(self):
        a = rs.normalize({"ai": {"present": False, "summary": "Plain CRUD app."}})
        self.assertFalse(a["ai"]["present"])
        out = rs.render_html(a, {"generated": "now"})
        self.assertIn("No AI integrations, MCP servers or agent tooling", out)
        self.assertNotIn("AI governance", out)
        self.assertEqual(rs.normalize({})["dependencies"]["lifecycle"], [])

    def test_extract_json_from_text(self):
        self.assertEqual(rs._extract_json('here: {"a": 1} done'), {"a": 1})
        self.assertIsNone(rs._extract_json("no json"))


class CommandTests(unittest.TestCase):
    ALLOWED_BASH = r"Bash\((?!(git (log|ls-files|show|rev-parse|remote|config --get):|(gh|glab|az|helm) ))"

    def agents(self):
        return sorted((rs.PLUGIN_DIR / "agents").glob("*.md"))

    def test_command_is_read_only_isolated_and_minimal(self):
        cmd = rs.claude_command("claude", {"type": "object"}, ["Read"], None, 10)
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "user")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(cmd[cmd.index("--tools") + 1], "Read,Glob,Grep,Bash")  # no Agent, no scheduling, no editing
        self.assertIn("Write", cmd[cmd.index("--disallowedTools"):])
        self.assertNotIn("--no-session-persistence", cmd)  # needed to resume a session
        self.assertEqual(cmd[cmd.index("--max-turns") + 1], "10")

    def test_every_scout_has_an_agent_file_and_the_sections_cover_the_schema(self):
        self.assertEqual(sorted(a for a, _ in rs.SCOUTS.values()), [a.stem for a in self.agents()])
        self.assertEqual(len(rs.SCOUTS), 13)
        covered = {f for _, fields in rs.SCOUTS.values() for f in fields} | set(rs.SYNTH_FIELDS)
        self.assertEqual(set(rs.SCHEMA["required"]) - covered, set())
        self.assertEqual(covered - set(rs.SCHEMA["properties"]), set())
        for name, (_, fields) in rs.SCOUTS.items():
            sch = rs.section_schema(fields)
            self.assertEqual(set(sch["properties"]), set(fields))
            self.assertTrue(set(sch["required"]) <= set(rs.SCHEMA["required"]))

    def test_agents_are_read_only_and_loadable(self):
        for a in self.agents():
            tools, body = rs.load_agent(a.stem)
            line = next(l for l in a.read_text(encoding="utf-8").splitlines() if l.startswith("tools:"))
            self.assertNotRegex(line, r"Edit|Write|WebFetch|WebSearch|Agent|Skill|Schedule|" + self.ALLOWED_BASH)
            self.assertTrue(set(rs.CLI_READ_TOOLS) <= set(tools), a.name)
            self.assertIn("read-only", body)
            self.assertTrue(body.startswith("You are a read-only specialist"), a.name)
        filtered = rs.allowed_tools(rs.load_agent("ops-scout")[0], cli=False)
        self.assertFalse(set(filtered) & set(rs.CLI_READ_TOOLS))
        self.assertIn("Bash(git log:*)", filtered)

    def test_cli_deep_dives_are_read_only_and_consistent(self):
        write_verbs = re.compile(r"\b(create|delete|update|set|add|remove|login|logout|token|secret|keys?|credential|"
                                 r"password|connection-string|generate-sas|get-credentials|deploy|apply|start|stop|merge|close|"
                                 r"edit|install|upgrade|uninstall|rollback|get|exec|ssh|query)\b")
        for p in rs.CLI_READ_PREFIXES:
            if p.startswith("az rest"):
                self.assertTrue(p.endswith("--url https://management.azure.com/"), p)  # management plane only
                self.assertEqual(p.split()[3].lower(), "get")
                continue
            if p.startswith("az ") and not p.endswith((" show", " list")):
                self.assertIn(p, ("az account show", "az graph query", "az monitor metrics list", "az monitor metrics list-definitions"))
            if p == "az graph query":
                continue
            self.assertFalse(write_verbs.search(p.replace("az deployment", "az depl").replace("scheduled-query", "scheduled-q")), p)
        denied = " ".join(rs.CLI_DENY)
        for needle in ("az keyvault secret", "gh auth token", "az account get-access-token", "az webapp config appsettings",
                       "az storage account keys", "az storage blob", "az monitor log-analytics", "az monitor activity-log",
                       "gh api * -X *", "glab api * --method *", "gh api repos/*/secret-scanning*", "helm get",
                       "az * list-keys", "az rest * vault.azure.net*"):
            self.assertIn(needle, denied)
        for t in rs.CLI_READ_TOOLS:
            for d in rs.CLI_DENY_PREFIXES:
                self.assertFalse(t.startswith(f"Bash({d}"), (t, d))
        for a in self.agents():
            text = a.read_text(encoding="utf-8")
            for needle in ("DEEP DIVES WITH FORGE, CLOUD AND HELM CLIs", "Start the evidence of every finding", "live:",
                           "secret-scanning", "Live checks for"):
                self.assertIn(needle, text, a.name)

    def test_documentation_is_not_evidence(self):
        for a in self.agents():
            text = a.read_text(encoding="utf-8")
            for needle in ("DOCUMENTATION IS NOT EVIDENCE", "documented but not verified", "never good", "A name is not behaviour",
                           "`doc only:`"):
                self.assertIn(needle, text, a.name)
            _, body = rs.load_agent(a.stem)
            self.assertLess(body.index("DOCUMENTATION IS NOT EVIDENCE"), body.index("Your area"), a.name)  # stated before the checklist
        synth = (rs.PLUGIN_DIR / "synthesis.md").read_text(encoding="utf-8")
        for needle in ("Documentation is not evidence", "doc only:", "only as a map"):
            self.assertIn(needle, synth)

    def test_c4_extraction_rules_for_the_scouts(self):
        arch = (rs.PLUGIN_DIR / "agents" / "architecture-scout.md").read_text(encoding="utf-8")
        for needle in ("Only RUNTIME external systems", "REAL name", "an external system is not also a container",
                       "ACTORS:", "EXTERNALS:", "COMPONENTS: lines `name | kind | technology"):
            self.assertIn(needle, arch)
        ops = (rs.PLUGIN_DIR / "agents" / "ops-scout.md").read_text(encoding="utf-8")
        for needle in ("TOPOLOGY", "never pipelines, workflows", "REAL names"):
            self.assertIn(needle, ops)

    def test_public_by_design_is_not_a_finding(self):
        for name in ("security-scout", "isolation-scout"):
            text = (rs.PLUGIN_DIR / "agents" / f"{name}.md").read_text(encoding="utf-8")
            for needle in ("CALIBRATION: public by design is not a finding", "Health and readiness probes", "what an attacker or another customer gains"):
                self.assertIn(needle, text, name)
            _, body = rs.load_agent(name)
            self.assertLess(body.index("CALIBRATION"), body.index("DEEP DIVES"), name)  # stated with the checklist, before the live deep dives

    def test_the_maintainability_scout_starts_from_measurements_and_judges_by_reading(self):
        text = (rs.PLUGIN_DIR / "agents" / "maintainability-scout.md").read_text(encoding="utf-8")
        for needle in ("FACTS.maintainability", "A number is a lead, not a verdict", "SIZE AND COMPLEXITY", "DUPLICATION", "CHANGE HOTSPOTS AND OWNERSHIP",
                       "STATIC ANALYSIS AND FORMATTING DISCIPLINE", "ONBOARDING AND BUILD", "HOTSPOTS:", "DOCUMENTATION IS NOT EVIDENCE", "Live checks for MAINTAINABILITY"):
            self.assertIn(needle, text)
        self.assertEqual(rs.SCOUTS["maintainability"], ("maintainability-scout", ("maintainability",)))

    def test_only_the_maintainability_scout_gets_the_measurements(self):
        import scout_facts
        facts = {"tests": {"tests": 1}, "secret_scan": {"hits": []}, "languages_by_file_count": [], "git_activity": {}, "maintainability": {"x": 1}}
        base = scout_facts.format_facts(facts, exclude=("maintainability",))
        maint = scout_facts.format_facts(facts, only=("languages_by_file_count", "tests", "git_activity", "maintainability"))
        self.assertNotIn("maintainability", base)
        self.assertIn("maintainability", maint)
        self.assertNotIn("secret_scan", maint)

    def test_aspects_written_in_capitals_are_shown_as_labels(self):
        n = rs.normalize({"data_isolation": {"levels": [
            {"aspect": "JOBS AND MESSAGING", "status": "concern", "finding": "f", "evidence": ""}, {"aspect": "DATABASE", "status": "partial", "finding": "f", "evidence": ""},
            {"aspect": "API", "status": "good", "finding": "f", "evidence": ""}, {"aspect": "TLS", "status": "good", "finding": "f", "evidence": ""},
            {"aspect": "OWASP", "status": "good", "finding": "f", "evidence": ""}, {"aspect": "A01 Broken Access Control", "status": "good", "finding": "f", "evidence": ""},
            {"aspect": "Already fine", "status": "good", "finding": "f", "evidence": ""}]}})
        self.assertEqual([l["aspect"] for l in n["data_isolation"]["levels"]],
                         ["Jobs and messaging", "Database", "API", "TLS", "OWASP", "A01 Broken Access Control", "Already fine"])

    def test_the_observability_scout_traces_sensitive_operations_through_the_code(self):
        text = (rs.PLUGIN_DIR / "agents" / "observability-scout.md").read_text(encoding="utf-8")
        for needle in ("FACTS.observability", "AUDIT TRACE", "most sensitive operations", "CORRELATION", "TAMPER-EVIDENCE AND RETENTION", "ATTRIBUTION",
                       "SENSITIVE AND PERSONAL DATA IN LOGS", "DOCUMENTATION IS NOT EVIDENCE", "Live checks for OBSERVABILITY AND AUDIT", "never query the logs"):
            self.assertIn(needle, text)
        self.assertEqual(rs.SCOUTS["observability"], ("observability-scout", ("observability",)))
        self.assertIn("a dedicated scout reviews logging", (rs.PLUGIN_DIR / "agents" / "resilience-scout.md").read_text(encoding="utf-8"))

    def test_only_the_observability_scout_gets_the_observability_measurements_and_log_queries_stay_blocked(self):
        import scout_facts
        facts = {"tests": {}, "secret_scan": {"hits": []}, "languages_by_file_count": [], "git_activity": {}, "maintainability": {"x": 1}, "observability": {"y": 1}}
        base = scout_facts.format_facts(facts, exclude=("maintainability", "observability"))
        self.assertNotIn("observability", base)
        self.assertIn("observability", scout_facts.format_facts(facts, only=("languages_by_file_count", "git_activity", "observability")))
        self.assertIn("Bash(az monitor log-analytics workspace show:*)", rs.CLI_READ_TOOLS)         # retention is management plane
        self.assertNotIn("Bash(az monitor log-analytics query:*)", rs.CLI_READ_TOOLS)
        denied = " ".join(rs.CLI_DENY)
        self.assertIn("az monitor log-analytics query", denied)                                      # the logs themselves
        self.assertIn("az monitor log-analytics workspace get-shared-keys", denied)                  # and the keys

    def test_observability_section_audit_trace_rating_and_issues(self):
        measured = {"production_files_scanned": 100, "logging_libraries": [{"name": "Serilog", "files": 3}], "unstructured_logging": {"total": 40, "top_files": []},
                    "swallowed_exceptions": {"total": 120, "top_files": [{"file": "src/<x>.cs", "count": 9}]},
                    "sensitive_data_in_log_calls_possible": {"total": 4, "top_files": [{"file": "src/Login.cs", "count": 4}]}, "personal_data_in_log_calls_possible": {"total": 1},
                    "security_event_logging": {"auth_related_files": 10, "of_which_with_a_logging_call": 2, "impersonation_files": 1, "impersonation_files_with_logging_or_audit": 0},
                    "correlation_markers": [], "audit_patterns": [], "infrastructure": {"retention_values_in_days": [], "alert_rules": 0}}
        raw = {"observability": {"rating": 5, "summary": "s", "verdict": "Nobody would notice <b>abuse</b>",
                                 "audit_trace": [{"operation": "Impersonate a customer", "audited": "no", "recorded": "", "stored": "", "evidence": "app/main.py:30"},
                                                 {"operation": "Export <i>all</i> invoices", "audited": "partly", "recorded": "route only", "stored": "app log", "evidence": "app/main.py:20"},
                                                 {"operation": "Refund", "audited": "yes", "recorded": "who, amount", "stored": "audit table", "evidence": "app/pay.py"},
                                                 {"operation": "Delete tenant", "audited": "weird"}, {"audited": "no"}],
                                 "findings": [{"aspect": f"a{i}", "status": "good", "finding": "f", "evidence": ""} for i in range(8)], "measured": measured}}
        n = rs.normalize(raw)
        ob = n["observability"]
        self.assertEqual([t["status"] for t in ob["audit_trace"]], ["concern", "partial", "good", "unknown"])
        self.assertEqual(ob["rating"], 3.0)   # eight good findings, but a sensitive operation has no audit record and 120 exceptions are swallowed
        self.assertIn("capped at 3", ob["rating_note"])
        out = rs.render_html(n, {"generated": "now"})
        for text in ("12. Logging, observability &amp; audit", "Audit trace: the most sensitive operations", "Impersonate a customer", "Measured by the harness",
                     "Could the team see, diagnose and reconstruct what happened?", "Files with log calls that may carry sensitive data", "Logging &amp; audit"):
            self.assertIn(text, out)
        self.assertNotIn("<b>abuse</b>", out)
        self.assertNotIn("<i>all</i>", out)
        self.assertNotIn("src/<x>.cs", out)
        self.assertIn('data-status="concern"', out)           # the audit trace rows take part in the status filter
        import scout_issues, scout_export
        issues, _ = scout_issues.collect(n)
        mine = {i["title"]: i["severity"] for i in issues if i["section"] == "observability"}
        self.assertEqual(mine["No audit record: Impersonate a customer"], "high")
        self.assertEqual(mine["Partly audited: Export <i>all</i> invoices"], "medium")
        self.assertNotIn("Refund", " ".join(mine))
        order = [k for k, _ in scout_issues.SECTIONS]
        self.assertEqual(order[:3], ["security", "data_isolation", "observability"])
        md = scout_export.to_markdown(n, {"generated": "now"})
        for text in ("## 12. Logging, observability and audit 3/5", "### Audit trace: the most sensitive operations", "Impersonate a customer"):
            self.assertIn(text, md)
        empty = rs.normalize({})
        self.assertEqual(empty["observability"]["audit_trace"], [])
        self.assertNotIn("Audit trace: the most sensitive", rs.render_html(empty, {"generated": "now"}))

    def test_secret_scan_and_synthesis_rules(self):
        text = (rs.PLUGIN_DIR / "agents" / "security-scout.md").read_text(encoding="utf-8")
        for needle in ("COMMITTED SECRETS", "files_with_matches", "never content mode", "Endpoint=https://",
                       "BEGIN [A-Z ]*PRIVATE KEY", "Never reproduce the value"):
            self.assertIn(needle, text)
        synth = (rs.PLUGIN_DIR / "synthesis.md").read_text(encoding="utf-8")
        for needle in ("committed-secret finding", "Carry over EVERY high-severity", "count mode", "Do not wait for anything"):
            self.assertIn(needle, synth)

    def test_run_claude_resumes_the_session_instead_of_starting_over(self):
        import json as _json
        import subprocess as _sp
        from unittest import mock

        calls = []

        def fake_run(cmd, **kw):
            calls.append((cmd, kw["input"]))
            if len(calls) == 1:   # all work done, but no structured result
                out = {"subtype": "success", "is_error": False, "result": "done", "session_id": "sess-1",
                       "total_cost_usd": 1.0, "num_turns": 7, "duration_ms": 1000}
            else:
                out = {"subtype": "success", "is_error": False, "structured_output": {"x": 1}, "session_id": "sess-1",
                       "total_cost_usd": 0.4, "num_turns": 2, "duration_ms": 1000}
            return _sp.CompletedProcess(cmd, 0, _json.dumps(out), "")

        with mock.patch.object(rs.shutil, "which", return_value="claude"), mock.patch.object(rs.subprocess, "run", fake_run):
            with tempfile.TemporaryDirectory() as d:
                data, info = rs.run_claude("ai", "prompt", {"type": "object"}, ["Read"], Path(d), None, 50, 60, Path(d) / "dump")
                self.assertTrue((Path(d) / "dump" / "ai.attempt1.json").is_file())
                self.assertTrue((Path(d) / "dump" / "ai.attempt2.json").is_file())
        self.assertEqual(data, {"x": 1})
        self.assertNotIn("--resume", calls[0][0])
        self.assertEqual(calls[1][0][calls[1][0].index("--resume") + 1], "sess-1")
        self.assertEqual(calls[1][1], rs.RESUME_PROMPT)
        self.assertEqual(calls[1][0][calls[1][0].index("--max-turns") + 1], "12")
        self.assertAlmostEqual(info["cost_usd"], 1.4)

    def test_run_claude_without_session_retries_and_reports_timeouts(self):
        import json as _json
        import subprocess as _sp
        from unittest import mock

        calls = []

        def fake_run(cmd, **kw):
            calls.append(kw["input"])
            out = {"subtype": "success", "is_error": False, "total_cost_usd": 1.0, "result": "nothing"}
            if len(calls) == 2:
                out["structured_output"] = {"x": 1}
            return _sp.CompletedProcess(cmd, 0, _json.dumps(out), "")

        with mock.patch.object(rs.shutil, "which", return_value="claude"), mock.patch.object(rs.subprocess, "run", fake_run):
            with tempfile.TemporaryDirectory() as d:
                rs.run_claude("ai", "prompt", {}, [], Path(d), None, 50, 60)
        self.assertEqual(calls, ["prompt", "prompt"])

        def slow(cmd, **kw):
            raise _sp.TimeoutExpired(cmd, 1)

        with mock.patch.object(rs.shutil, "which", return_value="claude"), mock.patch.object(rs.subprocess, "run", slow):
            with tempfile.TemporaryDirectory() as d:
                with self.assertRaisesRegex(RuntimeError, "ai: timed out after 60s"):
                    rs.run_claude("ai", "prompt", {}, [], Path(d), None, 50, 60)

    def test_plan_runs(self):
        allnames = list(rs.SCOUTS)
        self.assertEqual(rs.plan_runs(set(), set(), False, set()), (allnames, []))
        run, reused = rs.plan_runs(set(), set(), True, {"ai", "ops"})
        self.assertNotIn("ai", run)
        self.assertEqual(reused, ["ai", "ops"])
        run, reused = rs.plan_runs({"security", "test"}, set(), False, {"security", "ai"})
        self.assertEqual(run, ["test", "security"])  # only runs, even when a result exists
        self.assertEqual(reused, ["ai"])
        run, reused = rs.plan_runs(set(), {"ai"}, False, {"ai"})
        self.assertNotIn("ai", run)
        self.assertEqual(reused, ["ai"])
        with self.assertRaises(ValueError):
            rs._names("security,nope")

    def test_merge_parts_copies_sections_verbatim_and_lists_missing(self):
        parts = {"security": {"security": {"rating": 3, "owasp": [{"aspect": "A01"}]}},
                 "techstack": {"tech_stack": [{"name": "Python"}], "stack_findings": []}}
        merged, failed = rs.merge_parts(parts, {"risks": [{"title": "t"}], "overview": {"headline": "h"}})
        self.assertIs(merged["security"], parts["security"]["security"])
        self.assertEqual(merged["tech_stack"], [{"name": "Python"}])
        self.assertEqual(merged["risks"], [{"title": "t"}])
        self.assertEqual(len(failed), len(rs.SCOUTS) - 2)
        self.assertNotIn("security", failed)
        out = rs.render_html(rs.normalize(merged), {"generated": "now", "failed": failed})
        self.assertIn("Not assessed:", out)
        self.assertIn("architecture", out.split("Not assessed:")[1][:200])
        self.assertNotIn("Not assessed:", rs.render_html(rs.normalize(merged), {"generated": "now", "failed": []}))

    def test_orientation_never_leaks_credentials_and_condense_shortens(self):
        self.assertEqual(rs._strip_credentials("https://user:ghp_secret@github.com/o/r.git"), "https://github.com/o/r.git")
        self.assertEqual(rs._strip_credentials("git@github.com:o/r.git"), "git@github.com:o/r.git")
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("Not a git repository", rs.orient(Path(d)))
        c = rs.condense({"a": ["x" * 500, {"b": "y" * 10}], "n": 3})
        self.assertEqual(len(c["a"][0]), 220)
        self.assertEqual(c["a"][1], {"b": "y" * 10})
        self.assertEqual(c["n"], 3)

    def test_the_deployment_topology_is_required_so_the_diagram_is_not_skipped(self):
        self.assertIn("topology", rs.SCHEMA["properties"]["deployment"]["required"])
        self.assertIn("Always give the TOPOLOGY", (rs.PLUGIN_DIR / "agents" / "ops-scout.md").read_text(encoding="utf-8"))

    def test_schema_requires_every_section(self):
        self.assertEqual(set(rs.SCHEMA["required"]) - set(rs.SCHEMA["properties"]), set())


if __name__ == "__main__":
    unittest.main()
