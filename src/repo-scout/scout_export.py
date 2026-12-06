"""
Text exports of a briefing: Mermaid diagrams (rendered by GitHub, GitLab, Azure DevOps wikis and most Markdown tools) and
the whole briefing as one Markdown document. Everything that comes from the briefing is made safe for Markdown tables
and for Mermaid labels.
"""
from __future__ import annotations

import re

import scout_diagrams as dg

STATUS_WORD = {"good": "good", "partial": "partial", "concern": "CONCERN", "unknown": "unknown", "n/a": "n/a"}


def _label(text, limit: int = 70) -> str:
    """Text that is safe inside a quoted Mermaid label."""
    text = re.sub(r"[\"\[\]{}()<>|`#;\\]", " ", str(text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def mermaid_containers(system_name: str, arch: dict) -> str:
    """People, containers and external systems as a Mermaid flowchart (the C4 container view)."""
    g = dg.build_graph(arch)
    linked = {e["from"] for e in g["edges"]} | {e["to"] for e in g["edges"]}
    nodes = [n for n in g["nodes"] if n["group"] == "container" or n["id"] in linked]
    if not any(n["group"] == "container" for n in nodes):
        return ""
    lines = ["flowchart LR"]
    for n in nodes:
        if n["group"] == "person":
            lines.append(f'    {n["id"]}(("{_label(n["name"])}"))')
    lines.append(f'    subgraph sys["{_label(system_name or "System")}"]')
    for n in nodes:
        if n["group"] != "container":
            continue
        sub = " · ".join(x for x in (dg.KIND_LABEL.get(n["kind"], ""), n.get("tech", "")) if x)
        text = f'{_label(n["name"], 40)}<br/>{_label(sub, 40)}' if sub else _label(n["name"], 40)
        shape = {"database": ("[(", ")]"), "cache": ("[(", ")]"), "blob-storage": ("[(", ")]"), "search": ("[(", ")]"), "queue": ("[[", "]]")}.get(n["kind"], ("[", "]"))
        lines.append(f'        {n["id"]}{shape[0]}"{text}"{shape[1]}')
    lines.append("    end")
    for n in nodes:
        if n["group"] == "external":
            lines.append(f'    {n["id"]}{{{{"{_label(n["name"])}"}}}}')
    for e in g["edges"]:
        if e["from"] in {n["id"] for n in nodes} and e["to"] in {n["id"] for n in nodes}:
            arrow = "-.->" if e.get("style") == "async" else "-->"
            label = _label(e.get("label", ""), 40)
            lines.append(f'    {e["from"]} {arrow}|"{label}"| {e["to"]}' if label else f'    {e["from"]} {arrow} {e["to"]}')
    return "\n".join(lines) + "\n"


def mermaid_deployment(topology: list[dict]) -> str:
    """Deployment nodes as nested Mermaid subgraphs with the hosted containers inside."""
    if not topology:
        return ""
    index = {dg._key(n["name"]): str(i) for i, n in enumerate(topology)}
    children: dict[int, list[int]] = {i: [] for i in range(len(topology))}
    roots: list[int] = []
    for i, n in enumerate(topology):
        p = dg._resolve(n.get("parent", ""), index) if n.get("parent") else None
        (children[int(p)] if p is not None and int(p) != i else roots).append(i)
    lines = ["flowchart TB"]
    drawn: set[int] = set()

    def emit(i: int, depth: int) -> None:
        if i in drawn:
            return
        drawn.add(i)
        n = topology[i]
        pad = "    " * (depth + 1)
        title = " · ".join(x for x in (n["name"], n.get("technology") or n.get("kind", "")) if x)
        lines.append(f'{pad}subgraph n{i}["{_label(title, 60)}"]')
        hosts = dg._split_names(n.get("hosts", ""))
        for j, h in enumerate(hosts):
            lines.append(f'{pad}    h{i}_{j}["{_label(h, 40)}"]')
        for c in children[i]:
            emit(c, depth + 1)
        if not hosts and not children[i]:
            lines.append(f'{pad}    e{i}[" "]')
        lines.append(f"{pad}end")

    for r in roots:
        emit(r, 0)
    for i in range(len(topology)):
        emit(i, 0)  # nodes that sit in a parent cycle are still shown
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------------------------------

def _c(text) -> str:
    """One table cell."""
    return re.sub(r"\s+", " ", str(text or "")).replace("|", "\\|").strip()


def _table(head: list[str], rows: list[list]) -> str:
    if not rows:
        return "_None found._\n"
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(_c(c) for c in r) + " |" for r in rows]
    return "\n".join(out) + "\n"


def _rating(r) -> str:
    return f"{r:g}/5" if r is not None else "not rated"


def _findings(findings: list[dict]) -> str:
    rows = []
    for f in findings:
        ev = f["evidence"]
        if f.get("check") in ("partial", "missing"):
            ev += f" (not found in the repository: {f.get('missing', '')})"
        elif f.get("check") == "doc":
            ev += " (unverified, doc only)"
        rows.append([STATUS_WORD[f["status"]], f"**{f['aspect']}**", f["finding"], ev])
    return _table(["Status", "Aspect", "Finding", "Evidence"], rows)


def _mermaid_block(text: str) -> str:
    return f"```mermaid\n{text}```\n" if text else ""


def to_markdown(a: dict, meta: dict | None = None) -> str:
    """The briefing as Markdown, with Mermaid diagrams for the containers and the deployment."""
    meta = meta or {}
    repo, ov, arch = a["repo"], a["overview"], a["architecture"]
    sec, iso, dep, ai, ts = a["security"], a["data_isolation"], a["dependencies"], a["ai"], a["tests"]
    facts = [("Scope", meta.get("scope", "")), ("Kind", repo["kind"]), ("Commits", repo["commits"] if repo["commits"] else ""),
             ("First commit", repo["first_commit"]), ("Last commit", repo["last_commit"]), ("Default branch", repo["default_branch"])]
    md = [f"# Repo scout: {repo['name']}", "", " · ".join(f"{k}: {v}" for k, v in facts if v), ""]
    if meta.get("failed"):
        md += [f"> **Not assessed:** {', '.join(meta['failed'])}. A scout failed or was skipped.", ""]
    ev = a.get("evidence_check") or {}
    if ev.get("paths_missing"):
        md += [f"> **Evidence check:** {ev['paths_missing']} of {ev.get('paths_checked', 0)} file paths cited by the scouts were not found in the repository.", ""]
    md += [f"**{ov['headline']}**", "", ov["purpose"], ""]
    if ov["users"]:
        md += [f"Users: {ov['users']}", ""]

    rows = [["Security", _rating(sec["rating"]), sec.get("rating_note", "")], ["Data isolation", _rating(iso["rating"]), iso.get("rating_note", "")],
            ["Scalability", _rating(a["scalability"]["rating"]), a["scalability"].get("rating_note", "")],
            ["Resilience", _rating(a["resilience"]["rating"]), a["resilience"].get("rating_note", "")],
            ["Dependencies", _rating(dep["rating"]), dep.get("rating_note", "")], ["Tests", _rating(ts["rating"]), ts.get("rating_note", "")]]
    if ai["present"]:
        rows.append(["AI governance", _rating(ai["rating"]), ai.get("rating_note", "")])
    md += ["## Scores", "", _table(["Area", "Rating", "How it was rated"], rows)]

    md += ["## 1. What it does", "", "**Main capabilities**", ""] + [f"- {c}" for c in ov["capabilities"]] + [""]
    md += ["**Integrations**", "", _table(["System", "Role", "Evidence"], [[i["name"], i["description"], i["evidence"]] for i in ov["integrations"]])]
    md += ["## 2. Tech stack", "", _table(["Category", "Technology", "Version", "Evidence"], [[t["category"], t["name"], t["version"], t["evidence"]] for t in a["tech_stack"]])]
    if a["stack_findings"]:
        md += ["### Stack findings", "", _findings(a["stack_findings"])]

    md += ["## 3. Architecture", "", f"**{arch['style']}**: {arch['summary']}" if arch["style"] else arch["summary"], ""]
    if arch["flow"]:
        md += [f"Main flow: {arch['flow']}", ""]
    if arch["patterns"]:
        md += ["Patterns: " + ", ".join(arch["patterns"]), ""]
    containers = mermaid_containers(repo["name"], arch)
    if containers:
        md += ["### Containers (C4 level 2)", "", _mermaid_block(containers)]
    md += ["### Components", "", _table(["Component", "Kind", "Technology", "Location", "Responsibility"],
                                        [[c["name"], c["kind"], c["technology"], c["location"], c["responsibility"]] for c in arch["components"]])]
    md += ["### External systems", "", _table(["System", "Kind", "Direction", "Mechanism", "Authentication", "Used by"],
                                              [[e["name"], e["kind"], e["direction"], e["mechanism"], e["auth"], e["used_by"]] for e in arch["externals"]])]
    md += ["### Relations", "", _table(["From", "To", "How", "Style"], [[r["from"], r["to"], r["mechanism"], r["style"]] for r in arch["relations"]])]
    if arch["findings"]:
        md += ["### Architecture findings", "", _findings(arch["findings"])]

    md += ["## 4. Deployment", "", a["deployment"]["summary"], ""]
    topo = mermaid_deployment(a["deployment"]["topology"])
    if topo:
        md += ["### Deployment view", "", _mermaid_block(topo)]
    md += [_findings(a["deployment"]["findings"])]

    md += ["## 5. Security and data isolation", "", f"**Security {_rating(sec['rating'])}.** {sec['summary']}", "",
           "### OWASP Top 10 (2021)", "", _findings(sec["owasp"]), "### Encryption, key management and data masking", "", _findings(sec["data_protection"])]
    if sec["findings"]:
        md += ["### Other security findings", "", _findings(sec["findings"])]
    md += [f"### Data isolation {_rating(iso['rating'])}", "", f"Model: {iso['model']}" if iso["model"] else "", iso["summary"], "", _findings(iso["levels"])]
    if iso["violations"]:
        md += ["**Risks and violations**", ""] + [f"- **{v['severity']}** {v['title']}: {v['detail']} `{v['evidence']}`" if v["evidence"] else f"- **{v['severity']}** {v['title']}: {v['detail']}"
                                                  for v in iso["violations"]] + [""]

    db = a["database"]
    md += ["## 6. Database", "", db["summary"], "", _table(["Store", "Kind", "Used for", "Access", "Evidence"], [[s["name"], s["kind"], s["usage"], s["access"], s["evidence"]] for s in db["stores"]])]
    if db["entities"]:
        md += ["### Main entities", "", _table(["Entity", "Description", "Relations"], [[e["name"], e["description"], e["relations"]] for e in db["entities"]])]
    if db["findings"]:
        md += [_findings(db["findings"])]

    md += ["## 7. Scalability and resilience"]
    for title, key in (("Scalability", "scalability"), ("Resilience", "resilience")):
        s = a[key]
        md += ["", f"### {title} {_rating(s['rating'])}", "", s["summary"], ""]
        if s["verdict"]:
            md += [f"**Verdict:** {s['verdict']}", ""]
        if s["dimensions"]:
            md += [_table(["Dimension", "Rating", "Summary"], [[d["dimension"], _rating(d["rating"]), d["summary"]] for d in s["dimensions"]])]
        if key == "resilience" and s["dependencies"]:
            md += ["**What happens when a dependency fails**", "", _table(["Dependency", "On failure", "Handled", "Evidence"],
                                                                         [[d["dependency"], d["on_failure"], d["handled"], d["evidence"]] for d in s["dependencies"]])]
        md += [_findings(s["findings"])]

    md += [f"## 8. Dependencies, licences and lifecycle {_rating(dep['rating'])}", "", dep["summary"], "",
           "_End-of-life dates come from the model's knowledge, not from an online lookup: verify them before acting._", "",
           _table(["Ecosystem", "Manifests", "Direct dependencies", "Lockfile"], [[e["ecosystem"], e["manifests"], e["direct"], e["lockfile"]] for e in dep["ecosystems"]]),
           _findings(dep["findings"]), "### Licences", "", _table(["Licence", "Packages", "Risk", "Notes"], [[x["licence"], x["packages"], x["risk"], x["notes"]] for x in dep["licences"]]),
           "### Lifecycle", "", _table(["Component", "Version", "End of life", "Status", "Evidence"], [[x["component"], x["version"], x["eol"], x["status"], x["evidence"]] for x in dep["lifecycle"]])]

    md += [f"## 9. AI integrations and MCP {_rating(ai['rating'])}" if ai["present"] else "## 9. AI integrations and MCP", "", ai["summary"], ""]
    if ai["integrations"] or ai["mcp"] or ai["capabilities"]:
        md += [_table(["Name", "Provider", "Kind", "Models", "Used for", "Location"], [[i["name"], i["provider"], i["kind"], i["models"], i["usage"], i["location"]] for i in ai["integrations"]]),
               _table(["MCP", "Role", "Scope", "Transport", "Tools", "Auth"], [[m["name"], m["role"], m["scope"], m["transport"], m["tools"], m["auth"]] for m in ai["mcp"]]),
               _table(["Skill, tool or agent", "Kind", "Scope", "Description"], [[c["name"], c["kind"], c["scope"], c["description"]] for c in ai["capabilities"]])]
        if ai["findings"]:
            md += [_findings(ai["findings"])]

    md += [f"## 10. Tests {_rating(ts['rating'])}", "", ts["summary"], ""]
    if ts["verdict"]:
        md += [f"**Do the tests deliver value?** {ts['verdict']}", ""]
    md += [_table(["Layer", "Count", "Framework", "Location", "Notes"], [[s["layer"], s["count"], s["framework"], s["location"], s["notes"]] for s in ts["suites"]]),
           _table(["Tool", "Kind", "Used for", "Location"], [[t["name"], t["kind"], t["usage"], t["location"]] for t in ts["tooling"]])]
    if ts["gaps"]:
        md += ["**Biggest gaps**", ""] + [f"{n}. **{g['severity']}** {g['area']}: {g['detail']}" for n, g in enumerate(sorted(ts["gaps"], key=lambda g: ("high", "medium", "low").index(g["severity"])), 1)] + [""]
    md += [_findings(ts["findings"])]

    order = {"high": 0, "medium": 1, "low": 2}
    md += ["## Risks and recommendations", "", "### Risks", ""] + [f"{n}. **{r['severity']}** {r['title']}: {r['detail']}" for n, r in enumerate(sorted(a["risks"], key=lambda r: order[r["severity"]]), 1)]
    md += ["", "### Recommendations", ""] + [f"{n}. **{r['priority']}** {r['title']}: {r['detail']}" for n, r in enumerate(sorted(a["recommendations"], key=lambda r: order[r["priority"]]), 1)]
    md += ["", "---", "", f"Generated {meta.get('generated', '')} by repo scout (headless Claude, read-only scouts). Ratings are derived from the findings and describe what the "
           "repository shows, not the running system. This is an AI-made briefing of a repository snapshot: verify findings before acting on them.", ""]
    return "\n".join(x for x in md if x is not None).replace("\n\n\n", "\n\n")
