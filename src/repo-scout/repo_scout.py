#!/usr/bin/env python3
"""
Repo scout: get a quick, evidence-based briefing on a repository.

Runs thirteen read-only specialist scouts in parallel, each as its own headless Claude (`claude -p`) inside the repository
you point it at: architecture, tech stack, dependencies and licences, AI usage, tests, maintainability, logging and audit, security,
data isolation, scalability, resilience, database and deployment. Each scout (its instructions live in plugin/agents/*.md) returns only
its own section as structured JSON. The script copies the sections into the briefing as they are, one more call writes
the overview, the risks and the recommendations from them, and the result is rendered as one self-contained HTML file
(and optionally kept as JSON). A scout that fails leaves its section marked "not assessed" instead of losing the run.

Usage:
    python repo_scout.py C:\\Sources\\my-repo
    python repo_scout.py ~/src/my-repo --out my-repo.html --json my-repo.json
    python repo_scout.py ~/src/my-repo --only security,tests      # re-run two scouts, reuse the rest from the last run
    python repo_scout.py ~/src/my-repo --skip ai,ops --jobs 4

Requires the `claude` CLI on the PATH (logged in). No other dependencies.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import scout_diagrams as dg
import scout_endpoints as eps
import scout_export as ex
import scout_issues as si
import scout_facts
import scout_quality
import scout_verify

HERE = Path(__file__).resolve().parent
PLUGIN_DIR = HERE / "plugin"
PLUGIN_NAME = "repo-scout"

FINDING_STATUS = ("good", "partial", "concern", "unknown", "n/a")
SEVERITY = ("high", "medium", "low")
CATEGORIES = ("language", "framework", "runtime", "database", "messaging", "frontend", "testing", "build",
              "infrastructure", "observability", "auth", "other")

_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}
_FINDING = {
    "type": "object",
    "properties": {"aspect": _STR, "status": {"enum": list(FINDING_STATUS)}, "finding": _STR, "evidence": _STR},
    "required": ["aspect", "status", "finding", "evidence"],
}
_FINDINGS = {"type": "array", "items": _FINDING}
_RATED = {
    "type": "object",
    "properties": {"rating": {"type": "number"}, "summary": _STR, "findings": _FINDINGS},
    "required": ["rating", "summary", "findings"],
}
_SECURITY = {
    "type": "object",
    "properties": {**_RATED["properties"], "owasp": _FINDINGS, "data_protection": _FINDINGS},
    "required": ["rating", "summary", "findings", "owasp", "data_protection"],
}
_ISOLATION = {
    "type": "object",
    "properties": {
        "model": _STR, "rating": {"type": "number"}, "summary": _STR, "levels": _FINDINGS,
        "violations": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"title": _STR, "detail": _STR, "severity": {"enum": list(SEVERITY)}, "evidence": _STR},
                      "required": ["title", "detail", "severity"]},
        },
    },
    "required": ["model", "rating", "summary", "levels", "violations"],
}
_DIMENSIONED = {
    "type": "object",
    "properties": {
        **_RATED["properties"],
        "verdict": _STR,
        "dimensions": {
            "type": "array",
            "items": {"type": "object", "properties": {"dimension": _STR, "rating": {"type": "number"}, "summary": _STR},
                      "required": ["dimension", "rating", "summary"]},
        },
    },
    "required": ["rating", "summary", "findings", "verdict", "dimensions"],
}
_RESILIENCE = {
    "type": "object",
    "properties": {
        **_DIMENSIONED["properties"],
        "dependencies": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"dependency": _STR, "on_failure": _STR,
                                     "handled": {"enum": ["handled", "partial", "unhandled", "unknown"]}, "evidence": _STR},
                      "required": ["dependency", "on_failure", "handled"]},
        },
    },
    "required": _DIMENSIONED["required"],
}
COMPONENT_KINDS = ("web-app", "spa", "mobile-app", "desktop-app", "api", "service", "gateway", "worker", "job", "database",
                   "cache", "queue", "blob-storage", "search", "library", "other")
EXT_KINDS = ("identity", "payments", "email-sms", "ai", "storage", "monitoring", "erp-crm", "maps-geo", "messaging", "partner-api",
             "dev-tooling", "other")
DIRECTIONS = ("outbound", "inbound", "both", "unknown")
REL_STYLES = ("sync", "async", "both", "unknown")
TOPO_KINDS = ("environment", "region", "cluster", "node", "service", "container-host", "device", "other")
TOPO_SOURCES = ("code", "live", "both", "unknown")
LICENCE_RISK = ("ok", "low", "medium", "high", "unknown")
LIFECYCLE = ("supported", "ending", "eol", "unknown")
MCP_ROLES = ("server", "client", "both", "unknown")
SCOPES = ("runtime", "dev-time", "unknown")
CAP_KINDS = ("skill", "tool", "function", "agent", "prompt", "other")

_DEPENDENCIES = {
    "type": "object",
    "properties": {
        **_RATED["properties"],
        "ecosystems": {"type": "array", "items": {
            "type": "object",
            "properties": {"ecosystem": _STR, "manifests": _STR, "direct": _STR, "lockfile": _STR},
            "required": ["ecosystem"]}},
        "licences": {"type": "array", "items": {
            "type": "object",
            "properties": {"licence": _STR, "packages": _STR, "risk": {"enum": list(LICENCE_RISK)}, "notes": _STR},
            "required": ["licence", "risk"]}},
        "lifecycle": {"type": "array", "items": {
            "type": "object",
            "properties": {"component": _STR, "version": _STR, "eol": _STR, "status": {"enum": list(LIFECYCLE)}, "evidence": _STR},
            "required": ["component", "status"]}},
    },
    "required": ["rating", "summary", "findings", "ecosystems", "licences", "lifecycle"],
}
_AI = {
    "type": "object",
    "properties": {
        "present": {"type": "boolean"}, "rating": {"type": "number"}, "summary": _STR,
        "integrations": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": _STR, "provider": _STR, "kind": _STR, "models": _STR, "usage": _STR, "location": _STR},
            "required": ["name"]}},
        "mcp": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": _STR, "role": {"enum": list(MCP_ROLES)}, "scope": {"enum": list(SCOPES)}, "transport": _STR,
                           "tools": _STR, "auth": _STR, "location": _STR},
            "required": ["name"]}},
        "capabilities": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": _STR, "kind": {"enum": list(CAP_KINDS)}, "scope": {"enum": list(SCOPES)},
                           "description": _STR, "location": _STR},
            "required": ["name", "kind"]}},
        "findings": _FINDINGS,
    },
    "required": ["present", "summary", "integrations", "mcp", "capabilities", "findings"],
}
TEST_KINDS = ("framework", "runner", "mocking", "assertion", "coverage", "e2e", "load", "mutation", "contract",
              "fixtures", "reporting", "ci", "other")
TEST_LAYERS = ("unit", "integration", "api", "component", "ui", "e2e", "contract", "performance", "security", "snapshot",
               "manual", "other")
_TESTS = {
    "type": "object",
    "properties": {
        **_RATED["properties"],
        "verdict": _STR,
        "suites": {"type": "array", "items": {
            "type": "object",
            "properties": {"layer": {"enum": list(TEST_LAYERS)}, "count": _STR, "framework": _STR, "location": _STR, "notes": _STR},
            "required": ["layer"]}},
        "tooling": {"type": "array", "items": {
            "type": "object",
            "properties": {"name": _STR, "kind": {"enum": list(TEST_KINDS)}, "usage": _STR, "location": _STR},
            "required": ["name", "kind"]}},
        "gaps": {"type": "array", "items": {
            "type": "object",
            "properties": {"area": _STR, "severity": {"enum": list(SEVERITY)}, "detail": _STR, "evidence": _STR},
            "required": ["area", "severity", "detail"]}},
    },
    "required": ["rating", "summary", "verdict", "findings", "suites", "tooling", "gaps"],
}
_MAINTAINABILITY = {
    "type": "object",
    "properties": {
        **_RATED["properties"],
        "verdict": _STR,
        "hotspots": {"type": "array", "items": {
            "type": "object", "properties": {"file": _STR, "reason": _STR, "advice": _STR}, "required": ["file", "reason"]}},
    },
    "required": ["rating", "summary", "verdict", "findings", "hotspots"],
}
AUDITED = ("yes", "partly", "no", "unknown")
_OBSERVABILITY = {
    "type": "object",
    "properties": {
        **_RATED["properties"],
        "verdict": _STR,
        "audit_trace": {"type": "array", "items": {
            "type": "object",
            "properties": {"operation": _STR, "audited": {"enum": list(AUDITED)}, "recorded": _STR, "stored": _STR, "evidence": _STR},
            "required": ["operation", "audited"]}},
    },
    "required": ["rating", "summary", "verdict", "findings", "audit_trace"],
}
SCHEMA = {
    "type": "object",
    "properties": {
        "repo": {
            "type": "object",
            "properties": {
                "name": _STR, "default_branch": _STR, "commits": {"type": "integer"},
                "first_commit": _STR, "last_commit": _STR, "kind": _STR,
            },
            "required": ["name"],
        },
        "overview": {
            "type": "object",
            "properties": {
                "headline": _STR, "purpose": _STR, "users": _STR, "capabilities": _STRS,
                "integrations": {
                    "type": "array",
                    "items": {"type": "object", "properties": {"name": _STR, "description": _STR, "evidence": _STR},
                              "required": ["name"]},
                },
            },
            "required": ["headline", "purpose", "capabilities"],
        },
        "tech_stack": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"category": {"enum": list(CATEGORIES)}, "name": _STR, "version": _STR, "evidence": _STR},
                "required": ["category", "name"],
            },
        },
        "architecture": {
            "type": "object",
            "properties": {
                "style": _STR, "summary": _STR, "flow": _STR, "patterns": _STRS, "findings": _FINDINGS,
                "actors": {
                    "type": "array",
                    "items": {"type": "object", "properties": {"name": _STR, "description": _STR}, "required": ["name"]},
                },
                "internals": {
                    "type": "array",
                    "items": {"type": "object",
                              "properties": {"container": _STR, "name": _STR, "kind": _STR, "responsibility": _STR, "location": _STR},
                              "required": ["container", "name"]},
                },
                "externals": {
                    "type": "array",
                    "items": {"type": "object",
                              "properties": {"name": _STR, "kind": {"enum": list(EXT_KINDS)}, "description": _STR,
                                             "direction": {"enum": list(DIRECTIONS)}, "mechanism": _STR, "auth": _STR,
                                             "used_by": _STR, "evidence": _STR},
                              "required": ["name"]},
                },
                "components": {
                    "type": "array",
                    "items": {"type": "object",
                              "properties": {"name": _STR, "kind": {"enum": list(COMPONENT_KINDS)}, "technology": _STR,
                                             "location": _STR, "responsibility": _STR},
                              "required": ["name", "responsibility"]},
                },
                "relations": {
                    "type": "array",
                    "items": {"type": "object",
                              "properties": {"from": _STR, "to": _STR, "mechanism": _STR, "style": {"enum": list(REL_STYLES)}},
                              "required": ["from", "to"]},
                },
            },
            "required": ["style", "summary", "components"],
        },
        "deployment": {
            "type": "object",
            "properties": {"summary": _STR, "findings": _FINDINGS,
                           "topology": {"type": "array", "items": {
                               "type": "object",
                               "properties": {"name": _STR, "kind": {"enum": list(TOPO_KINDS)}, "technology": _STR, "parent": _STR,
                                              "hosts": _STR, "source": {"enum": list(TOPO_SOURCES)}, "notes": _STR},
                               "required": ["name"]}}},
            "required": ["summary", "findings", "topology"],
        },
        "security": _SECURITY,
        "data_isolation": _ISOLATION,
        "database": {
            "type": "object",
            "properties": {
                "summary": _STR,
                "stores": {
                    "type": "array",
                    "items": {"type": "object",
                              "properties": {"name": _STR, "kind": _STR, "usage": _STR, "access": _STR, "evidence": _STR},
                              "required": ["name", "kind"]},
                },
                "entities": {
                    "type": "array",
                    "items": {"type": "object", "properties": {"name": _STR, "description": _STR, "relations": _STR},
                              "required": ["name"]},
                },
                "findings": _FINDINGS,
            },
            "required": ["summary", "stores", "findings"],
        },
        "scalability": _DIMENSIONED,
        "resilience": _RESILIENCE,
        "dependencies": _DEPENDENCIES,
        "ai": _AI,
        "tests": _TESTS,
        "maintainability": _MAINTAINABILITY,
        "observability": _OBSERVABILITY,
        "stack_findings": _FINDINGS,
        "risks": {
            "type": "array",
            "items": {"type": "object", "properties": {"title": _STR, "detail": _STR, "severity": {"enum": list(SEVERITY)}},
                      "required": ["title", "detail", "severity"]},
        },
        "recommendations": {
            "type": "array",
            "items": {"type": "object", "properties": {"title": _STR, "detail": _STR, "priority": {"enum": list(SEVERITY)}},
                      "required": ["title", "detail", "priority"]},
        },
    },
    "required": ["repo", "overview", "tech_stack", "architecture", "deployment", "security", "data_isolation", "database",
                 "scalability", "resilience", "dependencies", "ai", "tests", "maintainability", "observability", "risks", "recommendations"],
}


# --------------------------------------------------------------------------------------------------
# Input path handling (Windows or macOS/Linux)
# --------------------------------------------------------------------------------------------------

def normalize_repo_path(raw: str) -> Path:
    """Expand ~ and environment variables, strip quotes, resolve; require an existing directory."""
    p = raw.strip().strip('"').strip("'")
    if not p:
        raise ValueError("no path given")
    path = Path(os.path.expandvars(os.path.expanduser(p)))
    if not path.is_dir():
        raise ValueError(f"not a directory: {path}")
    return path.resolve()


# --------------------------------------------------------------------------------------------------
# Running headless Claude
# --------------------------------------------------------------------------------------------------

READ_ONLY_TOOLS = [
    "Read", "Glob", "Grep",
    "Bash(git log:*)", "Bash(git ls-files:*)", "Bash(git shortlog:*)", "Bash(git branch:*)",
    "Bash(git remote:*)", "Bash(git rev-list:*)", "Bash(git show:*)", "Bash(git rev-parse:*)",
    "Bash(git config --get:*)", "Bash(git describe:*)",
]
# The plugin's specialist subagents (plugin/agents/*.md) carry their own read-only tool lists.
DISALLOWED_TOOLS = ["Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch"]

# Optional deep dives for ALL specialists: read-only queries to the repository's forge (GitHub, GitLab), to Azure
# (management plane only) and to Helm, with the user's logged-in CLIs. Prefix rules only list read verbs; a deny rule
# always wins over an allow rule. Data-plane access (reading rows, blobs, secrets, logs) is never allowed.
_AZ_SERVICES = [
    "group", "resource", "deployment group", "deployment sub", "lock", "policy assignment", "role assignment",
    "aks", "aks nodepool", "containerapp", "containerapp env", "containerapp revision", "containerapp replica",
    "webapp", "functionapp", "appservice plan", "acr", "vm", "vmss", "redis", "keyvault",
    "sql server", "sql db", "sql server firewall-rule", "postgres flexible-server", "postgres flexible-server firewall-rule",
    "mysql flexible-server", "mysql flexible-server firewall-rule",
    "cosmosdb", "cosmosdb sql database", "cosmosdb sql container", "cosmosdb sql role assignment",
    "cosmosdb sql role definition",
    "storage account", "storage account blob-service-properties", "storage account management-policy",
    "storage container-rm", "backup vault",
    "servicebus namespace", "servicebus queue", "servicebus topic", "eventgrid topic", "eventgrid system-topic",
    "eventhubs namespace", "eventhubs eventhub",
    "monitor autoscale", "monitor log-analytics workspace", "monitor metrics alert", "monitor scheduled-query", "monitor action-group",
    "monitor diagnostic-settings", "monitor app-insights component", "monitor app-insights web-test",
    "network vnet", "network nsg", "network public-ip", "network private-endpoint", "network application-gateway",
    "network front-door", "afd profile", "dns zone",
    "security pricing", "security assessment", "security alert",
    "cognitiveservices account", "cognitiveservices account deployment", "ml workspace", "search service",
]
_AZ_ARM_GET = "https://management.azure.com/"
CLI_READ_PREFIXES = (
    ["gh auth status", "gh repo view", "gh run list", "gh run view", "gh workflow list", "gh workflow view",
     "gh release list", "gh release view", "gh pr list", "gh pr view", "gh ruleset list", "gh ruleset view", "gh api repos/",
     "glab auth status", "glab repo view", "glab ci list", "glab ci status", "glab mr list", "glab mr view",
     "glab release list", "glab api projects/",
     "az account show", "az graph query", "az monitor metrics list", "az monitor metrics list-definitions",
     f"az rest --method get --url {_AZ_ARM_GET}", f"az rest --method GET --url {_AZ_ARM_GET}",
     "helm list", "helm history"]
    + [f"az {s} {verb}" for s in _AZ_SERVICES for verb in ("show", "list")]
)
CLI_READ_TOOLS = [f"Bash({p}:*)" for p in CLI_READ_PREFIXES]
_API_WRITE_FLAGS = ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input")
CLI_DENY_PREFIXES = (
    # credentials and tokens
    ["gh auth token", "gh auth login", "gh auth refresh", "gh secret", "gh variable", "glab variable", "glab auth login",
     "glab config", "az login", "az logout", "az account get-access-token", "az ad", "az aks get-credentials",
     "helm get", "helm install", "helm upgrade", "helm uninstall", "helm rollback",
     # secrets and keys in Azure
     "az keyvault secret", "az keyvault key", "az keyvault certificate", "az webapp config appsettings",
     "az webapp config connection-string", "az functionapp config appsettings", "az functionapp keys",
     "az containerapp secret", "az storage account keys", "az storage account show-connection-string",
     "az storage account generate-sas", "az storage container generate-sas", "az cosmosdb keys", "az cosmosdb list-keys",
     "az cosmosdb list-connection-strings", "az servicebus namespace authorization-rule", "az redis list-keys",
     "az acr credential", "az cognitiveservices account keys", "az search admin-key", "az search query-key",
     "az webapp deployment list-publishing-credentials",
     "az webapp deployment list-publishing-profiles",
     # data plane and logs: customer data and personal data
     "az storage blob", "az storage container list", "az storage container show", "az storage file", "az storage table",
     "az storage queue", "az storage share", "az storage entity", "az storage message",
     "az monitor log-analytics query", "az monitor log-analytics workspace get-shared-keys", "az monitor app-insights query", "az monitor activity-log"]
)
CLI_DENY = (
    [f"Bash({p}:*)" for p in CLI_DENY_PREFIXES]
    # best effort wildcard rules: write flags on API calls, secret-returning verbs and endpoints
    + [f"Bash({tool} api * {flag} *)" for tool in ("gh", "glab") for flag in _API_WRITE_FLAGS]
    + [f"Bash(az * {verb})" for verb in ("list-keys", "list-secrets", "list-connection-strings", "list-credentials")]
    + [f"Bash(az * {verb} *)" for verb in ("list-keys", "list-secrets", "list-connection-strings", "list-credentials")]
    + [f"Bash(az rest * {frag}*)" for frag in ("listKeys", "listSecrets", "vault.azure.net", "--resource")]
    + ["Bash(gh api repos/*/secret-scanning*)", "Bash(gh api repos/*/actions/variables*)",
       "Bash(glab api projects/*/variables*)", "Bash(glab api projects/*/runners*)"]
)
CLI_NAMES = ("gh", "glab", "az", "helm")


# Each scout: (agent file, the briefing fields it returns). The synthesis call returns SYNTH_FIELDS.
SCOUTS = {
    "architecture": ("architecture-scout", ("architecture",)),
    "techstack": ("techstack-scout", ("tech_stack", "stack_findings")),
    "dependency": ("dependency-scout", ("dependencies",)),
    "ai": ("ai-scout", ("ai",)),
    "test": ("test-scout", ("tests",)),
    "maintainability": ("maintainability-scout", ("maintainability",)),
    "observability": ("observability-scout", ("observability",)),
    "security": ("security-scout", ("security",)),
    "isolation": ("isolation-scout", ("data_isolation",)),
    "scalability": ("scalability-scout", ("scalability",)),
    "resilience": ("resilience-scout", ("resilience",)),
    "data": ("data-scout", ("database",)),
    "ops": ("ops-scout", ("deployment",)),
}
SYNTH_FIELDS = ("repo", "overview", "risks", "recommendations")
BUILTIN_TOOLS = "Read,Glob,Grep,Bash"  # nothing else is available to a scout: no Agent, no scheduling, no editing


def section_schema(fields: tuple[str, ...]) -> dict:
    return {"type": "object", "properties": {f: SCHEMA["properties"][f] for f in fields},
            "required": [f for f in fields if f in SCHEMA["required"]]}


def load_agent(name: str) -> tuple[list[str], str]:
    """The tool list from the front matter and the instructions of a scout in plugin/agents."""
    text = (PLUGIN_DIR / "agents" / f"{name}.md").read_text(encoding="utf-8")
    _, front, body = text.split("---", 2)
    line = next(l for l in front.splitlines() if l.startswith("tools:"))
    return [x.strip() for x in line[len("tools:"):].split(", ") if x.strip()], body.strip()


def allowed_tools(tools: list[str], cli: bool) -> list[str]:
    return [x for x in tools if cli or x not in CLI_READ_TOOLS]


def claude_command(exe: str, schema: dict, allowed: list[str], model: str | None, max_turns: int,
                   resume: str | None = None) -> list[str]:
    cmd = [
        exe, "-p",
        # Do not load the scouted repository's own settings: its hooks would otherwise run on this machine.
        "--setting-sources", "user",
        "--strict-mcp-config",          # no MCP servers: a scout only needs files and read-only commands
        "--tools", BUILTIN_TOOLS,
        "--allowedTools", *allowed,
        "--disallowedTools", *DISALLOWED_TOOLS, *CLI_DENY,
        "--output-format", "json",
        "--json-schema", json.dumps(schema),
        "--max-turns", str(max_turns),
    ]
    if resume:
        cmd += ["--resume", resume]
    if model:
        cmd += ["--model", model]
    return cmd


RESUME_PROMPT = (
    "You have finished your investigation. Return the complete result now as the structured result, using everything you "
    "found. Do not start further investigations; an area with little evidence should say so (status unknown) instead of "
    "being left out."
)


def run_claude(label: str, prompt: str, schema: dict, allowed: list[str], repo: Path, model: str | None, max_turns: int,
               timeout: int, dump_dir: Path | None = None) -> tuple[dict, dict]:
    """One headless Claude run that must end in a structured result. Returns (data, info); raises RuntimeError.
    If the work finishes but the result is missing, the session is resumed to ask for it instead of starting over."""
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("`claude` CLI not found on PATH")
    spent, session_id, out = 0.0, None, {}
    for attempt in (1, 2):
        resuming = attempt == 2 and bool(session_id)
        try:
            res = subprocess.run(
                claude_command(exe, schema, allowed, model, 12 if resuming else max_turns, session_id if resuming else None),
                input=RESUME_PROMPT if resuming else prompt, capture_output=True, text=True, encoding="utf-8",
                cwd=str(repo), timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{label}: timed out after {timeout}s")
        if res.returncode != 0 and not res.stdout.strip():
            raise RuntimeError(f"{label}: claude -p failed (exit {res.returncode}): {res.stderr.strip()[:300]}")
        if dump_dir:
            dump_dir.mkdir(parents=True, exist_ok=True)
            (dump_dir / f"{label}.attempt{attempt}.json").write_text(res.stdout, encoding="utf-8")
        try:
            out = json.loads(res.stdout)
        except json.JSONDecodeError:
            raise RuntimeError(f"{label}: claude -p returned no JSON: {(res.stdout or res.stderr).strip()[:300]}")
        spent += out.get("total_cost_usd") or 0.0
        session_id = out.get("session_id") or session_id
        missing = not isinstance(out.get("structured_output"), dict) and _extract_json(str(out.get("result") or "")) is None
        if attempt == 1 and (out.get("subtype") == "error_max_structured_output_retries" or (missing and not out.get("is_error"))):
            continue
        break
    if out.get("is_error"):
        detail = out.get("result") or "; ".join(str(e) for e in out.get("errors") or []) or "no message"
        raise RuntimeError(f"{label}: claude -p error ({out.get('subtype')}, {out.get('num_turns')} turns): {str(detail)[:300]}")
    data = out.get("structured_output")
    if not isinstance(data, dict):
        data = _extract_json(str(out.get("result") or ""))
    if not isinstance(data, dict):
        raise RuntimeError(f"{label}: no result ({out.get('subtype')}, {out.get('num_turns')} turns): {str(out.get('result'))[:300]}")
    info = {"cost_usd": spent, "turns": out.get("num_turns"), "duration_s": round((out.get("duration_ms") or 0) / 1000),
            "denials": len(out.get("permission_denials") or [])}
    return data, info


def _strip_credentials(url: str) -> str:
    return re.sub(r"(?<=://)[^/@\s]+@", "", url)


def orient(repo: Path, scope: str = "") -> str:
    """Cheap, deterministic orientation for the scouts: nothing here needs a model."""
    def git(*args: str) -> str:
        try:
            r = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            return r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""
    lines = [f"Repository: {repo}" + (f"; scope: {scope}" if scope else "")]
    if git("rev-parse", "--is-inside-work-tree") == "true":
        first = git("log", "--max-parents=0", "--format=%as").splitlines()
        lines += [f"Commits: {git('rev-list', '--count', 'HEAD')}; first {first[-1] if first else '?'}, last {git('log', '-1', '--format=%as')}",
                  f"Branch: {git('rev-parse', '--abbrev-ref', 'HEAD')}; remote: {_strip_credentials(git('remote', 'get-url', 'origin')) or 'none'}"]
        exts: dict[str, int] = {}
        for f in git("ls-files").splitlines():
            ext = Path(f).suffix.lower() or Path(f).name
            exts[ext] = exts.get(ext, 0) + 1
        lines.append("Tracked files by extension: " + ", ".join(f"{k} {v}" for k, v in sorted(exts.items(), key=lambda kv: -kv[1])[:12]))
    else:
        lines.append("Not a git repository: history is not available.")
    try:
        names = sorted(p.name + ("/" if p.is_dir() else "") for p in repo.iterdir() if p.name not in (".git", "node_modules"))
        lines.append("Top level: " + ", ".join(names[:80]))
    except OSError:
        pass
    return "\n".join(lines)


def scout_prompt(body: str, repo: Path, orientation: str, cli_line: str, facts_text: str = "", scope: str = "") -> str:
    where = (f"Scout ONLY the folder `{scope}` of the repository at {repo}; your working directory is that folder. Judge that part of the "
             f"repository. Shared files outside it (a parent Directory.Build.props, shared libraries) may be read when this part depends on "
             f"them, and you then say so." if scope else f"Scout the repository at {repo}, your working directory.")
    facts = ("\nFACTS gathered by the harness with deterministic scans (exact: do not repeat these scans, interpret and verify them). "
             "The secret scan lists files and kinds only: classify each listed file by reading it WITHOUT printing the value (a real credential, "
             f"an ingestion-only or public key, a test dummy or a placeholder).\n{facts_text}\n" if facts_text else "")
    return (f"{body}\n\n---\nTASK\n{where} Orientation gathered by the harness:\n"
            f"{orientation}{facts}\nToday's date: {dt.date.today().isoformat()}.\n{cli_line}\n"
            "Your instructions above describe a plain-text report with headed lists of lines. Return the same content as the "
            "structured result instead: each heading becomes the matching field and each line one object of the matching array. "
            "Cover only your own area. Finish by returning the structured result.")


def condense(value, limit: int = 220):
    """Shorten long strings so the specialists' sections fit comfortably into the synthesis prompt."""
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit - 1] + "…"
    if isinstance(value, list):
        return [condense(v, limit) for v in value]
    if isinstance(value, dict):
        return {k: condense(v, limit) for k, v in value.items()}
    return value


