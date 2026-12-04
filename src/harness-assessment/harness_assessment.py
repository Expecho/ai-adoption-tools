#!/usr/bin/env python3
"""
Agentic harness assessment: how well is a repository set up for AI coding agents?

Runs headless Claude (`claude -p`) in the repository you point it at, with the `assess` skill from
this folder's plugin (plugin/skills/assess/SKILL.md). The skill inspects the repository read-only and
returns a structured assessment (pillar scores, workflow, timeline, strengths, gaps, recommendations),
which this script renders as one self-contained HTML file (and optionally keeps as JSON).

Usage:
    python harness_assessment.py C:\\Sources\\my-repo
    python harness_assessment.py ~/src/my-repo --out my-repo.html --json my-repo.json
    python harness_assessment.py /Users/me/src/my-repo --model sonnet --max-turns 80

Requires the `claude` CLI on the PATH (logged in). No other dependencies.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_DIR = HERE / "plugin"
PLUGIN_NAME = "harness-assessment"
SKILL_NAME = "assess"

PILLARS = [
    ("instructions", "Agent instructions", False),
    ("build-verify", "Build & verify", False),
    ("feedback", "Feedback speed", False),
    ("gates", "Deterministic gates", False),
    ("docs", "Docs & discoverability", False),
    ("security", "Security & governance", True),
    ("extensions", "Agent extensions (supply chain)", True),
    ("observability", "Observability", False),
]
WORKFLOW_STEPS = [
    "Work item with acceptance criteria", "Spec or plan", "Implement (with tests)",
    "Verify locally (one command)", "Deterministic gates (hooks, pre-commit)", "CI (build, test, scan)",
    "Agent or human review", "PR with evidence", "Human merge (branch protection)",
    "Retro: improve the harness",
]

_STR = {"type": "string"}
_ITEM = {
    "type": "object",
    "properties": {"name": _STR, "location": _STR, "description": _STR},
    "required": ["name", "location"],
}
_INDICATOR = {
    "type": "object",
    "properties": {"indicator": _STR, "status": {"enum": ["met", "partial", "absent", "unknown"]}, "evidence": _STR},
    "required": ["indicator", "status", "evidence"],
}
SCHEMA = {
    "type": "object",
    "properties": {
        "repo": {
            "type": "object",
            "properties": {
                "name": _STR, "summary": _STR, "default_branch": _STR, "commits": {"type": "integer"},
                "first_commit": _STR, "last_commit": _STR, "languages": {"type": "array", "items": _STR},
            },
            "required": ["name", "summary"],
        },
        "verdict": {
            "type": "object",
            "properties": {
                "headline": _STR, "summary": _STR, "overall_score": {"type": "number"},
                "gate_status": {"enum": ["pass", "warn", "fail"]},
            },
            "required": ["headline", "summary", "overall_score", "gate_status"],
        },
        "pillars": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"enum": [p[0] for p in PILLARS]}, "name": _STR, "gate": {"type": "boolean"},
                    "score": {"type": "number"}, "summary": _STR,
                    "indicators": {"type": "array", "items": _INDICATOR},
                },
                "required": ["id", "name", "gate", "score", "summary", "indicators"],
            },
        },
        "workflow": {
            "type": "object",
            "properties": {
                "description": _STR,
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"name": _STR, "status": {"enum": ["present", "partial", "absent"]}, "evidence": _STR},
                        "required": ["name", "status", "evidence"],
                    },
                },
            },
            "required": ["description", "steps"],
        },
        "inventory": {
            "type": "object",
            "properties": {
                "skills": {"type": "array", "items": _ITEM},
                "commands": {"type": "array", "items": _ITEM},
                "agents": {"type": "array", "items": {**_ITEM, "properties": {**_ITEM["properties"], "model": _STR}}},
                "mcp_servers": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"name": _STR, "config_file": _STR, "runs_as": _STR,
                                       "pinned": {"enum": ["yes", "no", "n/a"]}, "notes": _STR},
                        "required": ["name", "config_file"],
                    },
                },
                "tools": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"name": _STR, "kind": {"enum": ["hook", "permission", "plugin", "cli", "other"]},
                                       "source": _STR, "description": _STR},
                        "required": ["name", "kind"],
                    },
                },
            },
            "required": ["skills", "commands", "agents", "mcp_servers", "tools"],
        },
        "timeline": {
            "type": "array",
            "items": {"type": "object", "properties": {"when": _STR, "milestone": _STR}, "required": ["when", "milestone"]},
        },
        "strengths": {"type": "array", "items": _STR},
        "gaps": {"type": "array", "items": _STR},
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": _STR, "detail": _STR, "pillar": _STR, "priority": {"enum": ["high", "medium", "low"]},
                },
                "required": ["title", "detail", "priority"],
            },
        },
    },
    "required": ["repo", "verdict", "pillars", "workflow", "inventory", "timeline", "strengths", "gaps", "recommendations"],
}


# --------------------------------------------------------------------------------------------------
# Input path handling (Windows or macOS/Linux)
# --------------------------------------------------------------------------------------------------

def normalize_repo_path(raw: str) -> Path:
    """Expand ~ and environment variables, strip quotes, resolve; require an existing directory."""
    p = raw.strip().strip('"').strip("'")
    if not p:
        raise ValueError("no path given")
    p = os.path.expandvars(os.path.expanduser(p))
    path = Path(p)
    if not path.is_dir():
        raise ValueError(f"not a directory: {path}")
    return path.resolve()


def is_git_repo(path: Path) -> bool:
    return (path / ".git").exists()


# --------------------------------------------------------------------------------------------------
# Running headless Claude
# --------------------------------------------------------------------------------------------------

READ_ONLY_TOOLS = [
    "Skill", "Read", "Glob", "Grep",
    "Bash(git log:*)", "Bash(git ls-files:*)", "Bash(git shortlog:*)", "Bash(git branch:*)",
    "Bash(git remote:*)", "Bash(git rev-list:*)", "Bash(git show:*)", "Bash(git rev-parse:*)",
    "Bash(git config --get:*)", "Bash(git describe:*)",
]
DISALLOWED_TOOLS = ["Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch"]


def build_command(exe: str, repo: Path, model: str | None, max_turns: int) -> list[str]:
    cmd = [
        exe, "-p",
        "--plugin-dir", str(PLUGIN_DIR),
        # Do not load the assessed repository's own settings: its hooks would otherwise run on this machine.
        "--setting-sources", "user",
        "--allowedTools", *READ_ONLY_TOOLS,
        "--disallowedTools", *DISALLOWED_TOOLS,
        "--output-format", "json",
        "--json-schema", json.dumps(SCHEMA),
        "--no-session-persistence",
        "--max-turns", str(max_turns),
    ]
    if model:
        cmd += ["--model", model]
    return cmd


def run_assessment(repo: Path, model: str | None, max_turns: int, timeout: int) -> tuple[dict, dict]:
    """Return (assessment, run_info). Raises RuntimeError with a readable message on failure."""
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("`claude` CLI not found on PATH")
    # Explicit skill invocation: Claude Code expands `/plugin:skill args` before the model runs.
    prompt = (
        f"/{PLUGIN_NAME}:{SKILL_NAME} {repo}\n\n"
        "Assess the repository in the current directory. Return the assessment as the structured result."
    )
    for attempt in (1, 2):  # the model occasionally emits invalid JSON for the structured result: retry once
        res = subprocess.run(
            build_command(exe, repo, model, max_turns),
            input=prompt, capture_output=True, text=True, encoding="utf-8",
            cwd=str(repo), timeout=timeout,
        )
        if res.returncode != 0 and not res.stdout.strip():
            raise RuntimeError(f"claude -p failed (exit {res.returncode}): {res.stderr.strip()[:500]}")
        try:
            out = json.loads(res.stdout)
        except json.JSONDecodeError:
            raise RuntimeError(f"claude -p returned no JSON: {(res.stdout or res.stderr).strip()[:500]}")
        if out.get("subtype") == "error_max_structured_output_retries" and attempt == 1:
            print("note: invalid structured output, retrying once...", file=sys.stderr)
            continue
        break
    if out.get("is_error"):
        detail = out.get("result") or "; ".join(str(e) for e in out.get("errors") or []) or "no message"
        raise RuntimeError(f"claude -p error ({out.get('subtype')}, {out.get('num_turns')} turns): {str(detail)[:500]}")
    data = out.get("structured_output")
    if not isinstance(data, dict):
        data = _extract_json(str(out.get("result") or ""))
    if not isinstance(data, dict):
        raise RuntimeError(f"no assessment in the response: {str(out.get('result'))[:500]}")
    info = {"cost_usd": out.get("total_cost_usd") or 0.0, "turns": out.get("num_turns"),
            "duration_s": round((out.get("duration_ms") or 0) / 1000), "denials": out.get("permission_denials") or []}
    return data, info


def _extract_json(text: str):
    start = text.find("{")
    if start < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text[start:])[0]
    except json.JSONDecodeError:
        return None


# --------------------------------------------------------------------------------------------------
# Normalising the assessment (the model output is data: never trust its shape)
# --------------------------------------------------------------------------------------------------

def _num(v, lo: float, hi: float, default: float = 0.0) -> float:
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default


def _s(v) -> str:
    return "" if v is None else str(v)


def _list(v) -> list:
    return v if isinstance(v, list) else []


def gate_status(pillars: list[dict]) -> str:
    gates = [p["score"] for p in pillars if p["gate"]]
    if not gates:
        return "pass"
    low = min(gates)
    return "fail" if low <= 2 else "warn" if low < 4 else "pass"


def derive_extensions_score(indicators: list[dict], inventory: dict) -> tuple[int, str] | None:
    """The strict ladder for the extensions gate (see SKILL.md). Returns (score, rung explanation), or None
    when the model did not report conditions E1 to E7."""
    st: dict[str, str] = {}
    for i in indicators:
        m = re.match(r"\s*\**\s*(E[1-7])(?!\d)", i["indicator"])
        if m and m.group(1) not in st:
            st[m.group(1)] = i["status"]
    if len(st) < 7:
        return None
    in_use = (any(inventory[k] for k in ("skills", "commands", "agents", "mcp_servers"))
              or any(t["kind"] in ("hook", "plugin") for t in inventory["tools"]))
    if not in_use:
        return 4, "no extensions in use: nothing to vet"
    lenient = lambda c: st[c] in ("met", "unknown")  # E1 to E3: lack of visibility never fails a repo
    strict = lambda c: st[c] == "met"                # E4 to E7: only a definite pass counts
    if not lenient("E1"):
        return 1, "E1 not met: extension configuration is not committed"
    if not (lenient("E2") and lenient("E3")):
        bad = [c for c in ("E2", "E3") if not lenient(c)]
        return 2, f"{' and '.join(bad)} not met"
    if not (strict("E4") and strict("E5")):
        bad = [c for c in ("E4", "E5") if not strict(c)]
        return 3, f"{' and '.join(bad)} not met"
    if not (strict("E6") and strict("E7")):
        bad = [c for c in ("E6", "E7") if not strict(c)]
        return 4, f"{' and '.join(bad)} not met"
    return 5, "all conditions met"


def normalize(data: dict) -> dict:
    """Coerce the assessment into the shape the renderer expects; recompute the derived numbers."""
    by_id = {str(p.get("id")): p for p in _list(data.get("pillars")) if isinstance(p, dict)}
    pillars = []
    for pid, name, gate in PILLARS:
        p = by_id.get(pid, {})
        inds = [
            {"indicator": _s(i.get("indicator")),
             "status": i.get("status") if i.get("status") in ("met", "partial", "absent", "unknown") else "unknown",
             "evidence": _s(i.get("evidence"))}
            for i in _list(p.get("indicators")) if isinstance(i, dict)
        ]
        pillars.append({"id": pid, "name": name, "gate": gate, "score": _num(p.get("score"), 1, 5, 1),
                        "summary": _s(p.get("summary")) or "Not assessed.", "indicators": inds})
    mean = round(sum(p["score"] for p in pillars) / len(pillars), 1)
    gate = gate_status(pillars)
    overall = min(mean, 3.0) if gate == "fail" else mean

    v = data.get("verdict") if isinstance(data.get("verdict"), dict) else {}
    r = data.get("repo") if isinstance(data.get("repo"), dict) else {}
    w = data.get("workflow") if isinstance(data.get("workflow"), dict) else {}
    steps_in = {_s(s.get("name")).lower(): s for s in _list(w.get("steps")) if isinstance(s, dict)}
    steps = []
    for name in WORKFLOW_STEPS:
        s = steps_in.get(name.lower()) or next((x for k, x in steps_in.items() if k.startswith(name.lower()[:12])), {})
        steps.append({"name": name, "status": s.get("status") if s.get("status") in ("present", "partial", "absent") else "absent",
                      "evidence": _s(s.get("evidence"))})
    inv = data.get("inventory") if isinstance(data.get("inventory"), dict) else {}
    items = lambda key, fields: [{f: _s(x.get(f)) for f in fields}
                                 for x in _list(inv.get(key)) if isinstance(x, dict) and _s(x.get("name"))]
    inventory = {
        "skills": items("skills", ("name", "location", "description")),
        "commands": items("commands", ("name", "location", "description")),
        "agents": items("agents", ("name", "location", "description", "model")),
        "mcp_servers": items("mcp_servers", ("name", "config_file", "runs_as", "pinned", "notes")),
        "tools": items("tools", ("name", "kind", "source", "description")),
    }
    for p in pillars:
        if p["id"] == "extensions":
            derived = derive_extensions_score(p["indicators"], inventory)
            if derived and derived[0] != p["score"]:
                p["summary"] += f" Score set to {derived[0]} by the strict rule ({derived[1]}); the model had given {p['score']:g}."
                p["score"] = float(derived[0])
    mean = round(sum(p["score"] for p in pillars) / len(pillars), 1)
    gate = gate_status(pillars)
    overall = min(mean, 3.0) if gate == "fail" else mean
    return {
        "inventory": inventory,
        "repo": {"name": _s(r.get("name")) or "repository", "summary": _s(r.get("summary")),
                 "default_branch": _s(r.get("default_branch")), "commits": r.get("commits"),
                 "first_commit": _s(r.get("first_commit")), "last_commit": _s(r.get("last_commit")),
                 "languages": [_s(x) for x in _list(r.get("languages"))]},
        "verdict": {"headline": _s(v.get("headline")), "summary": _s(v.get("summary")),
                    "overall_score": overall, "mean_score": mean, "gate_status": gate},
        "pillars": pillars,
        "workflow": {"description": _s(w.get("description")), "steps": steps},
        "timeline": [{"when": _s(t.get("when")), "milestone": _s(t.get("milestone"))}
                     for t in _list(data.get("timeline")) if isinstance(t, dict)],
        "strengths": [_s(x) for x in _list(data.get("strengths"))],
        "gaps": [_s(x) for x in _list(data.get("gaps"))],
        "recommendations": [
            {"title": _s(x.get("title")), "detail": _s(x.get("detail")), "pillar": _s(x.get("pillar")),
             "priority": x.get("priority") if x.get("priority") in ("high", "medium", "low") else "medium"}
            for x in _list(data.get("recommendations")) if isinstance(x, dict)],
    }


# --------------------------------------------------------------------------------------------------
# HTML rendering
# --------------------------------------------------------------------------------------------------

def esc(text) -> str:
    return html.escape(_s(text), quote=True)


def rich(text) -> str:
    """Escape, then turn `code` spans into <code>."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))


