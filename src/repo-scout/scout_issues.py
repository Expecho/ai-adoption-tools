"""
The issues report: every issue of a briefing as one flat, prioritised list in a page of its own. Security comes first, then data
isolation, then the other sections.

An issue is a finding that is a concern or only partly met, a violation, a gap, a risk, an unhandled dependency, an end-of-life
component, a risky licence or a maintainability hotspot. Findings that could not be determined (status unknown) are not issues:
the page only counts them. The severity of a finding comes from its status and its section (security and data isolation weigh
most); risks, violations and gaps keep the severity their scout gave them.
"""
from __future__ import annotations

import html
import re

# the order of the page: security and isolation first, then the rest
SECTIONS = [
    ("security", "Security"), ("data_isolation", "Data isolation"), ("observability", "Logging, observability and audit"), ("dependencies", "Dependencies, licences and lifecycle"),
    ("resilience", "Resilience"), ("scalability", "Scalability"), ("tests", "Tests"), ("maintainability", "Maintainability"),
    ("architecture", "Architecture"), ("deployment", "Deployment"), ("database", "Database"), ("ai", "AI integrations"),
    ("stack", "Tech stack"), ("risks", "Overall risks"),
]
PREFIX = {"security": "SEC", "data_isolation": "ISO", "dependencies": "DEP", "resilience": "RES", "scalability": "SCA", "tests": "TST",
          "maintainability": "MNT", "observability": "OBS", "architecture": "ARC", "deployment": "DPL", "database": "DB", "ai": "AI", "stack": "STK", "risks": "RSK"}
RANK = {"high": 0, "medium": 1, "low": 2}
HEAVY = ("security", "data_isolation")   # a concern here is high; elsewhere it is medium


def esc(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def rich(x) -> str:
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(x))


def _issue(section: str, severity: str, kind: str, title: str, detail: str = "", evidence: str = "", check: str = "", missing: str = "",
           advice: str = "", group: str = "") -> dict:
    return {"section": section, "severity": severity, "kind": kind, "title": title, "detail": detail, "evidence": evidence, "check": check,
            "missing": missing, "advice": advice, "group": group}


def _from_findings(section: str, findings: list[dict], group: str = "") -> tuple[list[dict], int]:
    """Issues from findings (concern and partial) and the number of findings that could not be determined."""
    out, unknown = [], 0
    for f in findings:
        if f["status"] == "unknown":
            unknown += 1
        elif f["status"] == "concern":
            out.append(_issue(section, "high" if section in HEAVY else "medium", "finding", f["aspect"], f["finding"], f["evidence"], f.get("check", ""),
                              f.get("missing", ""), group=group))
        elif f["status"] == "partial":
            out.append(_issue(section, "medium" if section in HEAVY else "low", "finding", f["aspect"], f["finding"], f["evidence"], f.get("check", ""),
                              f.get("missing", ""), group=group))
    return out, unknown