def plan_runs(only: set[str], skip: set[str], reuse: bool, existing: set[str]) -> tuple[list[str], list[str]]:
    """Which scouts to run and which to take from earlier runs. `only` always runs, and implies reusing the others."""
    names = [n for n in SCOUTS if (not only or n in only) and n not in skip]
    if reuse or only:
        names = [n for n in names if n in only or n not in existing]
    reused = [n for n in SCOUTS if n not in names and n in existing]
    return names, reused


def merge_parts(parts: dict[str, dict], synth: dict) -> tuple[dict, list[str]]:
    """The briefing is the scouts' sections as they are plus the synthesis fields; returns (briefing, not assessed)."""
    merged: dict = {}
    failed = []
    for name, (_, fields) in SCOUTS.items():
        part = parts.get(name)
        if not isinstance(part, dict):
            failed.append(name)
            continue
        for f in fields:
            if f in part:
                merged[f] = part[f]
    for f in SYNTH_FIELDS:
        if f in synth:
            merged[f] = synth[f]
    return merged, failed


def resolve_scope(repo: Path, scope: str) -> tuple[Path, str]:
    """A folder inside the repository to scout instead of the whole tree (one deployable unit of a monorepo)."""
    if not scope.strip():
        return repo, ""
    sub = (repo / scope.strip().strip('"').strip("'")).resolve()
    try:
        rel = sub.relative_to(repo)
    except ValueError:
        raise ValueError(f"--scope must be a folder inside the repository: {sub}")
    if not sub.is_dir():
        raise ValueError(f"--scope is not a folder: {sub}")
    return sub, str(rel).replace("\\", "/")


