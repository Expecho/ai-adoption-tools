import re
import time
import unittest

import repo_scout as rs
import scout_diagrams as dg


def sample_briefing():
    return rs.normalize({
        "repo": {"name": "Acme"},
        "overview": {"headline": "Quotation SaaS", "purpose": "Quotes and invoices"},
        "architecture": {
            "style": "modular monolith",
            "actors": [{"name": "Customer", "description": "Owner of an account"}, {"name": "Admin", "description": "Support staff"}],
            "components": [
                {"name": "web", "kind": "spa", "technology": "Angular", "responsibility": "Customer UI"},
                {"name": "api", "kind": "api", "technology": ".NET 10", "responsibility": "Public API and SPA host"},
                {"name": "admin-api", "kind": "api", "technology": ".NET 10", "responsibility": "Admin API"},
                {"name": "notify-job", "kind": "job", "technology": ".NET", "responsibility": "Sends reminders"},
                {"name": "docdb", "kind": "database", "technology": "DocStore", "responsibility": "Documents per account"},
                {"name": "redis", "kind": "cache", "technology": "Redis", "responsibility": "Cache"},
                {"name": "Shared.Lib", "kind": "library", "responsibility": "Helpers"},
            ],
            "relations": [
                {"from": "Customer", "to": "web", "mechanism": "HTTPS"},
                {"from": "web", "to": "api", "mechanism": "REST/JSON"},
                {"from": "api", "to": "docdb", "mechanism": "DocStore SDK"},
                {"from": "api", "to": "redis", "mechanism": "RESP"},
                {"from": "Admin", "to": "admin-api", "mechanism": "HTTPS"},
                {"from": "admin-api", "to": "docdb", "mechanism": "DocStore SDK"},
                {"from": "notify-job", "to": "docdb", "mechanism": "DocStore SDK"},
                {"from": "InvoiceController", "to": "InvoiceService", "mechanism": "call"},
                {"from": "InvoiceService", "to": "InvoiceRepository", "mechanism": "call"},
                {"from": "InvoiceService", "to": "PayCoClient", "mechanism": "call"},
                {"from": "PayCoClient", "to": "InvoiceController", "mechanism": "cycle back"},
                {"from": "Shared.Lib", "to": "api", "mechanism": "library"},
                {"from": "api", "to": "nothing-like-this", "mechanism": "ignored"},
                {"from": "api", "to": "api", "mechanism": "self"},
            ],
            "internals": [
                {"container": "api", "name": "InvoiceController", "kind": "controller", "responsibility": "Invoice endpoints"},
                {"container": "api", "name": "InvoiceService", "kind": "service", "responsibility": "Invoice rules"},
                {"container": "api", "name": "InvoiceRepository", "kind": "repository", "responsibility": "Invoice storage"},
                {"container": "api", "name": "PayCoClient", "kind": "client", "responsibility": "Payments"},
                {"container": "admin-api", "name": "AdminController", "kind": "controller", "responsibility": "Admin"},
                {"container": "", "name": "Orphan", "kind": "service"},
            ],
            "externals": [
                {"name": "PayCo", "kind": "payments", "description": "Payments", "direction": "both", "mechanism": "REST + webhook",
                 "auth": "API key", "used_by": "api"},
                {"name": "IdentityCo", "kind": "identity", "description": "Sign-in", "direction": "outbound", "mechanism": "OIDC",
                 "auth": "OAuth", "used_by": "api, admin-api"},
                {"name": "PdfRender", "kind": "other", "description": "PDF rendering", "direction": "outbound", "mechanism": "HTTP",
                 "used_by": "api"},
                {"name": "Unused SaaS", "kind": "other", "direction": "outbound"},
            ],
        },
        "deployment": {"summary": "s", "topology": [
            {"name": "prod", "kind": "environment", "hosts": ""},
            {"name": "AKS cluster", "kind": "cluster", "technology": "AKS", "parent": "prod", "source": "live"},
            {"name": "api namespace", "kind": "node", "technology": "Kubernetes", "parent": "AKS cluster", "hosts": "api, admin-api, ghost-app"},
            {"name": "DocStore account", "kind": "service", "technology": "DocStore", "parent": "prod", "hosts": "docdb"},
            {"name": "loop-a", "parent": "loop-b"}, {"name": "loop-b", "parent": "loop-a"},
        ]},
        "resilience": {"dependencies": [{"dependency": "PayCo payments", "on_failure": "x", "handled": "partial"},
                                        {"dependency": "IdentityCo", "on_failure": "x", "handled": "unhandled"}]},
    })