def collect(a: dict) -> tuple[list[dict], dict[str, int]]:
    """All issues of the normalised briefing, and per section the number of aspects that could not be determined."""
    issues: list[dict] = []
    unknown: dict[str, int] = {}

    def take(section: str, findings: list[dict], group: str = "") -> None:
        got, n = _from_findings(section, findings, group)
        issues.extend(got)
        unknown[section] = unknown.get(section, 0) + n

    sec = a["security"]
    take("security", sec["owasp"], "OWASP Top 10")
    take("security", sec["data_protection"], "Encryption, keys and data masking")
    take("security", sec["findings"], "Other security")

    iso = a["data_isolation"]
    for v in iso["violations"]:
        issues.append(_issue("data_isolation", v["severity"], "violation", v["title"], v["detail"], v["evidence"], group="Violations"))
    sp = a["separation"]
    for e in sp["endpoints"]:
        if e["verdict"] in ("violation", "risk"):
            issues.append(_issue("data_isolation", e["severity"], "endpoint", f"{e['method']} {e['route']}", e["summary"], e["evidence"], e.get("check", ""), e.get("missing", ""),
                                 group="Endpoints (" + ("violation" if e["verdict"] == "violation" else "at risk") + ")"))
        elif e["verdict"] == "unknown":
            unknown["data_isolation"] = unknown.get("data_isolation", 0) + 1
    for c in sp["code"]:
        issues.append(_issue("data_isolation", c["severity"], "code", f"{c['kind'] or 'Code'}: {c['file']}" + (f":{c['line']}" if c["line"] else ""), c["why"], c["evidence"],
                             c.get("check", ""), c.get("missing", ""), group="Code outside the endpoints"))
    take("data_isolation", iso["levels"], "Layers")

    dep = a["dependencies"]
    for x in dep["lifecycle"]:
        if x["status"] in ("eol", "ending"):
            issues.append(_issue("dependencies", "high" if x["status"] == "eol" else "medium", "lifecycle", f"{x['component']} {x['version']}".strip(),
                                 f"{'End of life' if x['status'] == 'eol' else 'Support ends'}{': ' + x['eol'] if x['eol'] else ''}", x["evidence"], group="Lifecycle"))
    for x in dep["licences"]:
        if x["risk"] in ("high", "medium"):
            issues.append(_issue("dependencies", x["risk"], "licence", x["licence"], x["notes"] or f"{x['packages']} package(s)", group="Licences"))
    take("dependencies", dep["findings"], "Supply chain")

    res = a["resilience"]
    for d in res["dependencies"]:
        if d["handled"] in ("unhandled", "partial"):
            issues.append(_issue("resilience", "high" if d["handled"] == "unhandled" else "medium", "dependency", f"When {d['dependency']} fails",
                                 d["on_failure"], d["evidence"], group="Dependencies"))
    take("resilience", res["findings"])
    take("scalability", a["scalability"]["findings"])

    ts = a["tests"]
    for g in ts["gaps"]:
        issues.append(_issue("tests", g["severity"], "gap", g["area"], g["detail"], g["evidence"], group="Untested risks"))
    take("tests", ts["findings"], "Test quality")

    ob = a["observability"]
    for t in ob["audit_trace"]:
        if t["audited"] in ("no", "partly"):
            issues.append(_issue("observability", "high" if t["audited"] == "no" else "medium", "audit", f"No audit record: {t['operation']}" if t["audited"] == "no" else f"Partly audited: {t['operation']}",
                                 t["recorded"] or "", t["evidence"], t.get("check", ""), t.get("missing", ""), group="Audit trace"))
    take("observability", ob["findings"], "Logging, monitoring and audit")

    mt = a["maintainability"]
    for h in mt["hotspots"]:
        issues.append(_issue("maintainability", "medium", "hotspot", h["file"], h["reason"], advice=h["advice"], group="Hardest to change"))
    take("maintainability", mt["findings"])

    take("architecture", a["architecture"]["findings"])
    take("deployment", a["deployment"]["findings"])
    take("database", a["database"]["findings"])
    take("ai", a["ai"]["findings"])
    take("stack", a["stack_findings"])

    for r in a["risks"]:
        issues.append(_issue("risks", r["severity"], "risk", r["title"], r["detail"]))

    order = {k: i for i, (k, _) in enumerate(SECTIONS)}
    issues.sort(key=lambda i: (order[i["section"]], RANK[i["severity"]]))   # stable: the scout's own order is kept within a severity
    counters: dict[str, int] = {}
    for i in issues:
        counters[i["section"]] = counters.get(i["section"], 0) + 1
        i["id"] = f"{PREFIX[i['section']]}-{counters[i['section']]:02d}"
    return issues, unknown