def facts_text_for(name: str, facts: dict) -> str:
    """The facts a scout gets. Everybody gets the base facts; the maintainability and observability scouts get their own measurements,
    the isolation scout also gets the endpoint inventory and the places that can bypass tenant scoping."""
    if name == "maintainability":
        return scout_facts.format_facts(facts, limit=15000, only=("languages_by_file_count", "tests", "git_activity", "maintainability"))
    if name == "observability":
        return scout_facts.format_facts(facts, limit=12000, only=("languages_by_file_count", "git_activity", "observability"))
    if name == "isolation":
        return scout_facts.format_facts(facts, limit=14000, exclude=("maintainability", "observability"))
    return scout_facts.format_facts(facts, exclude=("maintainability", "observability", "endpoints", "data_access"))


def plan_all(only: set[str], skip: set[str], reuse: bool, existing: set[str], separation_cached: bool, audit: bool) -> tuple[list[str], list[str], bool, bool]:
    """(scouts to run, scouts taken from earlier runs, run the separation audit, load the earlier audit). `separation` is a stage of its own."""
    scout_only, scout_skip = only - {"separation"}, skip - {"separation"}
    if only and not scout_only:
        names, reused = [], [n for n in SCOUTS if n in existing and n not in scout_skip]
    else:
        names, reused = plan_runs(scout_only, scout_skip, reuse, existing)
    run_sep = audit and "separation" not in skip and (not only or "separation" in only) and not (reuse and separation_cached)
    return names, reused, run_sep, audit and separation_cached and not run_sep


def separation_context(parts: dict) -> str:
    """What the isolation scout found about the tenancy model, for the auditors to verify and reuse."""
    iso = (parts.get("isolation") or {}).get("data_isolation") or {}
    lines = [f"Tenancy model found by the isolation scout (verify it where an endpoint depends on it): {iso.get('model') or 'not available'}"]
    for level in iso.get("levels") or []:
        if isinstance(level, dict):
            lines.append(f"- {level.get('aspect')}: {level.get('status')}: {str(level.get('finding'))[:170]}")
    return "\n".join(lines)[:2800]


def separation_prompt(instructions: str, root: Path, orientation: str, scope: str, context: str, bypass: list[dict], batch: list[dict], number: int, total: int) -> str:
    rows = [{**{k: e[k] for k in ("id", "method", "route", "file", "line", "name", "class", "base", "framework")},
             "declared": "anonymous" if e["anonymous"] else "authorize" if e["authorize"] else "nothing declared on the endpoint",
             "markers": e["markers"], "webhook": e["webhook"], "note": e["notes"]} for e in batch]
    where = f"Audit ONLY endpoints of the folder `{scope}`; your working directory is that folder." if scope else f"The repository is at {root}, your working directory."
    return (f"{instructions}\n\n---\nTASK (batch {number} of {total})\n{where} Orientation:\n{orientation}\nToday's date: {dt.date.today().isoformat()}.\n\n"
            f"{context}\n\nPLACES THAT CAN BYPASS TENANT SCOPING (found by the harness, check the ones your endpoints reach):\n"
            f"{json.dumps(bypass[:60], separators=(',', ':'))}\n\nENDPOINTS TO AUDIT ({len(rows)}), one result for EACH id:\n"
            f"{json.dumps(rows, ensure_ascii=False, separators=(',', ':'))}\n")


def slim_separation(sep: dict) -> dict:
    """The audit as the synthesis needs it: the counts and every endpoint that is not fine, not the hundreds that are."""
    bad = [{"id": e.get("id"), "endpoint": f"{e.get('method')} {e.get('route')}", "verdict": e.get("verdict"), "severity": e.get("severity"), "why": e.get("summary"), "evidence": e.get("evidence")}
           for e in sep.get("endpoints", []) if e.get("verdict") in ("violation", "risk")][:50]
    return {"summary": sep.get("summary"), "coverage": sep.get("coverage"), "endpoints_in_violation_or_at_risk": bad, "code": (sep.get("code") or [])[:30]}


def with_separation(sections: dict, sep: dict | None) -> dict:
    return {**sections, "separation": slim_separation(sep)} if sep else sections


def run_separation(root: Path, scope: str, inventory: dict, context: str, orientation: str, model: str | None, max_turns: int, timeout: int, jobs: int,
                   batch_size: int, max_endpoints: int, dump_dir: Path | None, say) -> tuple[dict, dict]:
    """Audit every endpoint of the inventory for data separation, in parallel batches of about `batch_size`, and merge the verdicts with
    what the harness knows about each endpoint. An endpoint that was not audited is `unknown`, never `ok`."""
    started = time.time()
    all_eps = inventory["endpoints"]
    batches = eps.batches(all_eps[:max_endpoints], batch_size, max_endpoints)
    instructions = (PLUGIN_DIR / "separation.md").read_text(encoding="utf-8")
    results: dict[str, dict] = {}
    code: list[dict] = []
    failed: dict[int, str] = {}
    spent = {"cost_usd": 0.0, "turns": 0}

    def one(k: int) -> None:
        batch = batches[k]
        prompt = separation_prompt(instructions, root, orientation, scope, context, inventory["bypass_sites"], batch, k + 1, len(batches))
        try:
            data, info = run_claude(f"separation-{k + 1}", prompt, _SEP_BATCH, READ_ONLY_TOOLS, root, model, max(60, max_turns), timeout, dump_dir)
            for x in data.get("endpoints") or []:
                if isinstance(x, dict) and x.get("id"):
                    results[str(x["id"])] = x
            code.extend(c for c in data.get("code") or [] if isinstance(c, dict))
            spent["cost_usd"] += info["cost_usd"]
            spent["turns"] += info["turns"] or 0
            say(f"  separation {k + 1:>2}/{len(batches)} done  {info['duration_s']:>4}s  ${info['cost_usd']:.2f}  {len(batch)} endpoints")
        except Exception as e:
            failed[k] = str(e)
            say(f"  separation {k + 1:>2}/{len(batches)} FAILED {str(e)[:160]}")

    with cf.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(one, range(len(batches))))
    in_failed = {e["id"]: failed[k] for k, b in enumerate(batches) if k in failed for e in b}
    covered = {e["id"] for b in batches for e in b}
    rows = []
    for e in all_eps:
        row = {f: e.get(f) for f in ("id", "method", "route", "file", "line", "name", "framework", "authorize", "anonymous", "markers", "webhook", "notes")}
        r = results.get(e["id"])
        if r:
            row.update({f: r.get(f, "") for f in ("verdict", "severity", "authentication", "authorization", "tenant_source", "object_check", "data_scope", "user_level", "summary", "evidence")})
            row["audited"] = True
        else:
            row.update({"verdict": "unknown", "audited": False, "summary": (f"Not audited: {in_failed[e['id']][:200]}" if e["id"] in in_failed else
                                                                              f"Not audited: over the limit of {max_endpoints} endpoints" if e["id"] not in covered else
                                                                              "The auditor returned no verdict for this endpoint")})
        rows.append(row)
    n = {v: sum(1 for r in rows if r["verdict"] == v and r["audited"]) for v in VERDICTS}
    audited = sum(1 for r in rows if r["audited"])
    summary = (f"{audited} of {len(rows)} endpoints audited: {n['ok']} separated, {n['public']} public by design, {n['risk']} at risk, {n['violation']} in violation"
               f", {len(rows) - audited + n['unknown']} not determined.")
    cov = {"found": len(rows), "audited": audited, "batches": len(batches), "failed_batches": len(failed), "over_limit": max(0, len(all_eps) - max_endpoints)}
    spent["duration_s"] = round(time.time() - started)
    return {"summary": summary, "coverage": cov, "endpoints": rows, "code": code}, spent


def run_all(repo: Path, model: str | None, max_turns: int, timeout: int, jobs: int, cli: bool, only: set[str], skip: set[str],
            reuse: bool, parts_dir: Path, dump_dir: Path | None, scope: str = "", audit: bool = True, endpoint_batch: int = 25,
            max_endpoints: int = 600) -> tuple[dict, dict]:
    """Run the scouts in parallel, then the synthesis. Returns (briefing, info). `scope` is a folder inside the repository."""
    root, scope = resolve_scope(repo, scope)
    parts_dir.mkdir(parents=True, exist_ok=True)
    existing = {n for n in SCOUTS if (parts_dir / f"{n}.json").is_file()}
    sep_file = parts_dir / "separation.json"
    to_run, reused, run_sep, load_sep = plan_all(only, skip, reuse, existing, sep_file.is_file(), audit)
    parts = {n: json.loads((parts_dir / f"{n}.json").read_text(encoding="utf-8")) for n in reused}
    orientation = orient(root, scope) if not scope else orient(root, scope)
    print("Gathering facts (secret scan, tests, dependencies, delivery)...", file=sys.stderr)
    facts = scout_facts.gather(root)
    (parts_dir / "_facts.json").write_text(json.dumps(facts, indent=2, ensure_ascii=False), encoding="utf-8")
    available = [n for n in CLI_NAMES if shutil.which(n)] if cli else []
    cli_line = (f"Available CLIs for read-only deep dives: {', '.join(available) or 'none installed'}." if cli
                else "CLI deep dives are disabled: do not use gh, glab, az or helm.")
    lock = threading.Lock()
    costs: dict[str, dict] = {}
    errors: dict[str, str] = {}

    def say(msg: str) -> None:
        with lock:
            print(msg, file=sys.stderr, flush=True)

    def one(name: str) -> None:
        agent, fields = SCOUTS[name]
        try:
            tools, body = load_agent(agent)
            data, info = run_claude(name, scout_prompt(body, root, orientation, cli_line, facts_text_for(name, facts), scope), section_schema(fields),
                                    allowed_tools(tools, cli), root, model, max_turns, timeout, dump_dir)
            parts[name] = data
            (parts_dir / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            costs[name] = info
            say(f"  {name:<12} done  {info['duration_s']:>4}s  ${info['cost_usd']:.2f}  {info['turns']} turns" +
                (f"  ({info['denials']} denied)" if info["denials"] else ""))
        except Exception as e:  # a failing scout must not take the run down
            errors[name] = str(e)
            say(f"  {name:<12} FAILED {str(e)[:200]}")

    if reused:
        print(f"Reusing earlier results for: {', '.join(reused)}", file=sys.stderr)
    print(f"Running {len(to_run)} scouts ({jobs} at a time)...", file=sys.stderr)
    with cf.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(one, to_run))

    sep = None
    if run_sep:
        inventory = facts["_endpoint_inventory"]
        if inventory["endpoints"]:
            n_batches = len(eps.batches(inventory["endpoints"][:max_endpoints], endpoint_batch, max_endpoints))
            print(f"Auditing the data separation of {min(len(inventory['endpoints']), max_endpoints)} of {len(inventory['endpoints'])} endpoints "
                  f"in {n_batches} batches ({jobs} at a time)...", file=sys.stderr)
            sep, sinfo = run_separation(root, scope, inventory, separation_context(parts), orientation, model, max_turns, timeout, jobs, endpoint_batch, max_endpoints, dump_dir, say)
            sep_file.write_text(json.dumps(sep, indent=2, ensure_ascii=False), encoding="utf-8")
            costs["separation"] = {**sinfo, "denials": 0}
            say(f"  separation   done  {sinfo['duration_s']:>4}s  ${sinfo['cost_usd']:.2f}  {sep['coverage']['audited']} of {sep['coverage']['found']} endpoints audited")
        else:
            print("No endpoints found: the data separation audit is skipped.", file=sys.stderr)
    elif load_sep:
        sep = json.loads(sep_file.read_text(encoding="utf-8"))
        print("Reusing the earlier data separation audit.", file=sys.stderr)

    _, failed = merge_parts(parts, {})
    synth: dict = {}
    if len(failed) < len(SCOUTS):
        print("Synthesising overview, risks and recommendations...", file=sys.stderr)
        tools = [x for x in READ_ONLY_TOOLS]
        prompt = ((PLUGIN_DIR / "synthesis.md").read_text(encoding="utf-8")
                  + f"\n\n---\nORIENTATION\n{orientation}\nToday's date: {dt.date.today().isoformat()}.\n\n"
                  + "NOT ASSESSED (specialist failed or was skipped): " + (", ".join(failed) or "none") + "\n\n"
                  + "SPECIALIST SECTIONS (JSON)\n" + json.dumps(condense(with_separation(merge_parts(parts, {})[0], sep)), ensure_ascii=False, separators=(",", ":")))
        try:
            synth, info = run_claude("synthesis", prompt, section_schema(SYNTH_FIELDS), tools, root, model, 40, min(timeout, 900), dump_dir)
            costs["synthesis"] = info
            say(f"  {'synthesis':<12} done  {info['duration_s']:>4}s  ${info['cost_usd']:.2f}  {info['turns']} turns")
        except RuntimeError as e:
            errors["synthesis"] = str(e)
            say(f"  synthesis    FAILED {str(e)[:200]}")
    merged, failed = merge_parts(parts, synth)
    if sep:
        merged["separation"] = sep
    merged.setdefault("maintainability", {})["measured"] = facts["maintainability"]
    merged.setdefault("observability", {})["measured"] = facts["observability"]   # measured by the harness, shown next to the scout's judgement
    # every file path a finding cites is looked up in the repository (evidence that does not exist is flagged in the report)
    merged["evidence_check"] = scout_quality.validate_evidence(merged, scout_facts.tracked_files(repo), [root, repo])
    info = {"cost_usd": sum(c["cost_usd"] for c in costs.values()), "costs": costs, "errors": errors,
            "failed": failed + (["synthesis"] if "synthesis" in errors else []) + (["separation"] if sep and sep["coverage"]["found"] and not sep["coverage"]["audited"] else []),
            "ran": to_run, "reused": reused}
    return merged, info


def _extract_json(text: str):
    start = text.find("{")
    if start < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text[start:])[0]
    except json.JSONDecodeError:
        return None