STATUS_ICON = {"met": ('<span class="f">●</span>', "met"), "partial": ('<span class="p">◐</span>', "partial"),
               "absent": ('<span class="n">○</span>', "absent"), "unknown": ('<span class="n">?</span>', "unknown"),
               "present": ('<span class="f">●</span>', "present")}
GATE_TEXT = {"pass": "All gates pass", "warn": "A gate needs attention", "fail": "A gate fails: overall score capped at 3.0"}
GATE_PILL = ' <span class="pill gate">gate</span>'


def pillar_tag(r: dict) -> str:
    return f' <span class="tag">({esc(r["pillar"])})</span>' if r["pillar"] else ""


GATE_CLASS = {"pass": "good", "warn": "warn", "fail": "bad"}

CSS = """
:root{
  --bg:#f7f6f2;--surface:#ffffff;--surface-2:#f0eee8;--text:#1d1d1b;--muted:#5f5d57;--border:#dcd9d0;
  --link-bg:#2f5d8a;--accent:#2f5d8a;--accent-soft:#e3ecf5;--good:#2e7d4f;--good-soft:#e2f2e8;--warn:#a86a12;--warn-soft:#fbefd9;--bad:#a63d3d;--bad-soft:#f7e3e3;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --bg:#151618;--surface:#1e2023;--surface-2:#26292d;--text:#e9e7e2;--muted:#a3a19b;--border:#34373c;
  --accent:#8cb7e0;--accent-soft:#1f3245;--good:#7cc79a;--good-soft:#1c3226;--warn:#e2b061;--warn-soft:#3a2e1a;--bad:#e59393;--bad-soft:#3b2222;
}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1080px;margin:0 auto;padding:32px 16px 80px}
h1{font-size:2rem;line-height:1.2;margin:0 0 6px}
h2{font-size:1.4rem;margin:48px 0 12px;padding-top:8px;border-top:1px solid var(--border)}
h3{font-size:1.1rem;margin:24px 0 8px}
p{margin:8px 0}
code{font:13px/1.4 ui-monospace,Consolas,monospace;background:var(--surface-2);padding:1px 5px;border-radius:4px}
.sub{color:var(--muted);margin:0 0 20px}
.tag{font-size:12px;color:var(--muted)}
nav.toc{display:flex;flex-wrap:wrap;gap:6px;margin:16px 0 8px}
a{color:#fff;background:var(--link-bg);text-decoration:none;padding:1px 7px;border-radius:4px}
a:hover{filter:brightness(1.15)}
nav.toc a{font-size:13px;padding:4px 10px;border-radius:999px}
.verdict{background:var(--surface);border:1px solid var(--border);border-left:5px solid var(--accent);border-radius:8px;padding:18px 20px;margin:20px 0}
.verdict strong.big{font-size:1.15rem;display:block;margin-bottom:6px}
.grid{display:grid;gap:12px}
.g3{grid-template-columns:repeat(auto-fit,minmax(220px,1fr))}
.g2{grid-template-columns:repeat(auto-fit,minmax(300px,1fr))}
.card{background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:14px 16px}
.card h3{margin-top:0}
.kpi{font-size:1.8rem;font-weight:650;line-height:1.1}
.kpi-l{color:var(--muted);font-size:13px}
ul,ol{margin:6px 0;padding-left:20px}
li{margin:3px 0}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;margin:10px 0}
table{border-collapse:collapse;width:100%;font-size:14px;background:var(--surface)}
th,td{border:1px solid var(--border);padding:6px 8px;text-align:left;vertical-align:top}
th{background:var(--surface-2);font-weight:600}
td.c,th.c{text-align:center}
.f{color:var(--good);font-weight:700}.p{color:var(--warn);font-weight:700}.n{color:var(--muted)}
.pill{display:inline-block;font-size:12px;padding:2px 8px;border-radius:999px;border:1px solid var(--border);background:var(--surface-2);margin:2px 2px 2px 0}
.pill.gate{border-color:var(--warn);color:var(--warn)}
.pill.high{border-color:var(--bad);color:var(--bad)}.pill.medium{border-color:var(--warn);color:var(--warn)}
.score{display:inline-flex;align-items:center;gap:8px;font-weight:600;white-space:nowrap}
.bar{width:120px;height:8px;background:var(--surface-2);border-radius:4px;overflow:hidden;display:inline-block}
.bar i{display:block;height:100%;background:var(--accent)}
.bar.good i{background:var(--good)}.bar.warn i{background:var(--warn)}.bar.bad i{background:var(--bad)}
.pillar{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:16px 20px;margin:14px 0}
.pillar header{display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;align-items:baseline;border-bottom:1px solid var(--border);padding-bottom:8px;margin-bottom:8px}
.pillar header h3{margin:0;font-size:1.15rem}
.callout{border-radius:8px;padding:10px 14px;margin:10px 0}
.callout.good{background:var(--good-soft)}.callout.warn{background:var(--warn-soft)}.callout.bad{background:var(--bad-soft)}.callout.info{background:var(--accent-soft)}
.flow{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:12px 0}
.flow .step{background:var(--accent-soft);border:1px solid var(--border);border-radius:6px;padding:6px 10px;font-size:13px;font-weight:600}
.flow .step.partial{background:var(--warn-soft)}.flow .step.absent{background:var(--surface-2);color:var(--muted);border-style:dashed}
.flow .arr{color:var(--muted)}
footer{margin-top:48px;color:var(--muted);font-size:13px}
"""