CSS = """
.issue{background:var(--surface);border:1px solid var(--border);border-left:5px solid var(--border);border-radius:8px;padding:12px 16px;margin:10px 0}
.issue.high{border-left-color:var(--bad)}.issue.medium{border-left-color:var(--warn)}.issue.low{border-left-color:var(--accent)}
.issue header{display:flex;flex-wrap:wrap;gap:8px;align-items:baseline;margin-bottom:4px}
.issue .id{font:600 12px ui-monospace,Consolas,monospace;color:var(--muted)}
.issue h3{margin:0;font-size:1rem}
.issue .grp{font-size:12px;color:var(--muted)}
.issue .adv{margin-top:6px}
.issue .ev{margin-top:6px;font-size:13px}
.sum td.n,.sum th.n{text-align:right;font-variant-numeric:tabular-nums}
.sum tr.total td{font-weight:650}
.sev{display:inline-block;font-size:12px;font-weight:650;padding:1px 8px;border-radius:999px;border:1px solid var(--border);text-transform:uppercase;letter-spacing:.03em}
.sev.high{border-color:var(--bad);color:var(--bad)}.sev.medium{border-color:var(--warn);color:var(--warn)}.sev.low{border-color:var(--accent);color:var(--accent)}
.toolbar .chip.on{background:var(--accent-soft);border-color:var(--accent)}
"""

SCRIPT = """(function(){
document.documentElement.classList.add('js');
var bar=document.getElementById('tools');if(!bar){return;}
bar.hidden=false;
var cards=[].slice.call(document.querySelectorAll('.issue'));
var sev='all',query='';
function apply(){
cards.forEach(function(c){
var okS=sev==='all'||c.getAttribute('data-sev')===sev;
var okQ=!query||c.textContent.toLowerCase().indexOf(query)>-1;
c.hidden=!(okS&&okQ);});
[].forEach.call(document.querySelectorAll('main > section.issues-section'),function(s){
var any=[].some.call(s.querySelectorAll('.issue'),function(c){return !c.hidden;});
s.hidden=!any&&(sev!=='all'||query!=='');});}
bar.addEventListener('click',function(e){
var b=e.target.closest('button');if(!b){return;}
if(b.getAttribute('data-sev')){
sev=b.getAttribute('data-sev');
[].forEach.call(bar.querySelectorAll('[data-sev]'),function(x){x.classList.toggle('on',x===b);});
apply();}});
document.getElementById('q').addEventListener('input',function(e){query=e.target.value.toLowerCase();apply();});
})();"""


def _evidence(i: dict) -> str:
    if not i["evidence"]:
        return ""
    cell = f'<div class="ev"><span class="tag">Evidence:</span> {rich(i["evidence"])}'
    if i["check"] in ("partial", "missing"):
        cell += f' <span class="ev bad">⚠ not found in the repository: {esc(i["missing"])}</span>'
    elif i["check"] == "ok":
        cell += ' <span class="ev ok">✓</span>'
    elif i["check"] == "doc":
        cell += ' <span class="ev doc">unverified (doc only)</span>'
    return cell + "</div>"


def _card(i: dict) -> str:
    return (f'<article class="issue {i["severity"]}" data-sev="{i["severity"]}" id="{i["id"]}"><header><span class="id">{i["id"]}</span>'
            f'<span class="sev {i["severity"]}">{i["severity"]}</span><h3>{rich(i["title"])}</h3>'
            + (f'<span class="grp">{esc(i["group"])}</span>' if i["group"] else "") + "</header>"
            + (f'<p>{rich(i["detail"])}</p>' if i["detail"] else "") + _evidence(i)
            + (f'<p class="adv"><b>What would help:</b> {rich(i["advice"])}</p>' if i["advice"] else "") + "</article>")