# --------------------------------------------------------------------------------------------------
# Normalising the briefing (the model output is data: never trust its shape)
# --------------------------------------------------------------------------------------------------

def _s(v) -> str:
    return "" if v is None else str(v)


def _list(v) -> list:
    return v if isinstance(v, list) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _rating(v) -> float | None:
    try:
        return max(1.0, min(5.0, float(v)))
    except (TypeError, ValueError):
        return None


def _pick(v, allowed: tuple, default: str) -> str:
    return v if v in allowed else default


def _rows(v, fields: tuple[str, ...], required: str = "name") -> list[dict]:
    """List of dicts with the given string fields; rows without the required field are dropped."""
    return [{f: _s(x.get(f)) for f in fields} for x in _list(v) if isinstance(x, dict) and _s(x.get(required))]


ACRONYMS = {"OWASP", "HTTPS", "CORS", "CSRF", "SSRF", "GDPR", "RBAC", "OIDC", "OAUTH", "SAML", "CICD"}


def _aspect(text: str) -> str:
    """A scout sometimes names a layer in capitals (DATABASE, JOBS AND MESSAGING): show it as a normal label. API, TLS and the like stay."""
    t = text.strip()
    return t.capitalize() if t.isupper() and len(t) >= 4 and t not in ACRONYMS else t


def _findings(v) -> list[dict]:
    return [{"aspect": _aspect(_s(x.get("aspect"))), "status": _pick(x.get("status"), FINDING_STATUS, "unknown"),
             "finding": _s(x.get("finding")), "evidence": _s(x.get("evidence")),
             "check": _pick(x.get("check"), ("ok", "partial", "missing", "live", "doc", "none"), ""), "missing": _s(x.get("missing"))}
            for x in _list(v) if isinstance(x, dict) and (_s(x.get("aspect")) or _s(x.get("finding")))]


def _rated(v) -> dict:
    v = _dict(v)
    return {"rating": _rating(v.get("rating")), "summary": _s(v.get("summary")) or "Not assessed.",
            "findings": _findings(v.get("findings"))}


def _security(v) -> dict:
    out = _rated(v)
    out["owasp"] = _findings(_dict(v).get("owasp"))
    out["data_protection"] = _findings(_dict(v).get("data_protection"))
    return out


def _dimensioned(v) -> dict:
    out = _rated(v)
    out["verdict"] = _s(_dict(v).get("verdict"))
    out["dimensions"] = [{"dimension": _s(x.get("dimension")), "rating": _rating(x.get("rating")), "summary": _s(x.get("summary"))}
                         for x in _list(_dict(v).get("dimensions")) if isinstance(x, dict) and _s(x.get("dimension"))]
    return out


HANDLED = ("handled", "partial", "unhandled", "unknown")


def _resilience(v) -> dict:
    out = _dimensioned(v)
    out["dependencies"] = [{"dependency": _s(x.get("dependency")), "on_failure": _s(x.get("on_failure")),
                            "handled": _pick(x.get("handled"), HANDLED, "unknown"), "evidence": _s(x.get("evidence"))}
                           for x in _list(_dict(v).get("dependencies")) if isinstance(x, dict) and _s(x.get("dependency"))]
    return out


def _dependencies(v) -> dict:
    v = _dict(v)
    out = _rated(v)
    out["ecosystems"] = _rows(v.get("ecosystems"), ("ecosystem", "manifests", "direct", "lockfile"), "ecosystem")
    out["licences"] = [{"licence": _s(x.get("licence")), "packages": _s(x.get("packages")),
                        "risk": _pick(x.get("risk"), LICENCE_RISK, "unknown"), "notes": _s(x.get("notes"))}
                       for x in _list(v.get("licences")) if isinstance(x, dict) and _s(x.get("licence"))]
    out["lifecycle"] = [{"component": _s(x.get("component")), "version": _s(x.get("version")), "eol": _s(x.get("eol")),
                         "status": _pick(x.get("status"), LIFECYCLE, "unknown"), "evidence": _s(x.get("evidence"))}
                        for x in _list(v.get("lifecycle")) if isinstance(x, dict) and _s(x.get("component"))]
    return out


def _ai(v) -> dict:
    v = _dict(v)
    out = {"rating": _rating(v.get("rating")), "summary": _s(v.get("summary")) or "Not assessed.",
           "findings": _findings(v.get("findings"))}
    out["integrations"] = _rows(v.get("integrations"), ("name", "provider", "kind", "models", "usage", "location"))
    out["mcp"] = [{**{f: _s(x.get(f)) for f in ("name", "transport", "tools", "auth", "location")},
                   "role": _pick(x.get("role"), MCP_ROLES, "unknown"), "scope": _pick(x.get("scope"), SCOPES, "unknown")}
                  for x in _list(v.get("mcp")) if isinstance(x, dict) and _s(x.get("name"))]
    out["capabilities"] = [{**{f: _s(x.get(f)) for f in ("name", "description", "location")},
                            "kind": _pick(x.get("kind"), CAP_KINDS, "other"), "scope": _pick(x.get("scope"), SCOPES, "unknown")}
                           for x in _list(v.get("capabilities")) if isinstance(x, dict) and _s(x.get("name"))]
    out["present"] = v.get("present") is True  # the product itself uses AI at runtime
    return out


def _tests(v) -> dict:
    v = _dict(v)
    out = _rated(v)
    out["verdict"] = _s(v.get("verdict"))
    out["suites"] = [{"layer": _pick(x.get("layer"), TEST_LAYERS, "other"), "count": _s(x.get("count")),
                      "framework": _s(x.get("framework")), "location": _s(x.get("location")), "notes": _s(x.get("notes"))}
                     for x in _list(v.get("suites")) if isinstance(x, dict) and _s(x.get("layer"))]
    out["tooling"] = [{"name": _s(x.get("name")), "kind": _pick(x.get("kind"), TEST_KINDS, "other"),
                       "usage": _s(x.get("usage")), "location": _s(x.get("location"))}
                      for x in _list(v.get("tooling")) if isinstance(x, dict) and _s(x.get("name"))]
    out["gaps"] = [{"area": _s(x.get("area")), "severity": _pick(x.get("severity"), SEVERITY, "medium"),
                    "detail": _s(x.get("detail")), "evidence": _s(x.get("evidence"))}
                   for x in _list(v.get("gaps")) if isinstance(x, dict) and (_s(x.get("area")) or _s(x.get("detail")))]
    return out


def _maintainability(v) -> dict:
    v = _dict(v)
    out = _rated(v)
    out["verdict"] = _s(v.get("verdict"))
    out["hotspots"] = _rows(v.get("hotspots"), ("file", "reason", "advice"), "file")
    out["measured"] = _dict(v.get("measured"))   # set by the harness from its own measurements, never by a scout
    return out


VERDICTS = ("ok", "violation", "risk", "public", "unknown")
SEP_STATUS = {"ok": "good", "public": "n/a", "risk": "partial", "violation": "concern", "unknown": "unknown"}
_SEP_BATCH = {
    "type": "object",
    "properties": {
        "endpoints": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": _STR, "verdict": {"enum": list(VERDICTS)}, "severity": {"enum": list(SEVERITY)}, "authentication": _STR, "authorization": _STR,
                           "tenant_source": _STR, "object_check": _STR, "data_scope": _STR, "user_level": _STR, "summary": _STR, "evidence": _STR},
            "required": ["id", "verdict", "summary"]}},
        "code": {"type": "array", "items": {
            "type": "object",
            "properties": {"file": _STR, "line": _STR, "kind": _STR, "verdict": {"enum": ["violation", "risk"]}, "severity": {"enum": list(SEVERITY)}, "why": _STR, "evidence": _STR},
            "required": ["file", "verdict", "why"]}},
    },
    "required": ["endpoints", "code"],
}
AUDIT_STATUS = {"yes": "good", "partly": "partial", "no": "concern", "unknown": "unknown"}


def _observability(v) -> dict:
    v = _dict(v)
    out = _rated(v)
    out["verdict"] = _s(v.get("verdict"))
    out["audit_trace"] = [{"operation": _s(x.get("operation")), "audited": _pick(x.get("audited"), AUDITED, "unknown"), "status": AUDIT_STATUS[_pick(x.get("audited"), AUDITED, "unknown")],
                           "recorded": _s(x.get("recorded")), "stored": _s(x.get("stored")), "evidence": _s(x.get("evidence")),
                           "check": _pick(x.get("check"), ("ok", "partial", "missing", "live", "doc", "none"), ""), "missing": _s(x.get("missing"))}
                          for x in _list(v.get("audit_trace")) if isinstance(x, dict) and _s(x.get("operation"))]
    out["measured"] = _dict(v.get("measured"))   # set by the harness from its own measurements, never by a scout
    return out


def _separation(v) -> dict:
    """The per-endpoint data separation audit: every endpoint with the verdict of the auditor, and the code that violates separation."""
    v = _dict(v)
    default_sev = {"violation": "high", "risk": "medium"}
    checks = ("ok", "partial", "missing", "live", "doc", "none")
    endpoints = []
    for x in _list(v.get("endpoints")):
        if not isinstance(x, dict) or not (_s(x.get("route")) or _s(x.get("id"))):
            continue
        verdict = _pick(x.get("verdict"), VERDICTS, "unknown")
        endpoints.append({
            **{f: _s(x.get(f)) for f in ("id", "method", "route", "file", "name", "framework", "authentication", "authorization", "tenant_source", "object_check",
                                          "data_scope", "user_level", "summary", "evidence", "notes", "missing")},
            "line": x.get("line") if isinstance(x.get("line"), int) else _s(x.get("line")),
            "verdict": verdict, "status": SEP_STATUS[verdict], "severity": _pick(x.get("severity"), SEVERITY, default_sev.get(verdict, "low")),
            "authorize": bool(x.get("authorize")), "anonymous": bool(x.get("anonymous")), "webhook": bool(x.get("webhook")),
            "markers": [_s(m) for m in _list(x.get("markers"))][:4], "audited": x.get("audited") is not False, "check": _pick(x.get("check"), checks, "")})
    code = []
    for x in _list(v.get("code")):
        if isinstance(x, dict) and (_s(x.get("file")) or _s(x.get("why"))):
            verdict = _pick(x.get("verdict"), ("violation", "risk"), "risk")
            code.append({**{f: _s(x.get(f)) for f in ("file", "line", "kind", "why", "evidence", "missing")}, "verdict": verdict, "status": SEP_STATUS[verdict],
                         "severity": _pick(x.get("severity"), SEVERITY, default_sev[verdict]), "check": _pick(x.get("check"), checks, "")})
    cov = {k: int(n) for k, n in _dict(v.get("coverage")).items() if isinstance(n, (int, float))}
    return {"summary": _s(v.get("summary")), "coverage": cov, "endpoints": endpoints, "code": code}


def _isolation(v) -> dict:
    v = _dict(v)
    return {"model": _s(v.get("model")), "rating": _rating(v.get("rating")),
            "summary": _s(v.get("summary")) or "Not assessed.", "levels": _findings(v.get("levels")),
            "violations": [{"title": _s(x.get("title")), "detail": _s(x.get("detail")), "evidence": _s(x.get("evidence")),
                            "severity": _pick(x.get("severity"), SEVERITY, "medium")}
                           for x in _list(v.get("violations")) if isinstance(x, dict) and (_s(x.get("title")) or _s(x.get("detail")))]}


def _verification(v) -> dict:
    """The outcome of a --verification-run: counts, and every claim that was corrected, refuted or could not be verified. Empty without a run."""
    v = _dict(v)
    if not v:
        return {}

    def snap(x) -> dict:
        return {k: _s(val) for k, val in _dict(x).items()}

    out = {k: int(v.get(k) or 0) for k in ("claims", "checked", "confirmed", "corrected", "refuted", "unverifiable", "not_checked", "batches_failed", "left_out")}
    out["cost_usd"] = float(v.get("cost_usd") or 0.0)
    out["model"] = _s(v.get("model"))
    out["changes"] = [{**{f: _s(x.get(f)) for f in ("id", "where", "label", "reason")}, "verdict": _pick(x.get("verdict"), scout_verify.VERDICTS, "unverifiable"),
                       "before": snap(x.get("before")), "after": snap(x.get("after"))}
                      for x in _list(v.get("changes")) if isinstance(x, dict)]
    return out