def _bar(score: float) -> str:
    cls = "good" if score >= 4 else "warn" if score >= 3 else "bad"
    return f'<span class="bar {cls}"><i style="width:{score / 5 * 100:.0f}%"></i></span>'


def _score_text(score: float) -> str:
    return f"{score:g}"


def _inv_table(title: str, count: int, head: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return f'<h3>{esc(title)} <span class="pill">0</span></h3><p class="n">None configured.</p>'
    th = "".join(f"<th>{esc(h)}</th>" for h in head)
    tr = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return (f'<h3>{esc(title)} <span class="pill">{count}</span></h3>'
            f'<div class="scroll"><table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>')


def render_inventory(inv: dict) -> str:
    code = lambda x: f"<code>{esc(x)}</code>" if x else ""
    parts = [
        _inv_table("Skills", len(inv["skills"]), ["Name", "Location", "Description"],
                   [[code(x["name"]), code(x["location"]), rich(x["description"])] for x in inv["skills"]]),
        _inv_table("Commands", len(inv["commands"]), ["Name", "Location", "Description"],
                   [[code(x["name"]), code(x["location"]), rich(x["description"])] for x in inv["commands"]]),
        _inv_table("Agent definitions", len(inv["agents"]), ["Name", "Location", "Model", "Description"],
                   [[code(x["name"]), code(x["location"]), esc(x["model"]), rich(x["description"])] for x in inv["agents"]]),
        _inv_table("MCP servers", len(inv["mcp_servers"]), ["Name", "Config file", "Runs as", "Pinned", "Notes"],
                   [[code(x["name"]), code(x["config_file"]), rich(x["runs_as"]), esc(x["pinned"]), rich(x["notes"])]
                    for x in inv["mcp_servers"]]),
        _inv_table("Other tools: hooks, permissions, plugins, CLIs", len(inv["tools"]), ["Name", "Kind", "Source", "Description"],
                   [[code(x["name"]), esc(x["kind"]), code(x["source"]), rich(x["description"])] for x in inv["tools"]]),
    ]
    return "\n".join(parts)


def render_html(a: dict, meta: dict) -> str:
    repo, verdict = a["repo"], a["verdict"]
    facts = [("Commits", f"{repo['commits']:,}" if isinstance(repo["commits"], int) else ""),
             ("First commit", repo["first_commit"]), ("Last commit", repo["last_commit"]),
             ("Default branch", repo["default_branch"]), ("Languages", ", ".join(repo["languages"]))]
    sub = " · ".join(f"{k}: {esc(v)}" for k, v in facts if v)

    kpis = (
        f'<div class="card"><div class="kpi">{_score_text(verdict["overall_score"])} / 5</div>'
        f'<div class="kpi-l">overall harness maturity{" (capped by a failing gate)" if verdict["mean_score"] != verdict["overall_score"] else ""}</div></div>'
        f'<div class="card"><div class="kpi">{esc(verdict["gate_status"].upper())}</div><div class="kpi-l">{esc(GATE_TEXT[verdict["gate_status"]])}</div></div>'
        f'<div class="card"><div class="kpi">{sum(1 for s in a["workflow"]["steps"] if s["status"] == "present")} / {len(a["workflow"]["steps"])}</div>'
        f'<div class="kpi-l">workflow steps fully supported</div></div>'
    )

    rows = "".join(
        f'<tr><td><a href="#p-{p["id"]}">{esc(p["name"])}</a>{GATE_PILL if p["gate"] else ""}</td>'
        f'<td><span class="score">{_score_text(p["score"])}/5 {_bar(p["score"])}</span></td><td>{rich(p["summary"])}</td></tr>'
        for p in a["pillars"])
    matrix = f'<div class="scroll"><table><thead><tr><th>Pillar</th><th>Score</th><th>Summary</th></tr></thead><tbody>{rows}</tbody></table></div>'

    pillar_html = []
    for p in a["pillars"]:
        inds = "".join(
            f'<tr><td class="c" title="{STATUS_ICON[i["status"]][1]}">{STATUS_ICON[i["status"]][0]}</td>'
            f'<td>{rich(i["indicator"])}</td><td>{rich(i["evidence"])}</td></tr>' for i in p["indicators"])
        table = (f'<div class="scroll"><table><thead><tr><th class="c">Status</th><th>Indicator</th><th>Evidence</th></tr></thead>'
                 f'<tbody>{inds}</tbody></table></div>') if inds else ""
        pillar_html.append(
            f'<article class="pillar" id="p-{p["id"]}"><header><h3>{esc(p["name"])}'
            f'{GATE_PILL if p["gate"] else ""}</h3>'
            f'<span class="score">{_score_text(p["score"])}/5 {_bar(p["score"])}</span></header>'
            f'<p>{rich(p["summary"])}</p>{table}</article>')

    steps = '<span class="arr">→</span>'.join(
        f'<span class="step {s["status"]}" title="{esc(s["status"])}">{esc(s["name"])}</span>' for s in a["workflow"]["steps"])
    step_rows = "".join(
        f'<tr><td>{esc(s["name"])}</td><td class="c">{STATUS_ICON[s["status"]][0]}</td><td>{rich(s["evidence"])}</td></tr>'
        for s in a["workflow"]["steps"])

    inventory_html = render_inventory(a["inventory"])
    timeline = "".join(f'<tr><td>{esc(t["when"])}</td><td>{rich(t["milestone"])}</td></tr>' for t in a["timeline"]) \
        or '<tr><td colspan="2" class="n">No dated harness milestones found.</td></tr>'
    li = lambda items: "".join(f"<li>{rich(x)}</li>" for x in items) or '<li class="n">None found.</li>'
    prio = {"high": 0, "medium": 1, "low": 2}
    recs = "".join(
        f'<li><span class="pill {r["priority"]}">{esc(r["priority"])}</span> <b>{rich(r["title"])}</b>'
        f'{pillar_tag(r)}<br>{rich(r["detail"])}</li>'
        for r in sorted(a["recommendations"], key=lambda r: prio[r["priority"]])) or '<li class="n">None.</li>'

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agentic harness assessment: {esc(repo["name"])}</title>
<style>{CSS}</style>
</head>
<body>
<main>
<h1>Agentic harness assessment: {esc(repo["name"])}</h1>
<p class="sub">{sub}</p>
<nav class="toc"><a href="#verdict">Verdict</a><a href="#pillars">Pillars</a><a href="#flow">Workflow</a><a href="#inventory">Inventory</a><a href="#timeline">Timeline</a><a href="#gaps">Strengths, gaps &amp; recommendations</a><a href="#method">Method</a></nav>

<section id="verdict">
<div class="verdict"><strong class="big">{rich(verdict["headline"])}</strong><p>{rich(verdict["summary"])}</p>
<p class="tag">{rich(repo["summary"])}</p></div>
<div class="callout {GATE_CLASS[verdict["gate_status"]]}"><b>Gates (security &amp; governance, agent extensions):</b> {esc(GATE_TEXT[verdict["gate_status"]])}.</div>
<div class="grid g3">{kpis}</div>
</section>

<section id="pillars">
<h2>Pillars</h2>
<p class="tag"><span class="f">●</span> met &nbsp; <span class="p">◐</span> partial &nbsp; <span class="n">○</span> absent &nbsp; <span class="n">?</span> not determinable from the repository</p>
{matrix}
{"".join(pillar_html)}
</section>

<section id="flow">
<h2>Standard workflow</h2>
<p>{rich(a["workflow"]["description"])}</p>
<p class="tag">Solid = supported, tinted = partial, dashed = absent.</p>
<div class="flow">{steps}</div>
<div class="scroll"><table><thead><tr><th>Step</th><th class="c">Status</th><th>Evidence</th></tr></thead><tbody>{step_rows}</tbody></table></div>
</section>

<section id="inventory">
<h2>Configured skills, tools, MCP servers and agents</h2>
<p class="tag">What is committed in the repository. Per-developer configuration outside the repo is not visible here.</p>
{inventory_html}
</section>

<section id="timeline">
<h2>Timeline</h2>
<div class="scroll"><table><thead><tr><th>When</th><th>Milestone</th></tr></thead><tbody>{timeline}</tbody></table></div>
</section>

<section id="gaps">
<h2>Strengths, gaps and recommendations</h2>
<div class="grid g2">
<div class="card"><h3>Strengths</h3><ul>{li(a["strengths"])}</ul></div>
<div class="card"><h3>Gaps</h3><ul>{li(a["gaps"])}</ul></div>
</div>
<div class="callout info"><b>Recommendations</b><ol>{recs}</ol></div>
</section>

<section id="method">
<h2>Method</h2>
<footer>
<p>Generated {esc(meta["generated"])} by headless Claude (<code>claude -p</code>{", model " + esc(meta["model"]) if meta.get("model") else ""}) running the <code>{PLUGIN_NAME}:{SKILL_NAME}</code> skill read-only in the repository: file inspection and read-only <code>git</code> commands, nothing executed from the repository. Indicators that cannot be determined from the repository alone (branch protection, CI timings, flaky tests, issue quality) are marked <b>?</b> rather than guessed. The overall score is the mean of the eight pillar scores, capped at 3.0 while a gate pillar (security &amp; governance, agent extensions) scores 2 or lower. This is an AI-made assessment of a repository snapshot: verify findings before acting on them.</p>
</footer>
</section>
</main>
</body>
</html>
"""


# --------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Assess the agentic harness of a repository with headless Claude.")
    ap.add_argument("path", help="path to the repository (Windows, macOS or Linux; ~ is expanded)")
    ap.add_argument("--out", help="HTML output file (default: harness-assessment-<repo>.html in the current directory)")
    ap.add_argument("--json", dest="json_out", help="also write the assessment as JSON")
    ap.add_argument("--model", help="model alias or id for claude -p (default: your Claude Code default)")
    ap.add_argument("--max-turns", type=int, default=100, help="maximum agentic turns (default 100)")
    ap.add_argument("--timeout", type=int, default=1800, help="timeout in seconds (default 1800)")
    ap.add_argument("--from-json", help="skip Claude: render HTML from a previously saved --json file")
    args = ap.parse_args(argv)

    try:
        repo = normalize_repo_path(args.path)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not is_git_repo(repo):
        print(f"warning: {repo} has no .git directory; git history (timeline, dates) will be missing", file=sys.stderr)

    out = Path(args.out) if args.out else Path(f"harness-assessment-{re.sub(r'[^A-Za-z0-9._-]+', '-', repo.name)}.html")
    if args.from_json:
        raw, info = json.loads(Path(args.from_json).read_text(encoding="utf-8")), {}
    else:
        print(f"Assessing {repo} with claude -p ({args.model or 'default model'}); this can take several minutes...", file=sys.stderr)
        try:
            raw, info = run_assessment(repo, args.model, args.max_turns, args.timeout)
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        if info.get("denials"):
            print(f"note: {len(info['denials'])} tool call(s) were denied by the read-only permission set", file=sys.stderr)

    assessment = normalize(raw)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    meta = {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "model": args.model}
    out.write_text(render_html(assessment, meta), encoding="utf-8")
    cost = f", cost ${info['cost_usd']:.2f}, {info.get('turns')} turns, {info.get('duration_s')}s" if info else ""
    print(f"Wrote {out.resolve()} (overall {assessment['verdict']['overall_score']}/5, gates {assessment['verdict']['gate_status']}{cost})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