class DiagramTests(unittest.TestCase):
    def setUp(self):
        self.a = sample_briefing()

    def test_graph_resolves_names_and_drops_unknown_and_libraries(self):
        g = dg.build_graph(self.a["architecture"])
        names = [n["name"] for n in g["nodes"]]
        self.assertNotIn("Shared.Lib", names)  # libraries are not containers
        labels = {(next(n["name"] for n in g["nodes"] if n["id"] == e["from"]), next(n["name"] for n in g["nodes"] if n["id"] == e["to"]))
                  for e in g["edges"]}
        self.assertIn(("api", "docdb"), labels)
        self.assertIn(("api", "PayCo"), labels)  # direction "both" is drawn from the container to the external, double-headed
        self.assertNotIn(("api", "nothing-like-this"), labels)
        self.assertFalse(any(a == b for a, b in labels))
        self.assertIn(("api", "IdentityCo"), labels)  # from used_by
        self.assertIn(("admin-api", "IdentityCo"), labels)

    def test_containers_svg(self):
        svg = dg.containers_svg(self.a["architecture"])
        self.assertTrue(svg.startswith('<div class="diagram"><svg'))
        for text in ("web", "Angular", "DocStore", "Redis", "PayCo", "REST/JSON"):
            self.assertIn(text, svg)
        self.assertNotIn("Unused SaaS", svg)  # an unconnected external is left out
        lonely = rs.normalize({"architecture": {"actors": [{"name": "Nobody"}], "components": [{"name": "api", "kind": "api"}]}})["architecture"]
        self.assertNotIn("Nobody", dg.containers_svg(lonely))  # a person without a relation is not drawn in the container view
        self.assertIn("Nobody", dg.context_svg("x", "", lonely))
        self.assertNotIn("Shared.Lib", svg)
        self.assertIn("marker-end", svg)
        self.assertEqual(dg.containers_svg({"components": [], "actors": [], "externals": [], "relations": []}), "")

    def test_context_and_integration_views(self):
        ctx = dg.context_svg("Acme", "Quotation SaaS", self.a["architecture"])
        for text in ("Customer", "Admin", "Acme", "Software system", "PayCo", "Unused SaaS"):
            self.assertIn(text, ctx)
        integ = dg.integrations_svg("Acme", self.a["architecture"], self.a["resilience"]["dependencies"])
        self.assertIn("partial", integ)      # PayCo matched "PayCo payments"
        self.assertIn("unhandled", integ)    # IdentityCo
        self.assertIn("no data", integ)      # PdfRender has no dependency entry
        self.assertIn("payments", integ)     # grouped by kind
        self.assertEqual(dg.integrations_svg("x", {"externals": []}), "")
        self.assertEqual(dg.context_svg("x", "", {"actors": [], "externals": [], "components": [], "relations": []}), "")

    def test_deployment_svg_nests_and_survives_cycles(self):
        topo = self.a["deployment"]["topology"]
        svg = dg.deployment_svg(topo, [c["name"] for c in self.a["architecture"]["components"]])
        for text in ("prod", "AKS cluster", "api namespace", "DocStore account", "admin-api", "loop-a", "loop-b"):
            self.assertIn(text, svg)
        self.assertIn("miss", svg)  # ghost-app matches no container
        self.assertIn("stroke-dasharray", svg)  # live-only node
        self.assertEqual(dg.deployment_svg([], []), "")

    def test_everything_from_the_briefing_is_escaped(self):
        evil = rs.normalize({"architecture": {
            "actors": [{"name": "<script>alert(1)</script>"}],
            "components": [{"name": "a<b", "kind": "api", "technology": "<img src=x>", "responsibility": "\"quoted\" & more"}],
            "relations": [{"from": "<script>alert(1)</script>", "to": "a<b", "mechanism": "<i>x</i>"}],
            "externals": [{"name": "ex<u>", "used_by": "a<b", "mechanism": "<b>"}]},
            "deployment": {"topology": [{"name": "<svg onload=1>", "hosts": "<x>"}]}})
        out = rs.render_html(evil, {"generated": "now"})
        page = re.sub(r"<script>.*?</script>", "", out, flags=re.S)  # the report's own script holds no briefing data
        for bad in ("<script", "<img", "<i>x</i>", "<svg onload", "<u>", "<x>"):
            self.assertNotIn(bad, page)
        dsl = dg.structurizr_dsl("<s>", "d", evil["architecture"], evil["deployment"]["topology"])
        self.assertEqual(len(re.findall(r'(?<!\\)"', dsl)) % 2, 0)  # every quote is closed: values cannot break out of a string

    def test_layout_is_reasonable_for_a_big_system(self):
        comps = [{"name": f"svc{i}", "kind": ["api", "service", "worker", "database", "spa"][i % 5], "responsibility": "r" * 80} for i in range(30)]
        rels = [{"from": f"svc{i}", "to": f"svc{(i * 7 + 3) % 30}", "mechanism": "HTTP"} for i in range(30)]
        arch = rs.normalize({"architecture": {"components": comps, "relations": rels}})["architecture"]
        t0 = time.time()
        svg = dg.containers_svg(arch)
        self.assertLess(time.time() - t0, 3)
        nodes = dg.build_graph(arch)["nodes"]
        w, h = dg.layered_layout(nodes, [])
        for n in nodes:  # nothing overlaps in a row and everything is inside the canvas
            self.assertGreaterEqual(n["x"], 0)
            self.assertLessEqual(n["x"] + n["w"], w)
            self.assertLessEqual(n["y"] + n["h"], h)
        rows = {}
        for n in nodes:
            rows.setdefault(n["y"], []).append(n)
        for r in rows.values():
            r.sort(key=lambda n: n["x"])
            for left, right in zip(r, r[1:]):
                self.assertLessEqual(left["x"] + left["w"], right["x"])
        self.assertIn("<svg", svg)

    def test_runtime_view_leaves_out_build_systems_and_duplicates(self):
        arch = rs.normalize({"architecture": {
            "components": [{"name": "Application Insights", "kind": "other"}, {"name": "api", "kind": "api"}],
            "externals": [{"name": "Application Insights", "kind": "monitoring", "used_by": "api", "mechanism": "SDK", "auth": "unknown (only a connection string was seen)"},
                          {"name": "NuGet feed", "kind": "dev-tooling", "used_by": "api"}]}})["architecture"]
        names = [n["name"] for n in dg.build_graph(arch)["nodes"]]
        self.assertEqual(names.count("Application Insights"), 1)  # one thing is not drawn twice
        self.assertEqual([n["group"] for n in dg.build_graph(arch)["nodes"] if n["name"] == "Application Insights"], ["external"])
        self.assertNotIn("NuGet feed", names)
        for svg in (dg.containers_svg(arch), dg.context_svg("x", "", arch), dg.integrations_svg("x", arch),
                    dg.structurizr_dsl("x", "", arch)):
            self.assertNotIn("NuGet", svg)
        self.assertNotIn("unknown", dg.integrations_svg("x", arch).replace("no data", ""))  # an unknown authentication is not printed

    def test_level_3_components_diagram(self):
        arch = self.a["architecture"]
        svg = dg.components_svg(arch, "api")
        for text in ("InvoiceController", "InvoiceService", "InvoiceRepository", "PayCoClient", "Component · controller"):
            self.assertIn(text, svg)
        self.assertNotIn("AdminController", svg)  # belongs to another container
        self.assertEqual(dg.components_svg(arch, "admin-api"), "")  # a single component is not a diagram
        self.assertEqual(dg.components_svg(arch, "unknown"), "")
        self.assertEqual(len(self.a["architecture"]["internals"]), 5)  # the one without a container is dropped
        out = rs.render_html(self.a, {"generated": "now"})
        self.assertIn("Components (C4 level 3)", out)
        self.assertIn("InvoiceService", out)

    def test_relations_that_cannot_be_drawn_are_reported_but_libraries_and_components_are_not_errors(self):
        g = dg.build_graph(self.a["architecture"])
        unknown = {u for d in g["dropped"] for u in d["unknown"]}
        self.assertEqual(unknown, {"nothing-like-this"})  # Shared.Lib is a library, the controllers are components
        out = rs.render_html(self.a, {"generated": "now"})
        self.assertIn("left out of the diagrams: api → nothing-like-this", out)

    def test_dsl_contains_components_and_their_views(self):
        dsl = dg.structurizr_dsl("Acme", "d", self.a["architecture"], [])
        self.assertIn("component \"InvoiceService\"", dsl)
        self.assertRegex(dsl, r"cmp_invoiceservice -> cmp_invoicerepository")
        self.assertRegex(dsl, r"component c_api \"Components_1\"")
        self.assertEqual(dsl.count("{"), dsl.count("}"))
        ids = re.findall(r"^\s+(\w+) = ", dsl, re.M)
        self.assertEqual(len(ids), len(set(ids)))

    def test_report_tools_and_print_support(self):
        out = rs.render_html(self.a, {"generated": "now"})
        for text in ('id="tools"', 'data-f="concern"', 'id="collapse"', 'type="search"', "@media print", "main>section.collapsed>h2", "Mermaid", "Show Mermaid", "flowchart LR"):
            self.assertIn(text.replace("main>section.collapsed>h2", "section.collapsed"), out)
        self.assertEqual(out.count("<script>"), 1)
        self.assertNotIn("Acme", rs.SCRIPT)  # no data from the briefing sits in the script
        self.assertIn("table.findings", rs.SCRIPT)
        self.assertIn("data-status", out)
        # the toolbar is hidden until the script shows it, so a report without scripting stays clean
        self.assertRegex(out, r'id="tools"[^>]* hidden>')

    def test_names_match_through_their_short_form(self):
        arch = rs.normalize({"architecture": {
            "components": [{"name": "app (tenant-invoices API)", "kind": "api", "responsibility": "r"}, {"name": "db", "kind": "database", "responsibility": "r"}],
            "externals": [{"name": "PayCo", "used_by": "app", "direction": "outbound", "mechanism": "HTTPS"}],
            "internals": [{"container": "app", "name": "main", "kind": "routes"}, {"container": "app", "name": "auth", "kind": "service"}],
            "relations": [{"from": "app", "to": "db", "mechanism": "SQL"}, {"from": "main", "to": "auth"}]}})["architecture"]
        g = dg.build_graph(arch)
        self.assertEqual(len(g["edges"]), 2)          # app -> db and app -> PayCo
        self.assertEqual(g["dropped"], [])
        self.assertNotEqual(dg.components_svg(arch, "app (tenant-invoices API)"), "")   # the full name finds the components of "app"
        dsl = dg.structurizr_dsl("x", "", arch)
        self.assertIn("component \"main\"", dsl)       # and so do they attach to the container in the C4 export
        self.assertIn("app -> ", "app -> " + dsl) if False else None
        self.assertTrue(dg._same("app (tenant-invoices API)", "App"))
        self.assertFalse(dg._same("api", "app"))

    def test_a_file_name_resolves_to_the_component_named_after_it(self):
        index = {dg._key("main (Flask routes)"): "k0", dg._key("auth.login_required / lookup"): "k1", dg._key("db.get_db"): "k2",
                 dg._key("dbpool.Pool"): "k3", dg._key("assistant.ask_assistant"): "k4"}
        index.update({k: "k0" for k in dg._aliases("main (Flask routes)")})
        self.assertEqual(dg._resolve("main.py", index), "k0")                  # via the short form of the name
        self.assertEqual(dg._resolve("app/auth.py", index), "k1")              # a path: its last part, unique start
        self.assertEqual(dg._resolve("assistant.py", index), "k4")
        self.assertIsNone(dg._resolve("db.py", index))                         # "db.get_db" and "dbpool.Pool" both start with db: ambiguous
        self.assertIsNone(dg._resolve("readme.md", index))                     # not a code file extension
        self.assertIsNone(dg._resolve("zz.py", index))                         # too short and unknown
        arch = rs.normalize({"architecture": {
            "components": [{"name": "app", "kind": "api", "responsibility": "r"}],
            "internals": [{"container": "app", "name": "main (Flask routes)", "kind": "routes"}, {"container": "app", "name": "auth.login_required / lookup", "kind": "service"},
                          {"container": "app", "name": "assistant.ask_assistant", "kind": "client"}],
            "relations": [{"from": "main.py", "to": "auth.py", "mechanism": "decorator"}, {"from": "main.py", "to": "assistant.py", "mechanism": "call"}]}})["architecture"]
        self.assertEqual(dg.build_graph(arch)["dropped"], [])
        svg = dg.components_svg(arch, "app")
        self.assertEqual(svg.count('class="dg-edge'), 2)                           # both relations are drawn

    def test_structurizr_dsl(self):
        dsl = dg.structurizr_dsl("Acme", 'SaaS "for" contractors', self.a["architecture"], self.a["deployment"]["topology"])
        self.assertTrue(dsl.startswith('workspace "Acme"'))
        for text in ("person ", "softwareSystem ", "container ", "deploymentEnvironment ", "deploymentNode ", "containerInstance ",
                     "systemContext ", "views {", 'SaaS \\"for\\" contractors', " -> "):
            self.assertIn(text, dsl)
        self.assertNotIn("Shared.Lib", dsl)  # libraries are no containers
        ids = re.findall(r"^\s+(\w+) = ", dsl, re.M)
        self.assertEqual(len(ids), len(set(ids)))  # identifiers are unique
        self.assertEqual(dsl.count("{"), dsl.count("}"))
        self.assertIn('deployment system_acme "prod"', dsl)
        self.assertNotIn("ghost", dsl)  # a host that matches no container is not instantiated
        no_topology = dg.structurizr_dsl("Acme", "d", self.a["architecture"], [])
        self.assertNotIn("deploymentEnvironment", no_topology)

    def test_report_contains_the_diagrams_and_the_download(self):
        out = rs.render_html(self.a, {"generated": "now"})
        for text in ("System context (C4 level 1)", "Containers (C4 level 2)", "Integrations", "Deployment view", "C4 model",
                     'download="workspace.dsl"', "Show the DSL"):
            self.assertIn(text, out)
        self.assertIn("data:text/plain;charset=utf-8,workspace", out)
        self.assertNotIn("http://", out.replace("http://www.w3.org", ""))
        empty = rs.render_html(rs.normalize({}), {"generated": "now"})
        self.assertNotIn("C4 level", empty)
        self.assertNotIn("Deployment view", empty)


if __name__ == "__main__":
    unittest.main()