def normalize(data: dict) -> dict:
    """Coerce the briefing into the shape the renderer expects."""
    r, o, a, d, db = (_dict(data.get(k)) for k in ("repo", "overview", "architecture", "deployment", "database"))
    result = {
        "repo": {"name": _s(r.get("name")) or "repository", "kind": _s(r.get("kind")),
                 "default_branch": _s(r.get("default_branch")), "commits": r.get("commits"),
                 "first_commit": _s(r.get("first_commit")), "last_commit": _s(r.get("last_commit"))},
        "overview": {"headline": _s(o.get("headline")), "purpose": _s(o.get("purpose")), "users": _s(o.get("users")),
                     "capabilities": [_s(x) for x in _list(o.get("capabilities"))],
                     "integrations": _rows(o.get("integrations"), ("name", "description", "evidence"))},
        "tech_stack": [{"category": _pick(x.get("category"), CATEGORIES, "other"), "name": _s(x.get("name")),
                        "version": _s(x.get("version")), "evidence": _s(x.get("evidence"))}
                       for x in _list(data.get("tech_stack")) if isinstance(x, dict) and _s(x.get("name"))],
        "stack_findings": _findings(data.get("stack_findings")),
        "architecture": {"style": _s(a.get("style")), "summary": _s(a.get("summary")), "flow": _s(a.get("flow")),
                         "patterns": [_s(x) for x in _list(a.get("patterns"))],
                         "actors": _rows(a.get("actors"), ("name", "description")),
                         "internals": [r for r in _rows(a.get("internals"), ("container", "name", "kind", "responsibility", "location")) if r["container"]],
                         "externals": [{**{f: _s(x.get(f)) for f in ("name", "description", "mechanism", "auth", "used_by", "evidence")},
                                        "kind": _pick(x.get("kind"), EXT_KINDS, "other"),
                                        "direction": _pick(x.get("direction"), DIRECTIONS, "unknown")}
                                       for x in _list(a.get("externals")) if isinstance(x, dict) and _s(x.get("name"))],
                         "components": [{**{f: _s(x.get(f)) for f in ("name", "location", "responsibility", "technology")},
                                         "kind": _pick(x.get("kind"), COMPONENT_KINDS, "other")}
                                        for x in _list(a.get("components")) if isinstance(x, dict) and _s(x.get("name"))],
                         "relations": [{"from": _s(x.get("from")), "to": _s(x.get("to")), "mechanism": _s(x.get("mechanism")),
                                        "style": _pick(x.get("style"), REL_STYLES, "sync")}
                                       for x in _list(a.get("relations")) if isinstance(x, dict) and _s(x.get("from")) and _s(x.get("to"))],
                         "findings": _findings(a.get("findings"))},
        "deployment": {"summary": _s(d.get("summary")) or "Not assessed.", "findings": _findings(d.get("findings")),
                       "topology": [{**{f: _s(x.get(f)) for f in ("name", "technology", "parent", "hosts", "notes")},
                                     "kind": _pick(x.get("kind"), TOPO_KINDS, "other"),
                                     "source": _pick(x.get("source"), TOPO_SOURCES, "unknown")}
                                    for x in _list(d.get("topology")) if isinstance(x, dict) and _s(x.get("name"))]},
        "security": _security(data.get("security")),
        "data_isolation": _isolation(data.get("data_isolation")),
        "database": {"summary": _s(db.get("summary")) or "Not assessed.",
                     "stores": _rows(db.get("stores"), ("name", "kind", "usage", "access", "evidence")),
                     "entities": _rows(db.get("entities"), ("name", "description", "relations")),
                     "findings": _findings(db.get("findings"))},
        "scalability": _dimensioned(data.get("scalability")),
        "resilience": _resilience(data.get("resilience")),
        "dependencies": _dependencies(data.get("dependencies")),
        "ai": _ai(data.get("ai")),
        "tests": _tests(data.get("tests")),
        "maintainability": _maintainability(data.get("maintainability")),
        "observability": _observability(data.get("observability")),
        "separation": _separation(data.get("separation")),
        "risks": [{"title": _s(x.get("title")), "detail": _s(x.get("detail")),
                   "severity": _pick(x.get("severity"), SEVERITY, "medium")}
                  for x in _list(data.get("risks")) if isinstance(x, dict)],
        "recommendations": [{"title": _s(x.get("title")), "detail": _s(x.get("detail")),
                             "priority": _pick(x.get("priority"), SEVERITY, "medium")}
                            for x in _list(data.get("recommendations")) if isinstance(x, dict)],
    }
    result["evidence_check"] = {k: int(v) for k, v in _dict(data.get("evidence_check")).items() if isinstance(v, (int, float))}
    result["verification"] = _verification(data.get("verification"))
    return scout_quality.apply_ratings(result)


# --------------------------------------------------------------------------------------------------
# HTML rendering
# --------------------------------------------------------------------------------------------------

def esc(text) -> str:
    return html.escape(_s(text), quote=True)


def rich(text) -> str:
    """Escape, then turn `code` spans into <code>."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))


STATUS_ICON = {"good": '<span class="f" title="good">●</span>', "partial": '<span class="p" title="partial">◐</span>',
               "concern": '<span class="b" title="concern">▲</span>', "unknown": '<span class="n" title="unknown">?</span>',
               "n/a": '<span class="n" title="not applicable">–</span>'}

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
h4{font-size:1rem;margin:18px 0 6px}
p{margin:8px 0}
code{font:13px/1.4 ui-monospace,Consolas,monospace;background:var(--surface-2);padding:1px 5px;border-radius:4px;overflow-wrap:anywhere}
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
.f{color:var(--good);font-weight:700}.p{color:var(--warn);font-weight:700}.b{color:var(--bad);font-weight:700}.n{color:var(--muted)}
.pill{display:inline-block;font-size:12px;padding:2px 8px;border-radius:999px;border:1px solid var(--border);background:var(--surface-2);margin:2px 2px 2px 0}
.pill.high{border-color:var(--bad);color:var(--bad)}.pill.medium{border-color:var(--warn);color:var(--warn)}
.pill.ok,.pill.supported{border-color:var(--good);color:var(--good)}.pill.ending{border-color:var(--warn);color:var(--warn)}.pill.eol{border-color:var(--bad);color:var(--bad)}
.score{display:inline-flex;align-items:center;gap:8px;font-weight:600;white-space:nowrap}
.bar{width:120px;height:8px;background:var(--surface-2);border-radius:4px;overflow:hidden;display:inline-block}
.bar i{display:block;height:100%;background:var(--accent)}
.bar.good i{background:var(--good)}.bar.warn i{background:var(--warn)}.bar.bad i{background:var(--bad)}
.callout{border-radius:8px;padding:10px 14px;margin:10px 0}
.callout.good{background:var(--good-soft)}.callout.warn{background:var(--warn-soft)}.callout.bad{background:var(--bad-soft)}.callout.info{background:var(--accent-soft)}
footer{margin-top:48px;color:var(--muted);font-size:13px}
nav.toc a.issues-link{background:var(--bad);font-weight:600}
.wide td,.wide th{font-size:13px}
.ev{font-size:11.5px;margin-left:4px}.ev.ok{color:var(--good)}.ev.bad{color:var(--bad);font-weight:600}.ev.doc{color:var(--warn)}
.toolbar{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:8px;align-items:center;background:var(--bg);border-bottom:1px solid var(--border);padding:8px 0;margin:8px 0}
.toolbar[hidden]{display:none}
.toolbar input{flex:1 1 220px;min-width:160px;padding:6px 10px;border:1px solid var(--border);border-radius:6px;background:var(--surface);color:var(--text);font:inherit}
.toolbar button{border:1px solid var(--border);background:var(--surface);color:var(--text);border-radius:999px;padding:4px 12px;font:inherit;font-size:13px;cursor:pointer}
.toolbar button.on{background:var(--accent-soft);border-color:var(--accent)}
.toolbar .lbl{color:var(--muted);font-size:13px}
.js main>section>h2{cursor:pointer}
.js main>section>h2::before{content:"\\25BE ";color:var(--muted)}
.js main>section.collapsed>h2::before{content:"\\25B8 "}
main>section.collapsed>*:not(h2){display:none}
@media print{
html:root:not([data-theme="print"]){--bg:#fff;--surface:#fff;--surface-2:#f2f2f2;--text:#000;--muted:#444;--border:#bbb;--accent:#1f4e79;--accent-soft:#e6eef7;--good:#1b6b3a;--good-soft:#e5f3ea;--warn:#8a5a00;--warn-soft:#fbf0d9;--bad:#9b2c2c;--bad-soft:#f8e4e4}
nav.toc,.toolbar{display:none!important}
main>section.collapsed>*:not(h2){display:block!important}
main{max-width:none;padding:0}
a{background:none;color:inherit;padding:0}
.diagram{overflow:visible}.diagram svg{max-width:100%;height:auto}
h2,h3,h4{break-after:avoid}
tr,.card,.pillar,.callout,.verdict{break-inside:avoid}
table{font-size:11px}
tr[hidden]{display:table-row!important}
}
"""

SECTIONS = [("overview", "1. What it does"), ("stack", "2. Tech stack"), ("architecture", "3. Architecture"),
            ("deployment", "4. Deployment"), ("security", "5. Security &amp; data isolation"), ("database", "6. Database"),
            ("quality", "7. Scalability &amp; resilience"),
            ("dependencies", "8. Dependencies, licences &amp; lifecycle"), ("ai", "9. AI integrations &amp; MCP"),
            ("tests", "10. Tests"), ("maintainability", "11. Maintainability"),
            ("observability", "12. Logging, observability &amp; audit"),
            ("separation", "13. Data separation per endpoint"), ("risks", "Risks &amp; recommendations"),
            ("verification", "Verification")]


def _bar(rating: float) -> str:
    cls = "good" if rating >= 4 else "warn" if rating >= 3 else "bad"
    return f'<span class="bar {cls}"><i style="width:{rating / 5 * 100:.0f}%"></i></span>'


def _rating_html(rating: float | None) -> str:
    return f'<span class="score">{rating:g}/5 {_bar(rating)}</span>' if rating is not None else '<span class="tag">not rated</span>'


def _table(head: list[str], rows: list[list[str]], empty: str = "None found.") -> str:
    if not rows:
        return f'<p class="n">{esc(empty)}</p>'
    th = "".join(f"<th>{h}</th>" for h in head)
    tr = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'


def _code(x: str) -> str:
    return f"<code>{esc(x)}</code>" if x else ""


# The only script in the report. It holds no data from the briefing: it filters and folds what is already on the page.
SCRIPT = """(function(){
document.documentElement.classList.add('js');
var bar=document.getElementById('tools');if(!bar){return;}
bar.hidden=false;
var rows=[].slice.call(document.querySelectorAll('table.findings tbody tr'));
var status='all',query='';
function apply(){rows.forEach(function(r){
var okS=status==='all'||r.getAttribute('data-status')===status;
var okQ=!query||r.textContent.toLowerCase().indexOf(query)>-1;
r.hidden=!(okS&&okQ);});}
bar.addEventListener('click',function(e){
var b=e.target.closest('button');if(!b){return;}
if(b.getAttribute('data-f')){
status=b.getAttribute('data-f');
[].forEach.call(bar.querySelectorAll('[data-f]'),function(x){x.classList.toggle('on',x===b);});
apply();
}else if(b.id==='collapse'||b.id==='expand'){
[].forEach.call(document.querySelectorAll('main > section'),function(s){s.classList.toggle('collapsed',b.id==='collapse');});
}});
document.getElementById('q').addEventListener('input',function(e){query=e.target.value.toLowerCase();apply();});
[].forEach.call(document.querySelectorAll('main > section > h2'),function(h){
h.tabIndex=0;h.setAttribute('role','button');
function toggle(){h.parentNode.classList.toggle('collapsed');}
h.addEventListener('click',toggle);
h.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();toggle();}});});
[].forEach.call(document.querySelectorAll('nav.toc a'),function(a){
a.addEventListener('click',function(){var s=document.getElementById(a.getAttribute('href').slice(1));if(s){s.classList.remove('collapsed');}});});
})();"""


def evidence_cell(f: dict) -> str:
    cell = rich(f["evidence"])
    check = f.get("check", "")
    if check in ("partial", "missing"):
        cell += f' <span class="ev bad" title="Cited by the scout but not found in the repository">⚠ not found in the repository: {esc(f.get("missing", ""))}</span>'
    elif check == "ok":
        cell += ' <span class="ev ok" title="The cited files exist in the repository">✓</span>'
    elif check == "doc":
        cell += ' <span class="ev doc" title="Supported only by documentation, which can be outdated">unverified (doc only)</span>'
    return cell