def render_issues_html(a: dict, meta: dict, css: str = "") -> str:
    """The issues page. `css` is the base style of the main report, so that both pages look alike."""
    issues, unknown = collect(a)
    titles = dict(SECTIONS)
    repo = a["repo"]["name"]
    counts = {k: {"high": 0, "medium": 0, "low": 0} for k, _ in SECTIONS}
    for i in issues:
        counts[i["section"]][i["severity"]] += 1
    total = {s: sum(c[s] for c in counts.values()) for s in ("high", "medium", "low")}

    def rating(key: str):
        s = a.get(key) if key in a else None
        return s.get("rating") if isinstance(s, dict) else None

    rows = ""
    for key, title in SECTIONS:
        c = counts[key]
        n = sum(c.values())
        if not n and not unknown.get(key):
            continue
        r = rating(key)
        rows += (f'<tr><td><a href="#s-{key}">{esc(title)}</a></td><td class="n">{c["high"] or ""}</td><td class="n">{c["medium"] or ""}</td>'
                 f'<td class="n">{c["low"] or ""}</td><td class="n">{n}</td><td class="n">{unknown.get(key) or ""}</td><td class="n">{f"{r:g}/5" if r is not None else ""}</td></tr>')
    summary = ('<div class="scroll"><table class="sum"><thead><tr><th>Section</th><th class="n">High</th><th class="n">Medium</th><th class="n">Low</th>'
               '<th class="n">Issues</th><th class="n">Could not be determined</th><th class="n">Rating</th></tr></thead>'
               f'<tbody>{rows}<tr class="total"><td>Total</td><td class="n">{total["high"]}</td><td class="n">{total["medium"]}</td><td class="n">{total["low"]}</td>'
               f'<td class="n">{sum(total.values())}</td><td class="n">{sum(unknown.values()) or ""}</td><td></td></tr></tbody></table></div>') if rows else ""

    body = ""
    for key, title in SECTIONS:
        mine = [i for i in issues if i["section"] == key]
        if not mine:
            continue
        c = counts[key]
        body += (f'<section class="issues-section" id="s-{key}"><h2>{esc(title)} <span class="tag">{c["high"]} high · {c["medium"]} medium · {c["low"]} low</span></h2>'
                 + "".join(_card(i) for i in mine) + "</section>")
    if not issues:
        body = '<div class="callout good"><b>No issues were found.</b> Every finding is either met or could not be determined from the repository.</div>'

    scope = f' · Scope: {esc(meta.get("scope"))}' if meta.get("scope") else ""
    sp = a["separation"]
    separation_note = (f'<p class="tag"><b>Data separation:</b> {esc(sp["summary"])} The per-endpoint detail, including the endpoints that are fine, is in the full report.</p>'
                       if sp["summary"] else "")
    report = f'<a href="{esc(meta["report_file"])}">Full report</a>' if meta.get("report_file") else ""
    failed = (f'<div class="callout warn"><b>Not assessed:</b> {esc(", ".join(meta["failed"]))}. These areas are missing from this list because a scout failed or was skipped.</div>'
              if meta.get("failed") else "")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Issues: {esc(repo)}</title>
<style>{css}{CSS}</style>
</head>
<body>
<main>
<h1>Issues: {esc(repo)}</h1>
<p class="sub">{sum(total.values())} issues: {total["high"]} high, {total["medium"]} medium, {total["low"]} low{scope}. Generated {esc(meta.get("generated", ""))}. {report}</p>
<div class="callout info"><b>How the severity is set.</b> A concern is <b>high</b> in security and data isolation and <b>medium</b> elsewhere; a finding that is only partly met is one step lower.
Violations, gaps and risks keep the severity their scout gave them; an unhandled dependency failure, an end-of-life component and a high-risk licence are high. Findings that could not be
determined from the repository are not issues: they are only counted. Security comes first, then data isolation, then the other sections.</div>
{failed}
<div class="toolbar" id="tools" role="toolbar" aria-label="Filter the issues" hidden>
<input type="search" id="q" placeholder="Search the issues…" aria-label="Search the issues">
<span class="lbl">Show</span>
<button type="button" data-sev="all" class="on">All</button><button type="button" data-sev="high">High</button><button type="button" data-sev="medium">Medium</button><button type="button" data-sev="low">Low</button>
</div>
{summary}
{separation_note}
{body}
<footer><p>An AI-made briefing of a repository snapshot, listed as issues: verify each one before acting. Ratings are derived from the findings; the evidence of each issue is checked against the repository where it cites files.</p></footer>
</main>
<script>{SCRIPT}</script>
</body>
</html>
"""