def findings_table(findings: list[dict]) -> str:
    if not findings:
        return '<p class="n">No findings reported.</p>'
    rows = "".join(f'<tr data-status="{f["status"]}"><td class="c">{STATUS_ICON[f["status"]]}</td><td><b>{rich(f["aspect"])}</b></td>'
                   f'<td>{rich(f["finding"])}</td><td>{evidence_cell(f)}</td></tr>' for f in findings)
    return ('<div class="scroll"><table class="findings"><thead><tr><th class="c">Status</th><th>Aspect</th><th>Finding</th><th>Evidence</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def verification_section(vf: dict, title: str) -> str:
    """The Verification section: what the second, independent pass confirmed, corrected, removed or could not verify."""
    word = {"corrected": "corrected", "refuted": "removed", "unverifiable": "could not be verified"}
    pill = {"refuted": "high", "corrected": "medium", "unverifiable": "low"}

    def row(c: dict) -> list[str]:
        b, n = c["before"], c["after"]
        now = "<i>removed</i>" if not n else esc(n.get("statement", ""))
        bits = [f"{k}: {esc(b.get(k, ''))} → {esc(n.get(k, ''))}" for k in ("severity", "status", "verdict") if n and b.get(k) != n.get(k) and (b.get(k) or n.get(k))]
        note = f'<br><span class="tag">{"; ".join(bits)}</span>' if bits else ""
        return [f'<span class="pill {pill[c["verdict"]]}">{esc(word[c["verdict"]])}</span>', f'{esc(c["where"])}<br><b>{esc(c["label"])}</b>',
                esc(b.get("statement", "")), now + note, rich(c["reason"])]

    rows = [row(c) for c in vf["changes"] if c["verdict"] != "unverifiable"]
    unverified = [c for c in vf["changes"] if c["verdict"] == "unverifiable"]
    skipped = ""
    if vf["not_checked"]:
        skipped = (f' {vf["not_checked"]} claims were not checked'
                   + (f' ({vf["batches_failed"]} verification sessions failed)' if vf["batches_failed"] else "")
                   + (f', {vf["left_out"]} of them over the limit' if vf["left_out"] else "") + ".")
    unverified_html = (f'<h3>Could not be verified</h3>{_table(["Where", "Claim", "Why"], [[esc(c["where"]), esc(c["before"].get("statement", "")), rich(c["reason"])] for c in unverified])}'
                       if unverified else "")
    return (f'<section id="verification"><h2>{title}</h2>'
            f'<p>After the scouts finished, {vf["checked"]} of {vf["claims"]} claims of this briefing were checked again, each by a new Claude session without the scouts\' context '
            f'(<code>--verification-run</code>): <b>{vf["confirmed"]}</b> confirmed, <b>{vf["corrected"]}</b> corrected, <b>{vf["refuted"]}</b> removed because the code '
            f'shows otherwise, <b>{vf["unverifiable"]}</b> could not be verified from the repository.{skipped} The corrections are already applied everywhere in this report and '
            f'the ratings were derived again from the corrected findings. Section summaries and the overview text were written before the corrections and can still describe a removed finding.</p>'
            f'{_table(["Outcome", "Where", "Was", "Now", "Why"], rows, "Nothing had to be corrected.")}{unverified_html}</section>')


def render_html(a: dict, meta: dict) -> str:
    repo, ov, arch = a["repo"], a["overview"], a["architecture"]
    facts = [("Scope", meta.get("scope", "")), ("Kind", repo["kind"]), ("Commits", f"{repo['commits']:,}" if isinstance(repo["commits"], int) else ""),
             ("First commit", repo["first_commit"]), ("Last commit", repo["last_commit"]),
             ("Default branch", repo["default_branch"])]
    sub = " · ".join(f"{k}: {esc(v)}" for k, v in facts if v)

    kpi = lambda title, section: (f'<div class="card"><h3>{title}</h3>{_rating_html(a[section]["rating"])}'
                                  f'<p class="kpi-l">{rich(a[section]["summary"])}</p></div>')
    kpis = (kpi("Security", "security") + kpi("Data isolation", "data_isolation") + kpi("Scalability", "scalability")
            + kpi("Resilience", "resilience") + kpi("Dependencies", "dependencies") + kpi("Tests", "tests") + kpi("Maintainability", "maintainability") + kpi("Logging &amp; audit", "observability")
            + (kpi("AI governance", "ai") if a["ai"]["present"] else ""))

    caps = "".join(f"<li>{rich(c)}</li>" for c in ov["capabilities"]) or '<li class="n">None found.</li>'
    integrations = _table(["System", "Role", "Evidence"],
                          [[f"<b>{esc(i['name'])}</b>", rich(i["description"]), _code(i["evidence"])] for i in ov["integrations"]],
                          "No external integrations found.")

    by_cat: dict[str, list[dict]] = {}
    for t in a["tech_stack"]:
        by_cat.setdefault(t["category"], []).append(t)
    stack = _table(["Category", "Technology", "Version", "Evidence"],
                   [[esc(c), f"<b>{esc(t['name'])}</b>", esc(t["version"]), _code(t["evidence"])]
                    for c in CATEGORIES for t in by_cat.get(c, [])], "No technologies reported.")

    patterns = "".join(f'<span class="pill">{esc(p)}</span>' for p in arch["patterns"])
    components = _table(["Component", "Location", "Responsibility"],
                        [[f"<b>{esc(c['name'])}</b>", _code(c["location"]), rich(c["responsibility"])] for c in arch["components"]],
                        "No components reported.")
    relations = _table(["From", "To", "How"],
                       [[esc(r["from"]), esc(r["to"]), rich(r["mechanism"])] for r in arch["relations"]]) if arch["relations"] else ""

    db = a["database"]
    stores = _table(["Store", "Kind", "Used for", "Access", "Evidence"],
                    [[f"<b>{esc(s['name'])}</b>", esc(s["kind"]), rich(s["usage"]), rich(s["access"]), _code(s["evidence"])]
                     for s in db["stores"]], "No data stores found.")
    entities = _table(["Entity", "Description", "Relations"],
                      [[f"<b>{esc(e['name'])}</b>", rich(e["description"]), rich(e["relations"])] for e in db["entities"]]) \
        if db["entities"] else ""

    prio = {"high": 0, "medium": 1, "low": 2}
    risks = "".join(f'<li><span class="pill {r["severity"]}">{esc(r["severity"])}</span> <b>{rich(r["title"])}</b><br>{rich(r["detail"])}</li>'
                    for r in sorted(a["risks"], key=lambda r: prio[r["severity"]])) or '<li class="n">None reported.</li>'
    recs = "".join(f'<li><span class="pill {r["priority"]}">{esc(r["priority"])}</span> <b>{rich(r["title"])}</b><br>{rich(r["detail"])}</li>'
                   for r in sorted(a["recommendations"], key=lambda r: prio[r["priority"]])) or '<li class="n">None.</li>'

    issues_href = esc(meta["issues_file"]) if meta.get("issues_file") else ""
    toc = "".join(f'<a href="#{sid}">{title}</a>' for sid, title in SECTIONS if sid != "verification" or a.get("verification"))
    if issues_href:
        toc = f'<a href="{issues_href}" class="issues-link">All issues ›</a>' + toc
    issues_link_html = (f'<p>Every concern, gap and violation as one prioritised list, security and data isolation first: '
                        f'<a href="{issues_href}">all issues</a> (a separate page).</p>' if issues_href else "")
    legend = ('<p class="tag"><span class="f">●</span> good &nbsp; <span class="p">◐</span> partial &nbsp; '
              '<span class="b">▲</span> concern &nbsp; <span class="n">?</span> not determinable from the repository &nbsp; '
              '<span class="n">–</span> not applicable</p>')

    def note(s: dict) -> str:
        return f'<p class="tag">{esc(s["rating_note"])}</p>' if s.get("rating_note") else ""

    ev = a.get("evidence_check") or {}
    if ev.get("paths_missing"):
        evidence_html = (f'<div class="callout warn"><b>Evidence check:</b> {ev["paths_missing"]} of {ev.get("paths_checked", 0)} file paths cited by the '
                         f'scouts were not found in the repository (marked ⚠ in the tables). Treat those findings with care.</div>')
    elif ev.get("paths_checked"):
        evidence_html = f'<p class="tag">Evidence check: all {ev["paths_checked"]} file paths cited by the scouts exist in the repository.</p>'
    else:
        evidence_html = ""

    def rated_section(sid: str, title: str, key: str) -> str:
        r = a[key]
        extra = ""
        if key in ("scalability", "resilience"):
            if r["verdict"]:
                label = "Scaling verdict" if key == "scalability" else "Failure verdict"
                extra += f'<div class="callout info"><b>{label}:</b> {rich(r["verdict"])}</div>'
            if r["dimensions"]:
                extra += _table(["Dimension", "Rating", "Summary"],
                                [[f"<b>{esc(x['dimension'])}</b>", _rating_html(x["rating"]), rich(x["summary"])] for x in r["dimensions"]])
        if key == "resilience" and r["dependencies"]:
            icon = {"handled": '<span class="f">●</span> handled', "partial": '<span class="p">◐</span> partial',
                    "unhandled": '<span class="b">▲</span> unhandled', "unknown": '<span class="n">?</span> unknown'}
            extra += "<h4>What happens when a dependency fails</h4>" + _table(
                ["Dependency", "On failure", "Handled", "Evidence"],
                [[f"<b>{esc(d['dependency'])}</b>", rich(d["on_failure"]), icon[d["handled"]], _code(d["evidence"])]
                 for d in r["dependencies"]])
        return (f'<h3 id="{sid}">{title} {_rating_html(r["rating"])}</h3><p>{rich(r["summary"])}</p>{note(r)}'
                f'{extra}{findings_table(r["findings"])}')

    sec, iso = a["security"], a["data_isolation"]
    prio_ = {"high": 0, "medium": 1, "low": 2}
    viol = "".join(
        f'<li><span class="pill {v["severity"]}">{esc(v["severity"])}</span> <b>{rich(v["title"])}</b><br>{rich(v["detail"])}'
        + (f'<br>{_code(v["evidence"])}' if v["evidence"] else "") + "</li>"
        for v in sorted(iso["violations"], key=lambda v: prio_[v["severity"]]))
    viol_class = "bad" if any(v["severity"] == "high" for v in iso["violations"]) else "warn"
    violations_html = (f'<div class="callout {viol_class}"><b>Risks and violations</b><ol>{viol}</ol></div>' if viol else
                       '<div class="callout good"><b>Risks and violations:</b> none reported.</div>')
    model_html = f'<div class="callout info"><b>Isolation model:</b> {rich(iso["model"])}</div>' if iso["model"] else ""
    levels_table = findings_table(iso["levels"]).replace("<th>Aspect</th>", "<th>Layer</th>")
    security_html = (
        f'<p>{rich(sec["summary"])}</p>{note(sec)}{legend}'
        f'<h3>OWASP Top 10 (2021)</h3>{findings_table(sec["owasp"])}'
        f'<h3>Encryption, key management and data masking</h3>{findings_table(sec["data_protection"])}'
        + (f'<h3>Other security findings</h3>{findings_table(sec["findings"])}' if sec["findings"] else "")
        + f'<h3 id="isolation">Data isolation between customers and users {_rating_html(iso["rating"])}</h3>'
        f'{model_html}<p>{rich(iso["summary"])}</p>{note(iso)}'
        f'<p class="tag">Layers from identity to database, caches, jobs, files and admin access.</p>'
        f'{levels_table}{violations_html}')

    failed_html = (f'<div class="callout warn"><b>Not assessed:</b> {esc(", ".join(meta["failed"]))}. These sections are empty because '
                   f'a scout failed or was skipped; re-run with <code>--only</code> to fill them.</div>' if meta.get("failed") else "")
    stack_findings_html = f'<h3>Stack findings</h3>{findings_table(a["stack_findings"])}' if a["stack_findings"] else ""
    def drawn(fn, *args) -> str:
        try:
            return fn(*args)
        except Exception as e:  # a diagram must never take the report down
            return f'<p class="n">Diagram could not be drawn ({esc(type(e).__name__)}).</p>'

    sys_name, sys_desc = repo["name"], ov["headline"] or ov["purpose"]
    topo = a["deployment"]["topology"]
    by_container: dict[str, list] = {}
    for i in arch["internals"]:
        by_container.setdefault(i["container"], []).append(i)
    big = sorted((c for c, items in by_container.items() if len(items) >= 2), key=lambda c: -len(by_container[c]))[:4]
    level3 = "".join(f"<h4>{esc(c)}</h4>{drawn(dg.components_svg, arch, c)}" for c in big)
    diagrams = ((f"System context (C4 level 1)", drawn(dg.context_svg, sys_name, sys_desc, arch)),
                ("Containers (C4 level 2)", drawn(dg.containers_svg, arch)),
                ("Components (C4 level 3)", level3),
                ("Integrations", drawn(dg.integrations_svg, sys_name, arch, a["resilience"]["dependencies"])))
    diagrams_html = "".join(f"<h3>{t}</h3>{svg}" for t, svg in diagrams if svg)
    if diagrams_html:
        diagrams_html += ('<p class="tag">Drawn from what the scouts found in code and configuration, so names and relations can be incomplete. '
                          'Dashed boxes are external systems, dashed lines asynchronous calls. Scroll sideways if the diagram is wider than the page.</p>')
    try:
        dropped = dg.build_graph(arch)["dropped"]
    except Exception:
        dropped = []
    if dropped and diagrams_html:
        shown = "; ".join(f"{esc(d['from'])} → {esc(d['to'])}" for d in dropped[:6])
        diagrams_html += (f'<p class="tag">{len(dropped)} relation(s) name elements that are not listed as containers, people or external systems and '
                          f'are left out of the diagrams: {shown}{"; …" if len(dropped) > 6 else ""}.</p>')
    deployment_diagram_html = (f'<h3>Deployment view</h3>{drawn(dg.deployment_svg, topo, [c["name"] for c in arch["components"]])}'
                               f'<p class="tag">Nested boxes are deployment nodes; chips are the containers hosted on a node (dashed chip: not matched to a container). '
                               f'A dashed box was seen only in the live environment.</p>' if topo else "")
    try:
        dsl = dg.structurizr_dsl(sys_name, sys_desc, arch, topo) if (arch["components"] or arch["externals"] or arch["actors"]) else ""
    except Exception:
        dsl = ""
    c4_html = (f'<h3>C4 model</h3><p>The same elements and relations as a C4 model in Structurizr DSL, ready to open in Structurizr or to import. '
               f'{dg.dsl_download_link(dsl)}</p><details class="c4"><summary>Show the DSL</summary><pre>{esc(dsl)}</pre></details>' if dsl else "")
    try:
        mer = ex.mermaid_containers(sys_name, arch)
        mer_d = ex.mermaid_deployment(topo)
    except Exception:
        mer = mer_d = ""
    mermaid_html = (f'<h3>Mermaid</h3><p>The container and deployment views as Mermaid, for wikis and Markdown files that render it '
                    f'(they are also in the Markdown export, <code>--md</code>).</p><details class="c4"><summary>Show Mermaid</summary>'
                    f'<pre>{esc((mer + chr(10) + mer_d).strip())}</pre></details>' if (mer or mer_d) else "")
    c4_html += mermaid_html if dsl else ""
    arch_findings_html = f'<h3>Architecture findings</h3>{findings_table(arch["findings"])}' if arch["findings"] else ""

    dep = a["dependencies"]
    eco = _table(["Ecosystem", "Manifests", "Direct dependencies", "Lockfile"],
                 [[f"<b>{esc(e['ecosystem'])}</b>", rich(e["manifests"]), esc(e["direct"]), esc(e["lockfile"])] for e in dep["ecosystems"]],
                 "No package manifests found.")
    pill = lambda v: f'<span class="pill {esc(v)}">{esc(v)}</span>'
    licences = _table(["Licence", "Packages", "Risk", "Notes"],
                      [[f"<b>{esc(x['licence'])}</b>", esc(x["packages"]), pill(x["risk"]), rich(x["notes"])] for x in dep["licences"]],
                      "No licence information found in the repository.")
    lifecycle = _table(["Component", "Version", "End of life", "Status", "Evidence"],
                       [[f"<b>{esc(x['component'])}</b>", esc(x["version"]), esc(x["eol"]), pill(x["status"]), rich(x["evidence"])]
                        for x in dep["lifecycle"]], "No lifecycle information reported.")
    dependencies_html = (
        f'<section id="dependencies"><h2>{SECTIONS[7][1]} {_rating_html(dep["rating"])}</h2><p>{rich(dep["summary"])}</p>{note(dep)}'
        f'<div class="callout info">End-of-life dates come from the model\'s knowledge of vendor lifecycles, not from an online lookup: '
        f'verify them before acting. Licences of transitive dependencies are often not visible in a repository and are then marked unknown.</div>'
        f'<h3>Ecosystems</h3>{eco}<h3>Supply chain and dependency hygiene</h3>{legend}{findings_table(dep["findings"])}'
        f'<h3>Licences</h3>{licences}<h3>Lifecycle of runtimes, frameworks and base images</h3>{lifecycle}</section>')

    ai = a["ai"]
    has_items = bool(ai["integrations"] or ai["mcp"] or ai["capabilities"])
    dev_note = "" if ai["present"] else ('<div class="callout info">No AI runs in the product itself. The items below are dev-time '
                                         'tooling for coding agents working on the repository.</div>')
    if not ai["present"] and not has_items:
        ai_body = (f'<p>{rich(ai["summary"])}</p><div class="callout info">No AI integrations, MCP servers or agent tooling '
                   f'were found in the repository.</div>')
    else:
        integ = _table(["Name", "Provider", "Kind", "Models", "Used for", "Location"],
                       [[f"<b>{esc(x['name'])}</b>", esc(x["provider"]), esc(x["kind"]), rich(x["models"]), rich(x["usage"]), _code(x["location"])]
                        for x in ai["integrations"]], "No AI model integrations found.")
        mcp = _table(["Name", "Role", "Scope", "Transport", "Tools", "Auth", "Location"],
                     [[f"<b>{esc(x['name'])}</b>", esc(x["role"]), esc(x["scope"]), esc(x["transport"]), rich(x["tools"]), rich(x["auth"]),
                       _code(x["location"])] for x in ai["mcp"]], "No MCP servers or clients found.")
        caps = _table(["Name", "Kind", "Scope", "Description", "Location"],
                      [[f"<b>{esc(x['name'])}</b>", esc(x["kind"]), esc(x["scope"]), rich(x["description"]), _code(x["location"])]
                       for x in ai["capabilities"]], "No skills, tools or agents found.")
        ai_body = (f'<p>{rich(ai["summary"])}</p>{note(ai)}{dev_note}<p class="tag">Scope: <b>runtime</b> = part of the product, <b>dev-time</b> = '
                   f'used by coding agents working on the repository.</p>'
                   f'<h3>Models and AI services</h3>{integ}<h3>MCP servers and clients</h3>{mcp}'
                   f'<h3>Skills, tools and agents</h3>{caps}'
                   + (f'<h3>Models, data residency, fallbacks, prompts, tokens, logging and auditability</h3>{legend}'
                      f'{findings_table(ai["findings"])}' if ai["findings"] or ai["present"] else ""))
    ai_html = f'<section id="ai"><h2>{SECTIONS[8][1]} {_rating_html(ai["rating"])}</h2>{ai_body}</section>'

    ts = a["tests"]
    suites = _table(["Layer", "Count", "Framework", "Location", "Notes"],
                    [[f"<b>{esc(x['layer'])}</b>", esc(x["count"]), esc(x["framework"]), _code(x["location"]), rich(x["notes"])]
                     for x in ts["suites"]], "No automated tests found.")
    tooling = _table(["Tool", "Kind", "Used for", "Location"],
                     [[f"<b>{esc(x['name'])}</b>", esc(x["kind"]), rich(x["usage"]), _code(x["location"])] for x in ts["tooling"]],
                     "No test tooling found.")
    gap_items = "".join(
        f'<li><span class="pill {g["severity"]}">{esc(g["severity"])}</span> <b>{rich(g["area"])}</b><br>{rich(g["detail"])}'
        + (f'<br>{_code(g["evidence"])}' if g["evidence"] else "") + "</li>"
        for g in sorted(ts["gaps"], key=lambda g: prio[g["severity"]]))
    gaps_html = f'<div class="callout warn"><b>Biggest gaps</b><ol>{gap_items}</ol></div>' if gap_items else ""
    verdict_html = (f'<div class="callout info"><b>Do the tests deliver value?</b> {rich(ts["verdict"])}</div>' if ts["verdict"] else "")
    tests_html = (
        f'<section id="tests"><h2>{SECTIONS[9][1]} {_rating_html(ts["rating"])}</h2><p>{rich(ts["summary"])}</p>{note(ts)}{verdict_html}'
        f'<h3>What tests exist</h3>{suites}<h3>What is used for testing</h3>{tooling}{gaps_html}'
        f'<h3>Test quality, coverage and practice</h3>{legend}{findings_table(ts["findings"])}</section>')

    mt = a["maintainability"]
    m = mt.get("measured") or {}
    sz, dup, hy, ch, tl = (m.get(k) or {} for k in ("size_and_complexity", "duplication", "hygiene", "change_hotspots", "tooling"))
    pdup, tdup = (dup.get("production_code") or {}), (dup.get("test_code") or {})
    pct = lambda x: f"{(x or 0) * 100:.0f}%"
    measured_html = ""
    if m:
        scale = _table(["Measure", "Value"], [
            ["Code files / meaningful lines", f"{sz.get('code_files', 0):,} / {sz.get('code_lines', 0):,}"],
            ["Production files over 500 / 1000 / 2000 lines", f"{sz.get('files_over_500_lines', 0)} / {sz.get('files_over_1000_lines', 0)} / {sz.get('files_over_2000_lines', 0)}"],
            ["Functions found / average length", f"{sz.get('functions_found', 0):,} / {sz.get('average_function_lines', 0)} lines"],
            ["Functions over 100 lines", sz.get("functions_over_100_lines", 0)],
            ["Functions with complexity over 15 / over 30", f"{sz.get('functions_with_complexity_over_15', 0)} / {sz.get('functions_with_complexity_over_30', 0)}"],
            ["Functions nested deeper than 4", sz.get("functions_nested_deeper_than_4", 0)],
            ["Duplicated lines: production code / test code", f"{pct(pdup.get('duplicated_share'))} / {pct(tdup.get('duplicated_share'))}"],
            ["Debt markers (TODO, FIXME, HACK, ...)", (hy.get("debt_markers") or {}).get("total", 0)],
            ["Suppressed warnings", (hy.get("suppressed_warnings") or {}).get("total", 0)],
            ["Lines of commented-out code", (hy.get("commented_out_code_lines") or {}).get("total", 0)]])
        biggest = _table(["Largest production files", "Lines"], [[_code(x["file"]), x["lines"]] for x in (sz.get("largest_files") or [])[:8]])
        complexest = _table(["Most complex functions", "Complexity", "Lines", "Nesting"],
                            [[f"<b>{esc(x['name'])}</b> {_code(x['file'] + ':' + str(x['line']))}", x["complexity"], x["lines"], "" if x.get("nesting") is None else x["nesting"]]
                             for x in (sz.get("most_complex_functions") or [])[:8]])
        dups = _table(["Most duplicated file pairs (production code)", "About lines"],
                      [[" ↔ ".join(_code(f) for f in p["files"]), p["duplicated_lines_about"]] for p in (pdup.get("top_pairs") or [])[:6]], "No duplicated blocks of six lines or more found.")
        churn = _table(["Files that change most (last 12 months)", "Commits", "Lines", "Authors", "Top author's share"],
                       [[_code(x["file"]), x["commits_last_12_months"], x["lines"], x["distinct_authors"], pct(x["top_author_share"])] for x in (ch.get("hotspots") or [])[:8]],
                       "No change history available.")
        yes = lambda v: "yes" if v else "no"
        dn = tl.get("dotnet_analyzers")
        tool_rows = [["EditorConfig", yes(tl.get("editorconfig"))], ["ESLint / Prettier", f"{yes(tl.get('eslint'))} / {yes(tl.get('prettier'))}"],
                     ["Python linters configured", ", ".join(tl.get("python_linters") or []) or "no"],
                     ["TypeScript strict mode", "n/a" if tl.get("typescript_strict") is None else yes(tl.get("typescript_strict"))],
                     ["Sonar configuration", yes(tl.get("sonar_config"))], ["Pre-commit hooks", yes(tl.get("pre_commit"))],
                     ["Lint or format step in CI", yes(tl.get("lint_or_format_step_in_ci"))]]
        if dn:
            tool_rows += [[".NET warnings as errors / nullable / analysers", f"{yes(dn['treat_warnings_as_errors'])} / {yes(dn['nullable_enabled'])} / {yes(dn['net_analyzers'])}"]]
        measured_html = ('<h3>Measured by the harness</h3><p class="tag">Approximate: regular expressions, not parsers. They tell the scout what to read; the findings below '
                         'are its judgement after reading it.</p><div class="grid g2"><div>' + scale + '</div><div>' + _table(["Tooling", ""], tool_rows) + "</div></div>"
                         + biggest + complexest + dups + churn)
    hot_html = ""
    if mt["hotspots"]:
        hot_html = "<h3>Hardest to change</h3>" + _table(["File", "Why it is hard to change", "What would help"],
                                                         [[_code(h["file"]), rich(h["reason"]), rich(h["advice"])] for h in mt["hotspots"]])
    maintainability_html = (
        f'<section id="maintainability"><h2>{SECTIONS[10][1]} {_rating_html(mt["rating"])}</h2><p>{rich(mt["summary"])}</p>{note(mt)}'
        + (f'<div class="callout info"><b>Could a newcomer change it safely?</b> {rich(mt["verdict"])}</div>' if mt["verdict"] else "")
        + hot_html + measured_html + f'<h3>Findings</h3>{legend}{findings_table(mt["findings"])}</section>')

    ob = a["observability"]
    om = ob.get("measured") or {}
    obs_measured = ""
    if om:
        lib = _table(["Logging, telemetry and tracing libraries", "Files"], [[esc(x["name"]), x["files"]] for x in om.get("logging_libraries") or []], "None found.")
        un = om.get("unstructured_logging") or {}
        sw = om.get("swallowed_exceptions") or {}
        se = om.get("security_event_logging") or {}
        infra = om.get("infrastructure") or {}
        yes_no = lambda v: "yes" if v else "no"
        scale = _table(["Measure (approximate)", "Value"], [
            ["Production files scanned", om.get("production_files_scanned", 0)],
            ["Unstructured logging calls (print, console, Console.WriteLine)", un.get("total", 0)],
            ["Log messages built with string interpolation", om.get("interpolated_log_messages", 0)],
            ["Swallowed exceptions (empty or silent handlers)", sw.get("total", 0)],
            ["Generic catch-all handlers", om.get("generic_catch_handlers", 0)],
            ["Log calls that may carry sensitive data / personal data", f"{(om.get('sensitive_data_in_log_calls_possible') or {}).get('total', 0)} / {(om.get('personal_data_in_log_calls_possible') or {}).get('total', 0)}"],
            ["Authentication files / of which log something", f"{se.get('auth_related_files', 0)} / {se.get('of_which_with_a_logging_call', 0)}"],
            ["Impersonation files / of which log or audit", f"{se.get('impersonation_files', 0)} / {se.get('impersonation_files_with_logging_or_audit', 0)}"],
            ["Correlation id markers (kinds found)", ", ".join(x["name"] for x in om.get("correlation_markers") or []) or "none"],
            ["Audit patterns (kinds found)", ", ".join(x["name"] for x in om.get("audit_patterns") or []) or "none"],
            ["Debug or trace level in production configuration", ", ".join(om.get("debug_or_trace_level_in_production_config") or []) or "none"],
            ["Infrastructure code: retention (days) / diagnostics / alert rules / workspaces / immutability",
             f"{', '.join(map(str, infra.get('retention_values_in_days') or [])) or 'not set'} / {yes_no(infra.get('diagnostic_settings'))} / {infra.get('alert_rules', 0)} / {infra.get('log_workspaces', 0)} / {yes_no(infra.get('immutability_settings'))}"]])
        swallowed_files = _table(["Files with most swallowed exceptions", "Count"], [[_code(x["file"]), x["count"]] for x in (sw.get("top_files") or [])[:6]], "None found.")
        sens_files = _table(["Files with log calls that may carry sensitive data", "Count"],
                            [[_code(x["file"]), x["count"]] for x in ((om.get("sensitive_data_in_log_calls_possible") or {}).get("top_files") or [])[:6]], "None found.")
        obs_measured = ('<h3>Measured by the harness</h3><p class="tag">Approximate counts and file names, never the matched text. They tell the scout what to read; the findings below '
                        'are its judgement after reading it.</p><div class="grid g2"><div>' + scale + "</div><div>" + lib + "</div></div>" + swallowed_files + sens_files)
    trace_html = ""
    if ob["audit_trace"]:
        rows = "".join(f'<tr data-status="{t["status"]}"><td class="c">{STATUS_ICON[t["status"]]}</td><td><b>{rich(t["operation"])}</b></td><td>{esc(t["audited"])}</td>'
                       f'<td>{rich(t["recorded"])}</td><td>{rich(t["stored"])}</td><td>{evidence_cell(t)}</td></tr>' for t in ob["audit_trace"])
        trace_html = ('<h3>Audit trace: the most sensitive operations</h3><p class="tag">Each operation was followed through the code: is an audit record written, what does it hold, '
                      'where is it stored.</p><div class="scroll"><table class="findings"><thead><tr><th class="c">Status</th><th>Operation</th><th>Audited</th><th>What is recorded</th>'
                      f'<th>Where it is stored</th><th>Evidence</th></tr></thead><tbody>{rows}</tbody></table></div>')
    observability_html = (
        f'<section id="observability"><h2>{SECTIONS[11][1]} {_rating_html(ob["rating"])}</h2><p>{rich(ob["summary"])}</p>{note(ob)}'
        + (f'<div class="callout info"><b>Could the team see, diagnose and reconstruct what happened?</b> {rich(ob["verdict"])}</div>' if ob["verdict"] else "")
        + trace_html + obs_measured + f'<h3>Findings</h3>{legend}{findings_table(ob["findings"])}</section>')

    sp = a["separation"]
    separation_html = ""
    if sp["endpoints"] or sp["code"] or sp["coverage"]:
        VERDICT_TEXT = {"ok": "separated", "public": "public by design", "risk": "at risk", "violation": "violation", "unknown": "not determined"}
        rank = {"violation": 0, "risk": 1, "unknown": 2, "ok": 3, "public": 4}
        counts = {v: sum(1 for e in sp["endpoints"] if e["verdict"] == v) for v in VERDICT_TEXT}
        cov = sp["coverage"]
        tally = _table(["Endpoints", "Count"], [[f"{STATUS_ICON[SEP_STATUS[v]]} {VERDICT_TEXT[v]}", counts[v]] for v in ("violation", "risk", "unknown", "ok", "public")]
                       + [["<b>All endpoints found</b>", f"<b>{len(sp['endpoints'])}</b>"], ["Audited by reading the code", cov.get("audited", 0)]])
        gap = ""
        if cov.get("failed_batches") or cov.get("over_limit"):
            gap = (f'<div class="callout warn"><b>Not everything was audited:</b> {cov.get("failed_batches", 0)} batch(es) failed and {cov.get("over_limit", 0)} endpoint(s) were over the limit. '
                   f'Those endpoints are listed as "not determined", never as separated. Re-run with <code>--only separation</code> to try again.</div>')

        def loc(x: dict) -> str:
            return f"{x['file']}:{x['line']}" if x.get("line") not in ("", None) else x["file"]

        def declared(e: dict) -> str:
            text = "anonymous" if e["anonymous"] else (", ".join(e["markers"]) or "authorize") if e["authorize"] else "nothing declared"
            return esc(text) + (' <span class="pill">webhook</span>' if e["webhook"] else "")

        def vcell(e: dict) -> str:
            sev = f" · {e['severity']}" if e["verdict"] in ("violation", "risk") else ""
            return f'{STATUS_ICON[e["status"]]}<br><span class="tag">{VERDICT_TEXT[e["verdict"]]}{sev}</span>'

        ep_rows = "".join(
            f'<tr data-status="{e["status"]}"><td class="c">{vcell(e)}</td><td><b>{esc(e["method"])}</b> {_code(e["route"])}<br><span class="tag">{esc(e["name"])}</span></td>'
            f'<td>{_code(loc(e))}</td><td>{declared(e)}</td><td>{rich(e["authentication"])}<br>{rich(e["authorization"])}</td><td>{rich(e["tenant_source"])}</td>'
            f'<td>{rich(e["object_check"])}</td><td>{rich(e["data_scope"])}</td><td>{rich(e["user_level"])}</td><td>{rich(e["summary"])}</td><td>{evidence_cell(e)}</td></tr>'
            for e in sorted(sp["endpoints"], key=lambda e: rank[e["verdict"]]))
        ep_table = ('<div class="scroll"><table class="findings wide"><thead><tr><th class="c">Verdict</th><th>Endpoint</th><th>Where</th><th>Declared</th><th>Authentication and authorization</th>'
                    '<th>Tenant comes from</th><th>Object check</th><th>Data scope</th><th>User level</th><th>Why</th><th>Evidence</th></tr></thead>'
                    f'<tbody>{ep_rows}</tbody></table></div>') if ep_rows else '<p class="n">No endpoints were found.</p>'
        code_rows = "".join(
            f'<tr data-status="{c["status"]}"><td class="c">{STATUS_ICON[c["status"]]}<br><span class="tag">{c["verdict"]} · {c["severity"]}</span></td><td>{_code(loc(c))}</td>'
            f'<td>{esc(c["kind"])}</td><td>{rich(c["why"])}</td><td>{evidence_cell(c)}</td></tr>' for c in sorted(sp["code"], key=lambda c: rank[c["verdict"]]))
        code_table = ('<h3>Code that violates data separation</h3><p class="tag">Code outside the endpoints that the auditors read and found unscoped: repositories, services, jobs, helpers.</p>'
                      '<div class="scroll"><table class="findings wide"><thead><tr><th class="c">Verdict</th><th>Where</th><th>Kind</th><th>Why</th><th>Evidence</th></tr></thead>'
                      f'<tbody>{code_rows}</tbody></table></div>') if code_rows else ""
        separation_html = (
            f'<section id="separation"><h2>{SECTIONS[12][1]}</h2><p>{esc(sp["summary"])}</p>'
            '<p class="tag">Every endpoint the harness found was audited by reading its handler and following the call into the data access: is the caller authenticated and authorized, '
            'where does the tenant come from, is the object checked against it, is the data access scoped, and does the user stay within their role. '
            f'{STATUS_ICON["good"]} separated &nbsp; {STATUS_ICON["partial"]} at risk &nbsp; {STATUS_ICON["concern"]} violation &nbsp; {STATUS_ICON["unknown"]} not determined &nbsp; '
            f'{STATUS_ICON["n/a"]} public by design. The search and the status filter above apply to these tables.</p>{gap}'
            f'<div class="grid g2"><div>{tally}</div></div>{code_table}<h3>All endpoints</h3>{ep_table}</section>')

    vf = a.get("verification") or {}
    verification_html = verification_section(vf, SECTIONS[14][1]) if vf else ""

    cli_note = (" The specialists could also query the repository's forge, Azure (management plane only) and Helm with the read-only <code>gh</code>, <code>glab</code>, <code>az</code> and <code>helm</code> CLIs using your logged-in credentials; secrets, keys, tokens, logs and data-plane access are blocked. Evidence marked <b>live</b> reflects those systems at generation time, not the repository snapshot."
                if meta.get("cli") else "")

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Repo scout: {esc(repo["name"])}</title>
<style>{CSS}{dg.CSS}</style>
</head>
<body>
<main>
<h1>Repo scout: {esc(repo["name"])}</h1>
<p class="sub">{sub}</p>
<nav class="toc">{toc}</nav>
<div class="toolbar" id="tools" role="toolbar" aria-label="Report tools" hidden>
<input type="search" id="q" placeholder="Search the findings…" aria-label="Search the findings">
<span class="lbl">Show</span>
<button type="button" data-f="all" class="on">All</button><button type="button" data-f="concern">Concerns</button><button type="button" data-f="partial">Partial</button><button type="button" data-f="unknown">Unknown</button>
<button type="button" id="collapse">Collapse all</button><button type="button" id="expand">Expand all</button>
</div>
{failed_html}
{evidence_html}

<section id="overview">
<h2>{SECTIONS[0][1]}</h2>
<div class="verdict"><strong class="big">{rich(ov["headline"])}</strong><p>{rich(ov["purpose"])}</p>
{f'<p class="tag">Users: {rich(ov["users"])}</p>' if ov["users"] else ""}</div>
<div class="grid g3">{kpis}</div>
<div class="grid g2" style="margin-top:12px">
<div class="card"><h3>Main capabilities</h3><ul>{caps}</ul></div>
<div class="card"><h3>Integrations</h3>{integrations}</div>
</div>
</section>

<section id="stack">
<h2>{SECTIONS[1][1]}</h2>
{stack}
{stack_findings_html}
</section>

<section id="architecture">
<h2>{SECTIONS[2][1]}</h2>
<p><b>{esc(arch["style"])}</b>{": " if arch["style"] and arch["summary"] else ""}{rich(arch["summary"])}</p>
{f'<p>{patterns}</p>' if patterns else ""}
{f'<div class="callout info"><b>Main flow:</b> {rich(arch["flow"])}</div>' if arch["flow"] else ""}
{diagrams_html}
<h3>Components</h3>
{components}
{f'<h3>How they interact</h3>{relations}' if relations else ""}
{arch_findings_html}
{c4_html}
</section>

<section id="deployment">
<h2>{SECTIONS[3][1]}</h2>
<p>{rich(a["deployment"]["summary"])}</p>
{deployment_diagram_html}
{legend}
{findings_table(a["deployment"]["findings"])}
</section>

<section id="security">
<h2>{SECTIONS[4][1]} {_rating_html(a["security"]["rating"])}</h2>
{security_html}
</section>

<section id="database">
<h2>{SECTIONS[5][1]}</h2>
<p>{rich(db["summary"])}</p>
{stores}
{f'<h3>Main entities</h3>{entities}' if entities else ""}
{f'<h3>Data findings</h3>{findings_table(db["findings"])}' if db["findings"] else ""}
</section>

<section id="quality">
<h2>{SECTIONS[6][1]}</h2>
{legend}
{rated_section("scalability", "Scalability", "scalability")}
{rated_section("resilience", "Resilience", "resilience")}
</section>

{dependencies_html}

{ai_html}

{tests_html}

{maintainability_html}

{observability_html}

{separation_html}

<section id="risks">
<h2>{SECTIONS[13][1]}</h2>
{issues_link_html}
<div class="callout warn"><b>Risks</b><ol>{risks}</ol></div>
<div class="callout info"><b>Recommendations</b><ol>{recs}</ol></div>
</section>

{verification_html}

<section id="method">
<h2>Method</h2>
<footer>
<p>Generated {esc(meta["generated"])} by headless Claude (<code>claude -p</code>{", model " + esc(meta["model"]) if meta.get("model") else ""}) running {len(SCOUTS)} specialist scouts in parallel (the <code>{PLUGIN_NAME}</code> agents), each read-only: file inspection and read-only <code>git</code> commands, nothing executed from the repository.{cli_note} Anything that cannot be determined from the repository alone (production topology, cloud console settings, real traffic and data volume) is marked <b>?</b> rather than guessed. Ratings (1 to 5) describe what the repository shows, not the running system. This is an AI-made briefing of a repository snapshot: verify findings before acting on them.{" The claims were checked a second time in fresh sessions (see Verification)." if vf else ""}</p>
</footer>
</section>
</main>
<script>{SCRIPT}</script>
</body>
</html>
"""


# --------------------------------------------------------------------------------------------------

def _link(target: Path, source: Path) -> str:
    """A relative link from the page `source` to the file `target` (both are written next to each other by default)."""
    try:
        return os.path.relpath(target.resolve(), source.resolve().parent).replace("\\", "/")
    except ValueError:   # another drive: fall back to the file name
        return target.name


def _names(raw: str | None) -> set[str]:
    names = {x.strip().lower() for x in (raw or "").split(",") if x.strip()}
    unknown = names - set(SCOUTS) - {"separation"}
    if unknown:
        raise ValueError(f"unknown scout(s): {', '.join(sorted(unknown))} (choose from {', '.join(SCOUTS)}, separation)")
    return names


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Scout a repository with thirteen parallel headless Claude specialists: what it does and how it is built and run.")
    ap.add_argument("path", help="path to the repository (Windows, macOS or Linux; ~ is expanded)")
    ap.add_argument("--out", help="HTML output file (default: repo-scout-<repo>.html in the current directory)")
    ap.add_argument("--json", dest="json_out", help="also write the briefing as JSON")
    ap.add_argument("--issues", help="where to write the issues page (default: next to the report, <report>-issues.html)")
    ap.add_argument("--no-issues", action="store_true", help="do not write the issues page")
    ap.add_argument("--md", help="also write the briefing as a Markdown document (with Mermaid diagrams)")
    ap.add_argument("--c4", help="also write the C4 model (system, people, containers, external systems, deployment) as a Structurizr DSL file")
    ap.add_argument("--model", help="model alias or id for claude -p (default: your Claude Code default)")
    ap.add_argument("--scope", help="scout only this folder of the repository (one deployable unit of a monorepo), relative to the repository path")
    ap.add_argument("--max-turns", type=int, default=60, help="maximum agentic turns per scout (default 60)")
    ap.add_argument("--timeout", type=int, default=900, help="timeout per scout in seconds (default 900)")
    ap.add_argument("--jobs", type=int, default=6, help="scouts to run at the same time (default 6)")
    ap.add_argument("--only", help=f"run only these scouts (comma separated: {', '.join(SCOUTS)}); the others are taken from the last run")
    ap.add_argument("--skip", help="do not run these scouts (they are taken from the last run when available)")
    ap.add_argument("--reuse", action="store_true", help="take every scout that already has a result from the last run instead of running it again")
    ap.add_argument("--parts-dir", help="where each scout's result is kept (default .cache/repo-scout/<repo>)")
    ap.add_argument("--no-endpoint-audit", action="store_true", help="do not audit every endpoint for data separation (the audit costs about one model call per 25 endpoints)")
    ap.add_argument("--endpoint-batch", type=int, default=25, help="endpoints per auditor (default 25)")
    ap.add_argument("--max-endpoints", type=int, default=600, help="audit at most this many endpoints (default 600); the rest is listed as not audited")
    ap.add_argument("--no-cli", action="store_true",
                    help="do not let the scouts query GitHub, GitLab, Azure or Helm with gh, glab, az and helm (default: use whichever is installed)")
    ap.add_argument("--verification-run", action="store_true",
                    help="after the briefing is complete, check its claims in fresh Claude sessions (new context, repository read again, trying to disprove each claim) "
                         "and correct or remove what does not hold, in every artifact; adds a Verification section. Also works with --from-json")
    ap.add_argument("--verify-model", help="model alias or id for the verification sessions (default: --model)")
    ap.add_argument("--verify-batch", type=int, default=10, help="claims per verification session (default 10)")
    ap.add_argument("--verify-max-claims", type=int, default=150, help="verify at most this many claims, most serious first (default 150)")
    ap.add_argument("--dump-raw", help="directory for the raw `claude -p` output of every scout attempt (for debugging)")
    ap.add_argument("--from-json", help="skip Claude: render HTML from a previously saved --json file")
    args = ap.parse_args(argv)

    try:
        repo = normalize_repo_path(args.path)
        only, skip = _names(args.only), _names(args.skip)
        _, scope_rel = resolve_scope(repo, args.scope or "")
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", repo.name + ("-" + scope_rel if scope_rel else ""))
    out = Path(args.out) if args.out else Path(f"repo-scout-{slug}.html")
    info: dict = {}
    if args.from_json:
        raw = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
    else:
        parts_dir = Path(args.parts_dir) if args.parts_dir else Path(".cache") / "repo-scout" / slug
        try:
            raw, info = run_all(repo, args.model, args.max_turns, args.timeout, args.jobs, not args.no_cli, only, skip, args.reuse,
                                parts_dir, Path(args.dump_raw) if args.dump_raw else None, args.scope or "", not args.no_endpoint_audit, args.endpoint_batch, args.max_endpoints)
        except RuntimeError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1

    if args.verification_run:
        root, _ = resolve_scope(repo, args.scope or "")
        print(f"Verification run: {len(scout_verify.collect(raw))} claims to check against {root}", file=sys.stderr)
        vs = scout_verify.verify(raw, root, run_claude, READ_ONLY_TOOLS, model=args.verify_model or args.model, max_turns=args.max_turns, timeout=args.timeout,
                                 jobs=args.jobs, batch_size=args.verify_batch, max_claims=args.verify_max_claims,
                                 instructions=(PLUGIN_DIR / "verify.md").read_text(encoding="utf-8"),
                                 dump_dir=Path(args.dump_raw) if args.dump_raw else None, say=lambda m: print(m, file=sys.stderr, flush=True))
        # corrections can change which file paths are cited: look them up again on the corrected briefing
        raw["evidence_check"] = scout_quality.validate_evidence(raw, scout_facts.tracked_files(repo), [root, repo])
        info["cost_usd"] = info.get("cost_usd", 0.0) + vs["cost_usd"]
        info["verification"] = vs
        print(f"Verification: {vs['confirmed']} confirmed, {vs['corrected']} corrected, {vs['refuted']} removed, {vs['unverifiable']} unverifiable, "
              f"{vs['not_checked']} not checked.", file=sys.stderr)

    briefing = normalize(raw)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    issues_path = None if args.no_issues else (Path(args.issues) if args.issues else out.with_name(out.stem + "-issues.html"))
    meta = {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "model": args.model,
            "cli": not args.no_cli and not args.from_json, "failed": info.get("failed") or [], "scope": scope_rel,
            "issues_file": _link(issues_path, out) if issues_path else ""}
    if args.c4:
        ov = briefing["overview"]
        Path(args.c4).write_text(dg.structurizr_dsl(briefing["repo"]["name"], ov["headline"] or ov["purpose"], briefing["architecture"],
                                                    briefing["deployment"]["topology"]), encoding="utf-8")
    out.write_text(render_html(briefing, meta), encoding="utf-8")
    if args.md:
        Path(args.md).write_text(ex.to_markdown(briefing, meta), encoding="utf-8")
    n_issues = ""
    if issues_path:
        issues_path.write_text(si.render_issues_html(briefing, {**meta, "report_file": _link(out, issues_path)}, CSS + dg.CSS), encoding="utf-8")
        n_issues = f"; {len(si.collect(briefing)[0])} issues in {issues_path.resolve()}"
    cost = f" (cost ${info['cost_usd']:.2f})" if info else ""
    miss = f"; NOT ASSESSED: {', '.join(info['failed'])}" if info.get("failed") else ""
    print(f"Wrote {out.resolve()}{cost}{n_issues}{miss}")
    return 1 if info.get("failed") and len(info["failed"]) >= len(SCOUTS) else 0


if __name__ == "__main__":
    sys.exit(main())
